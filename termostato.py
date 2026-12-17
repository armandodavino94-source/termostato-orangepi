#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Termostato per caldaia con Orange Pi Zero 3
-------------------------------------------
- Sensore di temperatura: SHT3x / SHT4x (I2C) oppure DS18B20 (1-Wire)
- Relè su GPIO (libgpiod v1 o v2) al posto del vecchio termostato ambiente
- Interfaccia web/touch su http://<ip>:8080 (la stessa pagina gira sul display)
- Controllo vocale con Alexa tramite Sinric Pro (opzionale)

Avvio di prova senza hardware:   python3 termostato.py --simulate
"""
from __future__ import annotations

import argparse
import asyncio
import fcntl
import glob
import json
import logging
import os
import re
import signal
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger("termostato")
BASE_DIR = Path(__file__).resolve().parent

DEFAULT_CONFIG = {
    "sensor": {
        "type": "sht3x",          # sht3x | sht4x | ds18b20 | dht22
        "i2c_bus": 2,             # Armbian: /dev/i2c-2 per i pin 3/5 (overlay i2c3-ph)
        "address": "0x44",
        "ds18b20_id": "",         # vuoto = primo sensore trovato
        "offset": 0.0,            # correzione in °C (es. -0.5)
    },
    "relay": {
        "chip": "auto",           # auto | /dev/gpiochipN
        "line": 71,               # PC7 = pin fisico 22
        "active_low": False,      # True se il modulo relè scatta con livello basso
    },
    "control": {
        "hysteresis": 0.3,        # accende sotto set-0.3, spegne sopra set+0.3
        "min_setpoint": 5.0,
        "max_setpoint": 28.0,
        "default_setpoint": 20.0,
        "eco_setpoint": 17.0,
        "antifreeze": 5.0,        # in modalità spento protegge dal gelo (null = disattivato)
        "min_on_seconds": 180,    # evita accensioni/spegnimenti troppo ravvicinati
        "min_off_seconds": 180,
        "read_interval_seconds": 10,
        "sensor_timeout_seconds": 300,  # senza letture valide -> caldaia spenta
    },
    "web": {"host": "0.0.0.0", "port": 8080},
    "display": {
        "standby_minutes": 5,     # schermo nero dopo questi minuti senza tocchi (0 = mai)
        "standby_clock": True,    # in standby mostra ora e temperatura in tenue
    },
    "home_assistant": {
        "url": "",                # es. http://192.168.1.20:8123/lovelace/0 (vuoto = scheda nascosta)
        "return_to_thermostat_seconds": 300,  # 0 = resta su Home Assistant
        "preload": False,         # True = carica HA in background (più RAM, cambio scheda istantaneo)
    },
    "sinric": {
        "enabled": False,
        "app_key": "",
        "app_secret": "",
        "device_id": "",
        "temperature_interval_seconds": 120,
    },
}


# --------------------------------------------------------------------------- utilità
def deep_merge(dst: dict, src: dict) -> dict:
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            deep_merge(dst[k], v)
        else:
            dst[k] = v
    return dst


def load_config(path: Path) -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if path.exists():
        deep_merge(cfg, json.loads(path.read_text(encoding="utf-8")))
    else:
        log.warning("Config %s non trovata, uso i valori predefiniti", path)
    return cfg


def sd_notify(msg: str) -> None:
    """Notifica systemd (READY / WATCHDOG) senza dipendenze esterne."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(addr)
            s.sendall(msg.encode())
    except OSError as e:
        log.debug("sd_notify fallito: %s", e)


# --------------------------------------------------------------------------- sensori
def _crc8_sensirion(data: bytes) -> int:
    crc = 0xFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


class SensirionI2C:
    """SHT3x (SHT30/31/35) e SHT4x (SHT40/41/45) via /dev/i2c-N, solo libreria standard."""
    I2C_SLAVE = 0x0703

    def __init__(self, bus: int, address: int, family: str):
        self.dev = f"/dev/i2c-{bus}"
        self.address = address
        self.family = family

    def read(self) -> tuple[float, float | None]:
        fd = os.open(self.dev, os.O_RDWR)
        try:
            fcntl.ioctl(fd, self.I2C_SLAVE, self.address)
            if self.family == "sht4x":
                os.write(fd, bytes([0xFD]))          # misura ad alta precisione
                time.sleep(0.012)
            else:
                os.write(fd, bytes([0x24, 0x00]))    # single shot, alta ripetibilità
                time.sleep(0.02)
            data = os.read(fd, 6)
        finally:
            os.close(fd)
        if len(data) != 6:
            raise IOError("risposta I2C incompleta")
        if _crc8_sensirion(data[0:2]) != data[2] or _crc8_sensirion(data[3:5]) != data[5]:
            raise IOError("CRC errato")
        t_raw = (data[0] << 8) | data[1]
        h_raw = (data[3] << 8) | data[4]
        t = -45.0 + 175.0 * t_raw / 65535.0
        if self.family == "sht4x":
            h = -6.0 + 125.0 * h_raw / 65535.0
        else:
            h = 100.0 * h_raw / 65535.0
        return t, max(0.0, min(100.0, h))


class DS18B20:
    def __init__(self, device_id: str = ""):
        self.device_id = device_id

    def read(self) -> tuple[float, float | None]:
        pattern = f"/sys/bus/w1/devices/{self.device_id or '28-*'}/w1_slave"
        paths = sorted(glob.glob(pattern))
        if not paths:
            raise IOError("nessun DS18B20 trovato in /sys/bus/w1/devices")
        lines = Path(paths[0]).read_text().strip().splitlines()
        if len(lines) < 2 or not lines[0].endswith("YES") or "t=" not in lines[1]:
            raise IOError("lettura DS18B20 non valida")
        t = int(lines[1].split("t=")[1]) / 1000.0
        if t == 85.0:  # valore di reset, lettura non affidabile
            raise IOError("DS18B20 ha restituito 85 °C (reset)")
        return t, None


class DHT22IIO:
    """DHT22/AM2302 letto dal driver del kernel "dht11" (IIO), attivato con un overlay.
    Valori in /sys/bus/iio/devices/iio:deviceN/in_temp_input (m°C) e in_humidityrelative_input (m%)."""

    def __init__(self, device: str = ""):
        self.device = device

    def _find(self) -> str:
        if self.device:
            return self.device
        for d in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
            if os.path.exists(d + "/in_humidityrelative_input"):
                return d
        raise IOError("DHT22 non trovato: overlay dht22 attivo?")

    def read(self) -> tuple[float, float | None]:
        d = self._find()
        last = None
        for attempt in range(3):          # il DHT22 ogni tanto non risponde: si riprova
            try:
                with open(d + "/in_temp_input") as f:
                    t = int(f.read().strip()) / 1000.0
                with open(d + "/in_humidityrelative_input") as f:
                    h = int(f.read().strip()) / 1000.0
                return t, max(0.0, min(100.0, h))
            except (OSError, ValueError) as e:
                last = e
                time.sleep(2.2)           # il sensore accetta una lettura ogni 2 s
        raise IOError(f"lettura DHT22 fallita: {last}")


class SimulatedSensor:
    """Stanza simulata: si scalda quando il relè è acceso, si raffredda quando è spento."""

    def __init__(self, relay):
        self.relay = relay
        self.t = 18.5

    def read(self) -> tuple[float, float | None]:
        self.t += 0.06 if self.relay.state else -0.03
        self.t = max(12.0, min(26.0, self.t))
        return self.t, 48.0


def make_sensor(cfg: dict):
    s = cfg["sensor"]
    kind = s["type"].lower()
    if kind in ("sht3x", "sht31", "sht30", "sht35"):
        return SensirionI2C(int(s["i2c_bus"]), int(str(s["address"]), 0), "sht3x")
    if kind in ("sht4x", "sht40", "sht41", "sht45"):
        return SensirionI2C(int(s["i2c_bus"]), int(str(s["address"]), 0), "sht4x")
    if kind == "ds18b20":
        return DS18B20(s.get("ds18b20_id", ""))
    if kind in ("dht22", "am2302", "dht11"):
        return DHT22IIO(s.get("iio_device", ""))
    raise ValueError(f"tipo di sensore sconosciuto: {kind}")


# --------------------------------------------------------------------------- relè
class GpioRelay:
    """Uscita GPIO tramite libgpiod; funziona sia con python3-libgpiod 1.x sia 2.x."""

    def __init__(self, chip: str, line: int, active_low: bool):
        import gpiod  # pacchetto python3-libgpiod
        self.gpiod = gpiod
        self.line = int(line)
        self.active_low = bool(active_low)
        self.state = False
        self.v2 = hasattr(gpiod, "request_lines")
        path = self._find_chip() if chip in ("auto", "", None) else chip
        if not str(path).startswith("/dev/"):
            path = "/dev/" + str(path)
        phys = self._phys(False)
        if self.v2:
            from gpiod.line import Direction, Value
            self._Value = Value
            self._req = gpiod.request_lines(
                path,
                consumer="termostato",
                config={self.line: gpiod.LineSettings(
                    direction=Direction.OUTPUT,
                    output_value=Value.ACTIVE if phys else Value.INACTIVE)},
            )
        else:
            self._chip = gpiod.Chip(path)
            self._line = self._chip.get_line(self.line)
            try:
                self._line.request(consumer="termostato", type=gpiod.LINE_REQ_DIR_OUT,
                                   default_vals=[phys])
            except TypeError:
                self._line.request(consumer="termostato", type=gpiod.LINE_REQ_DIR_OUT,
                                   default_val=phys)
        log.info("Relè su %s linea %d (active_low=%s, libgpiod %s)",
                 path, self.line, self.active_low, "v2" if self.v2 else "v1")

    def _phys(self, on: bool) -> int:
        return int(on != self.active_low)

    def _find_chip(self) -> str:
        """Sull'H618 le porte PC/PH sono sul controller con più linee (non su r_pio)."""
        best = None
        for p in sorted(glob.glob("/dev/gpiochip*")):
            try:
                if self.v2:
                    with self.gpiod.Chip(p) as c:
                        n = c.get_info().num_lines
                else:
                    c = self.gpiod.Chip(p)
                    n = c.num_lines()
                    c.close()
            except Exception:
                continue
            if n > self.line and (best is None or n > best[1]):
                best = (p, n)
        if not best:
            raise RuntimeError("nessun gpiochip adatto trovato")
        return best[0]

    def set(self, on: bool) -> None:
        v = self._phys(on)
        if self.v2:
            self._req.set_value(self.line, self._Value.ACTIVE if v else self._Value.INACTIVE)
        else:
            self._line.set_value(v)
        self.state = on

    def close(self) -> None:
        try:
            self.set(False)
        finally:
            if self.v2:
                self._req.release()
            else:
                self._line.release()
                self._chip.close()


class FakeRelay:
    def __init__(self):
        self.state = False

    def set(self, on: bool) -> None:
        if on != self.state:
            log.info("[simulazione] relè %s", "ACCESO" if on else "spento")
        self.state = on

    def close(self) -> None:
        self.state = False


# --------------------------------------------------------------------------- logica
DAY_NAMES = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MAX_SLOTS_PER_DAY = 12
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class Thermostat:
    STEP = 0.5
    MODES = ("heat", "auto", "off")   # manuale | programma | spento

    def __init__(self, cfg: dict, sensor, relay, state_path: Path):
        c = cfg["control"]
        self.c = c
        self.sensor = sensor
        self.relay = relay
        self.state_path = state_path
        self.lock = threading.RLock()
        self.listeners: list = []
        self.offset = float(cfg["sensor"].get("offset", 0.0))

        self.mode = "heat"                       # heat | auto | off
        self.schedule: dict = {str(d): [] for d in range(7)}   # nessun programma predefinito
        self.applied_slot_start: int | None = None  # inizio (minuto epoch) dell'ultima fascia applicata
        self.force_clock_ok = False              # True in simulazione
        self.setpoint = float(c["default_setpoint"])
        self.temperature: float | None = None
        self.humidity: float | None = None
        self.heating = False
        self.last_switch = -1e9
        self.last_good: float | None = None
        self.error: str | None = None
        self.remote = "disattivato"              # stato del collegamento Alexa

        self._load_state()
        self.relay.set(False)

    # ---- persistenza
    def _load_state(self) -> None:
        try:
            st = json.loads(self.state_path.read_text())
            self.mode = st.get("mode") if st.get("mode") in self.MODES else self.mode
            self.setpoint = self._clamp(float(st.get("setpoint", self.setpoint)))
            try:
                self.schedule = self._clean_schedule(st.get("schedule") or {})
            except ValueError as e:
                log.warning("Programma salvato non valido, ignorato: %s", e)
            a = st.get("applied_slot_start")
            self.applied_slot_start = int(a) if isinstance(a, (int, float)) else None
        except FileNotFoundError:
            pass
        except Exception as e:
            log.warning("Stato salvato illeggibile: %s", e)

    def _save_state(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({
                "mode": self.mode,
                "setpoint": self.setpoint,
                "schedule": self.schedule,
                "applied_slot_start": self.applied_slot_start,
            }))
            tmp.replace(self.state_path)
        except OSError as e:
            log.warning("Impossibile salvare lo stato: %s", e)

    # ---- comandi
    def _clamp(self, v: float) -> float:
        v = max(float(self.c["min_setpoint"]), min(float(self.c["max_setpoint"]), v))
        return round(v / self.STEP) * self.STEP

    def _notify(self, event: str, source: str) -> None:
        for cb in list(self.listeners):
            try:
                cb(event, source)
            except Exception as e:
                log.warning("Listener fallito: %s", e)

    def set_setpoint(self, value: float, source: str = "locale") -> float:
        value = self._clamp(float(value))
        with self.lock:
            changed = value != self.setpoint
            self.setpoint = value
            if changed:
                self._save_state()
        if changed:
            log.info("Temperatura impostata a %.1f °C (%s)", value, source)
            self._notify("setpoint", source)
            self.evaluate()
        return value

    def adjust_setpoint(self, delta: float, source: str = "locale") -> float:
        with self.lock:
            base = self.setpoint
        return self.set_setpoint(base + float(delta), source)

    def set_mode(self, mode: str, source: str = "locale") -> str:
        if mode not in self.MODES:
            raise ValueError("modalità non valida")
        with self.lock:
            changed = mode != self.mode
            self.mode = mode
            if changed and mode == "auto":
                self.applied_slot_start = None   # applica subito la fascia in corso
            if changed:
                self._save_state()
        if changed:
            log.info("Modalità: %s (%s)", mode, source)
            self._notify("mode", source)
            self.apply_schedule()
            self.evaluate()
        return mode

    # ---- programma settimanale
    def _clean_schedule(self, raw) -> dict:
        """Valida il programma: {"0": [{"time": "06:30", "temp": 21}, ...], ..., "6": [...]}
        con 0 = lunedì. Solleva ValueError se il formato non è valido."""
        if not isinstance(raw, dict):
            raise ValueError("programma non valido")
        out = {}
        for d in range(7):
            items = raw.get(str(d), raw.get(d, [])) or []
            if not isinstance(items, list):
                raise ValueError(f"giorno {d}: elenco non valido")
            by_time = {}
            for it in items:
                if not isinstance(it, dict):
                    raise ValueError(f"giorno {d}: fascia non valida")
                t = str(it.get("time", "")).strip()
                if not _TIME_RE.match(t):
                    raise ValueError(f"orario non valido: {t!r}")
                by_time[t] = self._clamp(float(it["temp"]))
            if len(by_time) > MAX_SLOTS_PER_DAY:
                raise ValueError(f"massimo {MAX_SLOTS_PER_DAY} fasce per giorno")
            out[str(d)] = [{"time": t, "temp": by_time[t]} for t in sorted(by_time)]
        return out

    def get_schedule(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.schedule))

    def set_schedule(self, raw, source: str = "locale") -> dict:
        clean = self._clean_schedule(raw)
        with self.lock:
            self.schedule = clean
            self.applied_slot_start = None   # rileggi la fascia in corso
            self._save_state()
        n = sum(len(v) for v in clean.values())
        log.info("Programma aggiornato: %d fasce (%s)", n, source)
        self._notify("schedule", source)
        self.apply_schedule()
        self.evaluate()
        return clean

    def clock_ok(self) -> bool:
        """Vero se l'ora di sistema è affidabile (sincronizzata da internet)."""
        if self.force_clock_ok:
            return True
        if os.path.exists("/run/systemd/timesync/synchronized"):
            return True
        if os.path.isdir("/run/systemd/timesync"):
            return False   # systemd-timesyncd attivo ma non ancora sincronizzato
        return time.localtime().tm_year >= 2026

    def schedule_status(self, now: float | None = None) -> dict | None:
        """Fascia in corso e prossima fascia; None se il programma è vuoto."""
        now = time.time() if now is None else now
        lt = time.localtime(now)
        wm = lt.tm_wday * 1440 + lt.tm_hour * 60 + lt.tm_min
        flat = []
        with self.lock:
            for d in range(7):
                for it in self.schedule.get(str(d), []):
                    hh, mm = map(int, it["time"].split(":"))
                    flat.append((d * 1440 + hh * 60 + mm, d, it["time"], it["temp"]))
        if not flat:
            return None
        flat.sort()
        past = [f for f in flat if f[0] <= wm]
        active = past[-1] if past else flat[-1]          # altrimenti: ultima fascia della settimana prima
        future = [f for f in flat if f[0] > wm]
        nxt = future[0] if future else flat[0]
        start = int(now // 60) - ((wm - active[0]) % 10080)
        return {
            "active": {"day": active[1], "time": active[2], "temp": active[3], "start": start},
            "next": {"day": nxt[1], "time": nxt[2], "temp": nxt[3], "today": nxt[1] == lt.tm_wday},
        }

    def apply_schedule(self) -> None:
        """In modalità Programma, all'inizio di ogni fascia imposta la sua temperatura.
        Una modifica manuale resta valida fino alla fascia successiva."""
        with self.lock:
            if self.mode != "auto" or not self.clock_ok():
                return
        st = self.schedule_status()
        if not st:
            return
        act = st["active"]
        with self.lock:
            if act["start"] == self.applied_slot_start:
                return
            self.applied_slot_start = act["start"]
            self._save_state()
        log.info("Programma: fascia delle %s di %s -> %.1f °C",
                 act["time"], DAY_NAMES[act["day"]], act["temp"])
        self.set_setpoint(act["temp"], source="programma")

    # ---- ciclo di controllo
    def read_sensor(self) -> None:
        try:
            t, h = self.sensor.read()
            if not -20.0 < t < 60.0:
                raise IOError(f"valore fuori scala: {t:.1f} °C")
            with self.lock:
                self.temperature = t + self.offset
                self.humidity = h
                self.last_good = time.monotonic()
                self.error = None
        except Exception as e:
            with self.lock:
                self.error = f"Sensore: {e}"
            log.warning("Lettura sensore fallita: %s", e)

    def evaluate(self) -> None:
        now = time.monotonic()
        with self.lock:
            timeout = float(self.c["sensor_timeout_seconds"])
            stale = self.last_good is None or (now - self.last_good) > timeout
            h = float(self.c["hysteresis"])
            antifreeze = self.c.get("antifreeze")
            if self.mode in ("heat", "auto"):
                target = self.setpoint
            else:
                target = float(antifreeze) if antifreeze is not None else None

            if stale or target is None or self.temperature is None:
                want = False
            elif self.heating:
                want = self.temperature < target + h
            else:
                want = self.temperature <= target - h

            if want == self.heating:
                return
            # spegnimento immediato per guasto sensore o comando "spento"
            immediate = (not want) and (stale or self.mode == "off")
            min_wait = float(self.c["min_on_seconds"] if self.heating else self.c["min_off_seconds"])
            if not immediate and (now - self.last_switch) < min_wait:
                return
            try:
                self.relay.set(want)
            except Exception as e:
                self.error = f"Relè: {e}"
                log.error("Comando relè fallito: %s", e)
                return
            self.heating = want
            self.last_switch = now
            t_txt = f"{self.temperature:.1f}" if self.temperature is not None else "?"
            log.info("Caldaia %s (T=%s °C, obiettivo=%s)", "ACCESA" if want else "spenta",
                     t_txt, target)
        self._notify("heating", "controllo")

    def step(self) -> None:
        self.read_sensor()
        self.apply_schedule()
        self.evaluate()

    def snapshot(self) -> dict:
        with self.lock:
            stale = self.last_good is None or \
                (time.monotonic() - self.last_good) > float(self.c["sensor_timeout_seconds"])
            return {
                "temperature": None if self.temperature is None else round(self.temperature, 1),
                "humidity": None if self.humidity is None else round(self.humidity),
                "setpoint": self.setpoint,
                "mode": self.mode,
                "heating": self.heating,
                "sensor_ok": not stale and self.error is None,
                "error": self.error,
                "min_setpoint": float(self.c["min_setpoint"]),
                "max_setpoint": float(self.c["max_setpoint"]),
                "step": self.STEP,
                "antifreeze": self.c.get("antifreeze"),
                "remote": self.remote,
                **self._schedule_snapshot(),
            }

    def _schedule_snapshot(self) -> dict:
        st = self.schedule_status()
        clock = self.clock_ok()
        info = {"clock_ok": clock, "schedule_empty": st is None, "slot": None, "next": None,
                "override": False}
        if st:
            a, n = st["active"], st["next"]
            info["slot"] = {"time": a["time"], "temp": a["temp"], "day": a["day"]}
            info["next"] = {"time": n["time"], "temp": n["temp"], "day": n["day"],
                            "day_name": DAY_NAMES[n["day"]], "today": n["today"]}
            info["override"] = (self.mode == "auto" and clock
                                and self.applied_slot_start == a["start"]
                                and abs(self.setpoint - a["temp"]) > 0.01)
        return info

    def shutdown(self) -> None:
        with self.lock:
            try:
                self.relay.close()
            except Exception as e:
                log.error("Chiusura relè: %s", e)
            self.heating = False


def control_loop(thermo: Thermostat, interval: float, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            thermo.step()
        except Exception:
            log.exception("Errore nel ciclo di controllo")
        sd_notify("WATCHDOG=1")
        stop.wait(interval)


# --------------------------------------------------------------------------- sistema
class SystemMonitor:
    """Legge lo stato dell'Orange Pi da /proc e /sys (solo libreria standard)."""
    ZONE_NAMES = {"cpu-thermal": "CPU", "gpu-thermal": "GPU", "ddr-thermal": "RAM", "ve-thermal": "Video"}

    def __init__(self):
        self._prev = None
        self._lock = threading.Lock()

    @staticmethod
    def _read(path: str) -> str | None:
        try:
            with open(path) as f:
                return f.read().strip()
        except OSError:
            return None

    def _cpu_percent(self) -> float | None:
        line = self._read("/proc/stat")
        if not line:
            return None
        vals = [int(x) for x in line.splitlines()[0].split()[1:9]]
        idle = vals[3] + vals[4]
        total = sum(vals)
        with self._lock:
            prev, self._prev = self._prev, (total, idle)
        if not prev or total <= prev[0]:
            return None
        dt, di = total - prev[0], idle - prev[1]
        return round(max(0.0, min(100.0, 100.0 * (dt - di) / dt)), 1)

    def _temps(self) -> list:
        out = []
        for z in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
            t, typ = self._read(z + "/temp"), self._read(z + "/type") or z
            try:
                out.append({"name": self.ZONE_NAMES.get(typ, typ), "value": round(int(t) / 1000, 1)})
            except (TypeError, ValueError):
                pass
        return out

    def _meminfo(self) -> dict:
        info = {}
        for line in (self._read("/proc/meminfo") or "").splitlines():
            k, _, v = line.partition(":")
            try:
                info[k] = int(v.split()[0]) // 1024   # MB
            except (ValueError, IndexError):
                pass
        return info

    @staticmethod
    def _ip() -> str | None:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.0.2.1", 9))      # nessun pacchetto inviato: serve solo a scegliere l'interfaccia
                return s.getsockname()[0]
        except OSError:
            return None

    def _wifi(self) -> dict | None:
        lines = (self._read("/proc/net/wireless") or "").splitlines()[2:]
        for line in lines:
            name, _, rest = line.partition(":")
            f = rest.split()
            try:
                quality, level = float(f[1].rstrip(".")), float(f[2].rstrip("."))
            except (IndexError, ValueError):
                continue
            return {"iface": name.strip(), "quality": round(min(100.0, quality / 70 * 100)), "dbm": round(level)}
        return None

    def snapshot(self) -> dict:
        mem = self._meminfo()
        load = (self._read("/proc/loadavg") or "0 0 0").split()[:3]
        up = self._read("/proc/uptime")
        freq = self._read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
        try:
            st = os.statvfs("/")
            disk = {"total_gb": round(st.f_blocks * st.f_frsize / 1e9, 1),
                    "free_gb": round(st.f_bavail * st.f_frsize / 1e9, 1)}
        except OSError:
            disk = None
        return {
            "cpu_percent": self._cpu_percent(),
            "cpu_mhz": int(freq) // 1000 if freq and freq.isdigit() else None,
            "cores": os.cpu_count(),
            "load": [float(x) for x in load],
            "temps": self._temps(),
            "mem_total_mb": mem.get("MemTotal"),
            "mem_available_mb": mem.get("MemAvailable"),
            "swap_total_mb": mem.get("SwapTotal"),
            "swap_free_mb": mem.get("SwapFree"),
            "disk": disk,
            "uptime_s": int(float(up.split()[0])) if up else None,
            "ip": self._ip(),
            "wifi": self._wifi(),
            "hostname": socket.gethostname(),
            "kernel": os.uname().release,
        }


SYSMON = SystemMonitor()


# --------------------------------------------------------------------------- web
def make_handler(thermo: Thermostat, web_dir: Path, ui: dict | None = None):
    ui = ui or {}
    ha = ui.get("home_assistant", {})
    ui_info = {
        "ha_url": str(ha.get("url") or ""),
        "ha_return_seconds": int(ha.get("return_to_thermostat_seconds") or 0),
        "ha_preload": bool(ha.get("preload", False)),
        "standby_seconds": int(float(ui.get("display", {}).get("standby_minutes") or 0) * 60),
        "standby_clock": bool(ui.get("display", {}).get("standby_clock", True)),
        "simulate": bool(ui.get("simulate", False)),
    }

    class Handler(BaseHTTPRequestHandler):
        server_version = "Termostato/1.0"
        timeout = 20   # un client su Wi-Fi che non risponde non tiene occupato un thread per sempre

        def log_message(self, fmt, *args):
            log.debug("HTTP %s - " + fmt, self.address_string(), *args)

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj).encode(), "application/json; charset=utf-8")

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                try:
                    self._send(200, (web_dir / "index.html").read_bytes(), "text/html; charset=utf-8")
                except OSError:
                    self._send(500, b"index.html mancante", "text/plain")
            elif path == "/api/state":
                self._json(200, thermo.snapshot())
            elif path == "/api/ui":
                self._json(200, ui_info)
            elif path == "/api/schedule":
                self._json(200, {"schedule": thermo.get_schedule()})
            elif path == "/api/system":
                info = SYSMON.snapshot()
                info.update({"simulate": ui_info["simulate"], "alexa": thermo.remote,
                             "sensor_ok": thermo.snapshot()["sensor_ok"]})
                self._json(200, info)
            else:
                self._send(404, b"Not found", "text/plain")

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length > 32768:
                    return self._json(413, {"error": "richiesta troppo grande"})
                data = json.loads(self.rfile.read(length) or b"{}")
                if path == "/api/setpoint":
                    if "delta" in data:
                        thermo.adjust_setpoint(float(data["delta"]))
                    else:
                        thermo.set_setpoint(float(data["setpoint"]))
                elif path == "/api/mode":
                    thermo.set_mode(str(data["mode"]))
                elif path == "/api/schedule":
                    return self._json(200, {"schedule": thermo.set_schedule(data["schedule"]),
                                            "state": thermo.snapshot()})
                else:
                    return self._send(404, b"Not found", "text/plain")
            except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
                return self._json(400, {"error": str(e)})
            self._json(200, thermo.snapshot())

    return Handler


# --------------------------------------------------------------------------- Alexa
WATCH_SECONDS = 30        # ogni quanto controllare la connessione a Sinric Pro
RETRY_SECONDS = 60        # ogni quanto riprovare a collegarsi
GIVE_UP_SECONDS = 15 * 60 # dopo quanto riavviare il programma


class SinricBridge:
    """Espone il termostato ad Alexa come dispositivo 'Termostato' di Sinric Pro."""

    def __init__(self, cfg: dict, thermo: Thermostat):
        self.cfg = cfg
        self.thermo = thermo
        self.loop: asyncio.AbstractEventLoop | None = None
        self.dev = None
        self.ready = False

    # --- comandi da Alexa (girano nel loop asyncio)
    async def _on_power(self, state: bool) -> bool:
        if not state:
            self.thermo.set_mode("off", source="alexa")
        elif self.thermo.mode == "off":
            self.thermo.set_mode("heat", source="alexa")
        return True

    async def _on_mode(self, mode: str) -> bool:
        m = str(mode).upper()
        if m == "HEAT":
            self.thermo.set_mode("heat", source="alexa")
        elif m == "AUTO":
            self.thermo.set_mode("auto", source="alexa")
            asyncio.get_running_loop().create_task(self._push("setpoint"))
        elif m == "ECO":
            self.thermo.set_mode("heat", source="alexa")
            sp = self.thermo.set_setpoint(float(self.thermo.c["eco_setpoint"]), source="alexa")
            asyncio.get_running_loop().create_task(self._safe(self.dev.send_target_temperature_event(sp)))
        elif m == "OFF":
            self.thermo.set_mode("off", source="alexa")
        else:  # COOL non è supportato da una caldaia
            return False
        asyncio.get_running_loop().create_task(self._push_power())
        return True

    async def _on_target(self, temperature: float) -> bool:
        was_off = self.thermo.mode == "off"
        sp = self.thermo.set_setpoint(float(temperature), source="alexa")
        loop = asyncio.get_running_loop()
        if was_off:
            self.thermo.set_mode("heat", source="alexa")
            loop.create_task(self._push("mode"))
        if abs(sp - float(temperature)) > 0.01:  # valore limitato a min/max
            loop.create_task(self._push("setpoint"))
        return True

    # --- eventi verso Alexa
    async def _safe(self, coro) -> None:
        try:
            await coro
        except Exception as e:
            log.warning("Invio evento a Sinric Pro fallito: %s", e)

    async def _push_power(self) -> None:
        fn = getattr(self.dev, "send_power_state_event", None)
        if fn:
            await self._safe(fn(self.thermo.mode != "off"))

    async def _push(self, event: str) -> None:
        if event == "setpoint":
            await self._safe(self.dev.send_target_temperature_event(self.thermo.setpoint))
        elif event == "mode":
            await self._safe(self.dev.send_thermostat_mode_event(
                {"heat": "HEAT", "auto": "AUTO", "off": "OFF"}[self.thermo.mode]))
            await self._push_power()

    async def _send_temperature(self) -> None:
        s = self.thermo.snapshot()
        if s["temperature"] is None or not s["sensor_ok"]:
            return
        hum = s["humidity"] if s["humidity"] is not None else -1
        await self._safe(self.dev.send_temperature_event(s["temperature"], hum))

    @staticmethod
    def _connected(client) -> bool:
        try:
            return bool(client.is_connected())
        except Exception:
            return False

    @staticmethod
    def _drop_queued(client) -> None:
        """Svuota i messaggi vecchi in attesa: dopo la riconnessione mandiamo lo stato attuale."""
        q = getattr(client, "send_queue", None)
        try:
            if q is not None and hasattr(q, "clear"):
                q.clear()
        except Exception:
            pass

    def _on_local_change(self, event: str, source: str) -> None:
        """Chiamato dai thread web/controllo: inoltra le modifiche fatte dal display."""
        if source == "alexa" or event not in ("setpoint", "mode") or not self.ready or not self.loop:
            return
        asyncio.run_coroutine_threadsafe(self._push(event), self.loop)

    async def run(self, stop: asyncio.Event) -> None:
        try:
            from sinricpro import SinricPro, SinricProConfig, SinricProThermostat
        except ImportError:
            log.error("Libreria sinricpro non installata: Alexa disattivata")
            self.thermo.remote = "errore"
            return
        self.loop = asyncio.get_running_loop()
        self.dev = SinricProThermostat(self.cfg["device_id"])
        self.dev.on_power_state(self._on_power)
        self.dev.on_thermostat_mode(self._on_mode)
        self.dev.on_target_temperature(self._on_target)
        client = SinricPro.get_instance()
        client.add(self.dev)
        self.thermo.listeners.append(self._on_local_change)

        delay = 5
        self.thermo.remote = "connessione…"
        while not stop.is_set():
            try:
                await client.begin(SinricProConfig(app_key=self.cfg["app_key"],
                                                   app_secret=self.cfg["app_secret"]))
                break
            except Exception as e:
                log.warning("Connessione a Sinric Pro fallita (%s), riprovo tra %ds", e, delay)
                self.thermo.remote = "non connesso"
                try:
                    await asyncio.wait_for(stop.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    pass
                delay = min(delay * 2, 300)
        if stop.is_set():
            return

        log.info("Collegato a Sinric Pro: Alexa attiva")
        self.thermo.remote = "attivo"
        self.ready = True
        await self._push("mode")
        await self._push("setpoint")
        await self._send_temperature()

        interval = max(60, int(self.cfg.get("temperature_interval_seconds", 120)))
        next_temp = time.monotonic() + interval
        down_since = None      # da quando la connessione è persa
        last_retry = 0.0
        was_connected = True
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=WATCH_SECONDS)
                break
            except asyncio.TimeoutError:
                pass
            now = time.monotonic()
            connected = self._connected(client)

            # Sorveglianza: la libreria tenta UNA sola riconnessione e, se fallisce
            # (Wi-Fi o router giù in quel momento), resta scollegata per sempre.
            if connected:
                if not was_connected:
                    log.info("Sinric Pro di nuovo collegato")
                    self.thermo.remote = "attivo"
                    await self._push("mode")
                    await self._push("setpoint")
                down_since = None
            else:
                if was_connected:
                    log.warning("Connessione a Sinric Pro persa")
                    self.thermo.remote = "non connesso"
                    down_since = now
                    self._drop_queued(client)
                elif now - down_since > GIVE_UP_SECONDS:
                    # ultima risorsa: systemd riavvia il programma (Restart=always)
                    log.error("Sinric Pro scollegato da %d minuti: riavvio il programma",
                              GIVE_UP_SECONDS // 60)
                    os._exit(1)
                elif now - last_retry >= RETRY_SECONDS:
                    last_retry = now
                    log.info("Provo a ricollegarmi a Sinric Pro")
                    ws = getattr(client, "websocket", None)
                    try:
                        if ws is not None and hasattr(ws, "schedule_reconnect"):
                            ws.schedule_reconnect()
                    except Exception as e:
                        log.warning("Riconnessione non avviata: %s", e)
            was_connected = connected

            if now >= next_temp:
                next_temp = now + interval
                if connected:     # da scollegato riempirebbe solo la coda
                    await self._send_temperature()
        self.ready = False
        try:
            await client.stop()
        except Exception:
            pass


# --------------------------------------------------------------------------- main
async def amain(args) -> None:
    cfg = load_config(Path(args.config))
    state_dir = Path(os.environ.get("STATE_DIRECTORY", "").split(":")[0] or BASE_DIR)
    state_path = Path(args.state) if args.state else state_dir / "state.json"

    if args.simulate:
        relay = FakeRelay()
        sensor = SimulatedSensor(relay)
        cfg["control"]["min_on_seconds"] = cfg["control"]["min_off_seconds"] = 5
        cfg["control"]["read_interval_seconds"] = 2
    else:
        r = cfg["relay"]
        relay = GpioRelay(r["chip"], r["line"], r["active_low"])
        sensor = make_sensor(cfg)

    thermo = Thermostat(cfg, sensor, relay, state_path)
    thermo.force_clock_ok = bool(args.simulate)
    stop_thread = threading.Event()
    ctl = threading.Thread(target=control_loop, name="controllo",
                           args=(thermo, float(cfg["control"]["read_interval_seconds"]), stop_thread),
                           daemon=True)
    ctl.start()

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 64   # il valore standard (5) si riempie quando la rete è lenta

    httpd = Server((cfg["web"]["host"], int(cfg["web"]["port"])),
                                make_handler(thermo, BASE_DIR / "web",
                                             {"home_assistant": cfg.get("home_assistant", {}),
                                              "display": cfg.get("display", {}),
                                              "simulate": args.simulate}))
    threading.Thread(target=httpd.serve_forever, name="web", daemon=True).start()
    log.info("Interfaccia su http://%s:%s", cfg["web"]["host"], cfg["web"]["port"])
    sd_notify("READY=1")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    tasks = []
    s = cfg["sinric"]
    if s.get("enabled"):
        if s.get("app_key") and s.get("app_secret") and s.get("device_id"):
            tasks.append(asyncio.create_task(SinricBridge(s, thermo).run(stop)))
        else:
            log.error("Sinric Pro abilitato ma mancano app_key/app_secret/device_id")
            thermo.remote = "da configurare"

    try:
        await stop.wait()
    finally:
        log.info("Arresto in corso…")
        sd_notify("STOPPING=1")
        for t in tasks:
            try:
                await asyncio.wait_for(t, timeout=10)
            except Exception:
                t.cancel()
        stop_thread.set()
        ctl.join(timeout=15)
        httpd.shutdown()
        thermo.shutdown()
        log.info("Caldaia spenta, uscita.")


def main() -> None:
    p = argparse.ArgumentParser(description="Termostato caldaia per Orange Pi Zero 3")
    p.add_argument("--config", default=str(BASE_DIR / "config.json"))
    p.add_argument("--state", default=None, help="file in cui salvare modalità e temperatura")
    p.add_argument("--simulate", action="store_true", help="prova senza sensore e relè")
    p.add_argument("--debug", action="store_true")
    args = p.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(amain(args))


if __name__ == "__main__":
    main()

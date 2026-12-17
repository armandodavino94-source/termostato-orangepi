# Termostato Orange Pi Zero 3 – Guida al software

Aggiornata al 17 dicembre 2026

## Panoramica

Sulla microSD dell'Orange Pi Zero 3 (1 GB) installi DietPi, il programma del termostato (`termostato.py`), il browser leggero Cog per il display e, facoltativamente, il collegamento ad Alexa (Sinric Pro). Home Assistant resta sul server Proxmox e il display ne mostra la dashboard.

| Componente software | Dove gira | A cosa serve |
| --- | --- | --- |
| DietPi (Debian) | Orange Pi | sistema operativo senza desktop |
| `termostato.py` + servizio systemd | Orange Pi | legge il sensore, comanda il relè, serve l'interfaccia su porta 8080 |
| Cog (o Chromium) | Orange Pi | mostra l'interfaccia a schermo intero sul display |
| Sinric Pro | cloud | ponte tra Alexa e l'Orange Pi |
| Home Assistant | VM su Proxmox | dashboard mostrata nella scheda "Casa" |

Per cominciare servono: microSD (meglio SanDisk High Endurance 32 GB), alimentatore USB-C 5 V 3 A, nome e password del Wi-Fi di casa, un PC collegato alla stessa rete e il file `termostato.zip`. Sensore, relè e display possono arrivare dopo: tutto il software si prepara e si prova prima.

## 1. Preparare la microSD

Scrivi sulla microSD l'immagine DietPi per Orange Pi Zero 3 e, prima di accenderla, inserisci i dati del Wi-Fi: così si collega da sola al primo avvio, senza cavo di rete.

1. Da dietpi.com → **Download** scegli **Orange Pi Zero 3** e scarica l'immagine (Debian Bookworm o più recente).
2. Scrivi la microSD con **balenaEtcher** (su Windows va bene anche Rufus).
3. A fine scrittura togli e reinserisci la microSD nel PC: compare una piccola unità **DIETPI\_SETUP**. Se Windows propone di formattare altre unità della microSD, rispondi **No**.
4. Apri `dietpi.txt` con **Notepad++** (o il Blocco note di Windows 10/11) e imposta queste righe:

```
AUTO_SETUP_NET_WIFI_ENABLED=1
AUTO_SETUP_NET_WIFI_COUNTRY_CODE=IT
AUTO_SETUP_TIMEZONE=Europe/Rome
AUTO_SETUP_LOCALE=it_IT.UTF-8
```

5. Apri `dietpi-wifi.txt` e scrivi nome e password della rete tra apici singoli, esattamente come nel router (maiuscole e spazi compresi):

```
aWIFI_SSID[0]='NomeDellaRete'
aWIFI_KEY[0]='PasswordDelWiFi'
```

6. Salva i due file ed espelli la microSD.

Queste impostazioni valgono solo al **primo avvio**: per cambiarle dopo si usa `dietpi-config`, oppure si riscrive la microSD. DietPi cancella `dietpi-wifi.txt` dopo il primo avvio.

## 2. Primo avvio e accesso SSH

Al primo avvio ti colleghi dal PC via SSH: non servono né display né tastiera.

1. Inserisci la microSD nell'Orange Pi e collega l'alimentatore. Il cavo di rete non serve.
2. Aspetta 3–5 minuti: al primo avvio DietPi si collega al Wi-Fi e si aggiorna. Nella pagina del router, tra i dispositivi Wi-Fi, cerca **DietPi** e annota il suo IP (es. `192.168.1.50`).
3. Dal PC apri un terminale (su Windows: PowerShell) e collegati come root:

```bash
ssh root@192.168.1.50
```

4. Alla prima connessione accetta la chiave (`yes`). La password iniziale è `dietpi`.
5. DietPi completa la configurazione: accetta le condizioni e scegli una nuova password (vale sia per `root` sia per l'utente `dietpi`). Quando propone di installare software **non selezionare niente** e conferma con **Install**.
6. Da qui in poi entra con l'utente `dietpi`: `ssh dietpi@192.168.1.50`.

In questa guida sostituisci `192.168.1.50` con l'IP del tuo Orange Pi e, dove compare `tuoutente`, scrivi `dietpi`.

**Se l'Orange Pi non compare nel router** dopo 5 minuti:

- ricontrolla `dietpi-wifi.txt` (nome e password esatti, tra apici) e `AUTO_SETUP_NET_WIFI_ENABLED=1` in `dietpi.txt`, poi riscrivi la microSD: queste impostazioni valgono solo al primo avvio;
- verifica che la rete non sia nascosta e che la banda a 2,4 GHz sia attiva;
- in ultima istanza collega display e tastiera USB, entra come `root` e configura il Wi-Fi con `dietpi-config` → **Network Options: Adapters**.

## 3. Configurazione di base

Aggiorna il sistema, installa i pacchetti e fissa l'indirizzo IP.

**Aggiornamenti e pacchetti**

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y python3-venv python3-libgpiod gpiod i2c-tools curl cog unzip \
  libgles2 libegl1 libegl-mesa0 libgl1-mesa-dri
```

**IP fisso.** Nel router crea una prenotazione DHCP (a volte chiamata "IP statico" o "DHCP reservation") per l'Orange Pi. Fai lo stesso per la macchina virtuale di Home Assistant su Proxmox.

**Fuso orario e Wi-Fi.** Sono già impostati da `dietpi.txt` al primo avvio. Per cambiarli: `sudo dietpi-config` → **Language/Regional Options** (fuso orario) o **Network Options: Adapters** (Wi-Fi).

**Leggerezza.** DietPi è già minimale e tiene i log in RAM, quindi non serve altro. Non installare ambienti desktop: il display usa solo il browser della sezione 7. Per controllare la memoria in qualsiasi momento: `free -h`.

### Wi-Fi stabile

Il chip Wi-Fi della Zero 3 (UWE5622) a volte resta agganciato all’access point ma perde quasi tutti i pacchetti per qualche minuto: SSH resta appeso, la pagina dal telefono non risponde e Alexa si scollega, mentre il display funziona e il carico CPU è basso. Tre accorgimenti:

1. **Risparmio energetico spento**, subito e a ogni avvio:

   ```bash
   sudo apt install -y iw
   sudo iw dev wlan0 set power_save off
   echo 'ACTION=="add", SUBSYSTEM=="net", KERNEL=="wlan0", RUN+="/usr/sbin/iw dev wlan0 set power_save off"' | sudo tee /etc/udev/rules.d/70-wifi-powersave.rules
   ```
2. **Guardiano del Wi-Fi**: se il router (OPNsense, 192.168.1.1) non risponde per 3 minuti di fila, riavvia `wlan0`:

   ```bash
   sudo tee /usr/local/bin/wifi-guardiano.sh >/dev/null <<'EOF'
   #!/bin/sh
   F=/run/wifi-guardiano
   if ping -c3 -W2 192.168.1.1 >/dev/null 2>&1; then
     echo 0 > $F; exit 0
   fi
   N=$(( $(cat $F 2>/dev/null || echo 0) + 1 )); echo $N > $F
   if [ $N -ge 3 ]; then
     logger -t wifi-guardiano "router irraggiungibile da 3 minuti, riavvio wlan0"
     ifdown wlan0; sleep 2; ifup wlan0
     echo 0 > $F
   fi
   EOF
   sudo chmod +x /usr/local/bin/wifi-guardiano.sh
   echo '* * * * * root /usr/local/bin/wifi-guardiano.sh' | sudo tee /etc/cron.d/wifi-guardiano
   ```

   Interventi del guardiano: `sudo journalctl -t wifi-guardiano`.
3. **Rete o access point diverso**: `sudo dietpi-config` → Network Options: Adapters → WiFi → Scan and configure SSID. Aggiungi la nuova rete in uno slot libero, poi svuota lo slot della vecchia. Le reti visibili e il loro segnale: `sudo iw dev wlan0 scan | grep -E "^BSS|SSID|signal"`. Se dopo il cambio l’Orange Pi non risponde, collegalo al router con un cavo di rete e correggi da lì.

Se il guardiano interviene spesso, la soluzione definitiva è il cavo di rete o una chiavetta Wi-Fi USB.

## 4. Attivare l'I2C per il sensore

Il sensore SHT31 usa il bus I2C sui pin 3 e 5, che va attivato con l'overlay `i2c3-ph`.

1. Guarda se esiste già una riga di overlay:

```bash
grep overlays /boot/dietpiEnv.txt
```

2. Apri il file con `sudo nano /boot/dietpiEnv.txt`.
   - Se c'è già una riga `overlays=...`, aggiungi in fondo uno spazio e `i2c3-ph`.
   - Se non c'è, aggiungi la riga `overlays=i2c3-ph`.
3. Salva (Ctrl+O, Invio) ed esci (Ctrl+X), poi riavvia: `sudo reboot`.
4. Dopo il riavvio verifica che il bus esista:

```bash
ls /dev/i2c-*
```

Di solito compare `/dev/i2c-2`: è il numero da mettere in `config.json` alla voce `i2c_bus`. La verifica del sensore si fa quando lo colleghi (sezione 10).

Per il relè non serve attivare niente: il programma usa la linea GPIO 71 (pin 22) e trova da solo il controller giusto.

## 5. Installare il programma del termostato

Il programma va in `/opt/termostato` e parte da solo all'accensione come servizio di sistema.

1. Dal PC, nella cartella dove hai scaricato `termostato.zip`, copialo sull'Orange Pi:

```bash
scp termostato.zip tuoutente@192.168.1.50:/tmp/
```

2. Sull'Orange Pi, estrai e sposta la cartella:

```bash
cd /tmp && unzip termostato.zip
sudo mv /tmp/termostato /opt/termostato
```

3. Crea l'ambiente Python e installa la libreria per Alexa:

```bash
cd /opt/termostato
sudo python3 -m venv --system-site-packages venv
sudo venv/bin/pip install sinricpro
sudo chmod +x kiosk/avvia-display.sh
```

4. Crea il file di configurazione dal modello e proteggilo (conterrà le chiavi di Alexa):

```bash
sudo cp config.example.json config.json
sudo chmod 600 config.json
sudo nano config.json
```

Per ora controlla solo `"i2c_bus"` (il numero trovato nella sezione 4). Tutte le voci sono spiegate nella sezione 11.

5. Installa il servizio e attiva l'avvio automatico:

```bash
sudo cp systemd/termostato.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable termostato
```

Non avviarlo ancora: senza sensore e relè collegati va fatto girare in modalità prova (sezione successiva).

### Aggiornare un file

Quando ricevi una versione nuova di un singolo file (per esempio `index.html` o `touchfix.py`), copialo dal PC nella cartella home dell’Orange Pi. Dalla cartella del PC dove l’hai scaricato:

```bash
scp -O index.html touchfix.py dietpi@192.168.1.57:/home/dietpi/
```

Poi, sull’Orange Pi, mettilo al suo posto e riavvia i servizi:

```bash
sudo cp ~/index.html /opt/termostato/web/index.html
sudo cp ~/touchfix.py /opt/termostato/touchfix/touchfix.py
sudo systemctl restart touchfix termostato
```

| File | Dove va |
| --- | --- |
| `termostato.py` | `/opt/termostato/termostato.py` |
| `index.html` | `/opt/termostato/web/index.html` |
| `touchfix.py` | `/opt/termostato/touchfix/touchfix.py` |
| `avvia-display.sh` | `/opt/termostato/kiosk/avvia-display.sh` |

Senza `-O`, `scp` si ferma con l’errore “sftp-server non esistente”: DietPi usa Dropbear, che non ha SFTP.

## 6. Modalità prova senza hardware

In modalità prova il programma simula stanza, sensore e relè: puoi usare interfaccia, Alexa e Home Assistant prima che arrivino i componenti.

1. Aggiungi l'opzione `--simulate` al servizio:

```bash
sudo systemctl edit termostato
```

Nell'editor che si apre, nello spazio indicato in alto, inserisci:

```ini
[Service]
ExecStart=
ExecStart=/opt/termostato/venv/bin/python /opt/termostato/termostato.py --config /opt/termostato/config.json --simulate
```

2. Salva, esci e avvia:

```bash
sudo systemctl start termostato
sudo journalctl -u termostato -f
```

Nel log deve comparire `Interfaccia su http://0.0.0.0:8080`. Esci dal log con Ctrl+C (il programma continua a girare).

3. Dal telefono o dal PC apri `http://192.168.1.50:8080`. Alza la temperatura desiderata: dopo qualche secondo compare "Caldaia accesa" e la temperatura simulata sale.

## 7. Display touch

All'accensione l'Orange Pi entra da solo col tuo utente e apre l'interfaccia a schermo intero con Cog. Si può configurare anche senza display collegato.

1. Dai al tuo utente l'accesso a schermo e touch:

```bash
sudo usermod -aG video,input,render tuoutente
```

2. Attiva il login automatico sullo schermo:

```bash
sudo systemctl edit getty@tty1
```

Inserisci (con il tuo nome utente):

```ini
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin tuoutente --noclear %I $TERM
```

3. Fai partire l'interfaccia dopo il login sullo schermo (non nelle sessioni SSH):

```bash
cat >> ~/.bash_profile <<'EOF'
[ -f ~/.bashrc ] && . ~/.bashrc
if [ "$(tty)" = "/dev/tty1" ]; then
  exec /opt/termostato/kiosk/avvia-display.sh
fi
EOF
```

4. Quando il display è collegato, riavvia con `sudo reboot`. Dopo circa un minuto compare il termostato.

**Standby.** Dopo 5 minuti senza tocchi lo schermo diventa nero con ora e temperatura in tenue; il primo tocco lo riaccende. Si regola in `config.json` (sezione 11).

**Scheda Sistema.** Mostra temperatura di CPU e GPU, uso del processore e carico medio, memoria e swap, spazio libero sulla microSD, IP e segnale Wi-Fi, tempo dall'avvio e stato di sensore, Alexa e modalità prova. I valori si aggiornano ogni 3 secondi solo mentre la scheda è aperta; la temperatura diventa gialla sopra 65 °C e rossa sopra 80 °C.

**Se l'immagine è tagliata o sfocata**, apri `sudo nano /boot/dietpiEnv.txt` e aggiungi `video=HDMI-A-1:800x480@60` in fondo alla riga `extraargs=` già presente, separato da uno spazio. Non creare una seconda riga `extraargs=`. Esempio:

```
extraargs=fsck.repair=yes net.ifnames=0 video=HDMI-A-1:800x480@60
```

Poi riavvia.

**Se Cog non va bene** (schermo nero, tocchi ignorati, Home Assistant che non si apre), passa a Chromium, più pesante ma più compatibile. Lo script lo usa da solo quando Cog non è installato:

```bash
sudo apt install -y cage chromium && sudo apt remove -y cog
```

### Display LAFVIN 5" (touch QDtech MPI5001): correzioni necessarie

Con questo display e DietPi servono tre correzioni, già incluse in `termostato.zip`.

**1. Grafica.** Cog deve usare la GPU: lo script `kiosk/avvia-display.sh` lo avvia con `--platform-params=renderer=gles`, e servono le librerie grafiche della sezione 3 (`libgles2 libegl1 libegl-mesa0 libgl1-mesa-dri`). Senza, la pagina si carica ma lo schermo resta sulla console.

**2. Touch che finisce sempre in basso a destra.** Il kernel di DietPi non ha il driver multitouch e legge male le coordinate. Il servizio `touchfix` crea un touchscreen virtuale corretto:

```bash
sudo cp -r /tmp/termostato/touchfix /opt/termostato/
sudo cp /tmp/termostato/systemd/touchfix.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now touchfix
```

Cosa fa touchfix, oltre a scegliere le coordinate giuste:

- **Rilascio senza coordinate.** Quando sollevi il dito il pannello manda 0,0. Touchfix non le inoltra: altrimenti il dito “salta” nell’angolo in alto a sinistra e i tocchi veloci non fanno scattare i pulsanti (funzionano solo + e −, o le pressioni lunghe).
- **Bordi dello schermo.** Un tocco proprio sul bordo destro (X=800) o in basso (Y=480) viene ricostruito correttamente, anche se il kernel ne scarta una coordinata.
- **Rilascio perso.** Se a dito appoggiato il pannello tace per più di 0,35 s, touchfix manda il rilascio da solo.
- **Reset USB.** Il touchscreen virtuale viene creato una volta sola: se il pannello si scollega e si ricollega, il browser continua a usare lo stesso dispositivo.

**4. Il touch smette di rispondere dopo molte ore.** Disattiva il risparmio energetico USB: in `/boot/dietpiEnv.txt` aggiungi `usbcore.autosuspend=-1` alla riga `extraargs=`, poi riavvia. Per controllare se il pannello manda i tocchi:

```bash
sudo systemctl stop touchfix
sudo evtest          # scegli QDtech, tocca lo schermo, Ctrl+C per uscire
sudo systemctl start touchfix
```

Ogni tocco deve dare un pacchetto con `BTN_TOUCH 1` e uno con `BTN_TOUCH 0`. Se ci sono, il pannello è a posto e il problema è in touchfix o nella pagina: aggiorna entrambi (sezione 5, Aggiornare un file).

**3. La scheda non si avvia con il touch collegato.** U-Boot accende le porte USB all'avvio (`preboot=usb start`) e si blocca sul touch. Lo script `tools/uboot-senza-usb.sh` toglie quel comando (8 byte) e blocca gli aggiornamenti di U-Boot. Prima fai un backup completo della microSD con Win32 Disk Imager.

```bash
sudo bash /tmp/termostato/tools/uboot-senza-usb.sh          # solo controlli
sudo bash /tmp/termostato/tools/uboot-senza-usb.sh --scrivi # applica
```

Per annullare: `sudo dd if=/root/u-boot-originale.bin of=/dev/mmcblk0 bs=1k seek=8 conv=fsync` e `sudo apt-mark unhold linux-u-boot-orangepizero3-current`.

### Programma settimanale

Sul display il termostato ha tre modalità: **Manuale** (temperatura fissa), **Programma** (fasce orarie) e **Spento** (con antigelo).

1. Apri la scheda **Orari** nella barra laterale e scegli il giorno.
2. Tocca **+ Aggiungi fascia** e regola con − e + l'ora di inizio (passi di 15 minuti) e la temperatura. Tieni premuto per far scorrere il valore; **✕** elimina la fascia.
3. Con **Copia su lun–ven** o **Copia su tutti** ripeti le fasce del giorno scelto.
4. Tocca **Salva**, poi nella scheda Clima scegli **Programma**.

Ogni fascia vale fino alla successiva, anche oltre la mezzanotte. All'inizio non c'è nessuna fascia. Una temperatura cambiata a mano (o con Alexa) vale fino alla fascia successiva. Finché l'ora non è sincronizzata da internet, il programma resta in pausa e mantiene l'ultima temperatura. Con Alexa: "Alexa, imposta Termostato in modalità automatica" attiva il Programma.

## 8. Alexa con Sinric Pro

Alexa comanda il termostato attraverso Sinric Pro: l'Orange Pi tiene aperta una connessione verso Sinric, quindi non serve aprire porte sul router. Funziona anche in modalità prova.

1. Registrati su **sinric.pro** (piano gratuito).
2. **Devices → Add Device**: nome **Termostato** (è il nome da usare con Alexa), tipo **Thermostat**, stanza a scelta. Salva e copia il **Device ID**.
3. **Credentials**: copia **App Key** e **App Secret**.
4. Sull'Orange Pi apri `sudo nano /opt/termostato/config.json` e compila la parte `sinric`:

```json
"sinric": {
  "enabled": true,
  "app_key": "la-tua-app-key",
  "app_secret": "il-tuo-app-secret",
  "device_id": "il-tuo-device-id",
  "temperature_interval_seconds": 120
}
```

5. Riavvia il programma: `sudo systemctl restart termostato`. Nell'interfaccia, in basso a destra, deve comparire **Alexa: attivo**.
6. Nell'app Alexa: **Altro → Skill e giochi → cerca "Sinric Pro" → Abilita**, accedi con l'account Sinric, poi **Scopri dispositivi**.

Comandi di prova:

- "Alexa, imposta Termostato a 21 gradi"
- "Alexa, spegni Termostato" / "Alexa, accendi Termostato"
- "Alexa, metti Termostato in modalità eco" (porta a 17 °C)

Le modifiche fatte dal display arrivano anche all'app Alexa; la temperatura della stanza viene inviata ogni 2 minuti. Senza internet i comandi vocali non funzionano, ma display e caldaia sì.

**Riconnessione automatica.** La libreria Sinric Pro tenta una sola riconnessione: se fallisce, Alexa resterebbe sorda fino al riavvio. Il termostato controlla la connessione ogni 30 s, riprova ogni minuto e, dopo 15 minuti senza successo, si riavvia da solo (systemd lo fa ripartire). Quando la connessione torna, invia ad Alexa modo e temperatura impostata attuali. Per vedere cadute e riconnessioni:

```bash
sudo journalctl -u termostato | grep -i "sinric pro"
```

## 9. Home Assistant sul display

La scheda "Casa" del display mostra una dashboard di Home Assistant (VM su Proxmox). Servono tre passi in Home Assistant e uno sull'Orange Pi.

**In Home Assistant**

1. **Dashboard per il display.** Impostazioni → Plance → Aggiungi plancia. Tienila leggera (poche schede grandi, niente telecamere, mappe o grafici lunghi) e annota il suo indirizzo, es. `http://192.168.1.20:8123/dashboard-display/0`.
2. **Utente per il display.** Impostazioni → Persone → Utenti → Aggiungi utente "display", non amministratore. Poi apri `http://192.168.1.20:8123/config/users`, seleziona "display" e copia il suo **ID** (non il nome).
3. **Consentire la visualizzazione e l'accesso automatico.** Installa l'add-on **File editor**, apri `configuration.yaml` e aggiungi (con l'IP dell'Orange Pi e l'ID copiato):

```yaml
homeassistant:
  auth_providers:
    - type: trusted_networks
      trusted_networks:
        - 192.168.1.50/32
      trusted_users:
        192.168.1.50/32: ID_UTENTE_DISPLAY
      allow_bypass_login: true
    - type: homeassistant
```

- `trusted_networks` deve stare prima di `homeassistant`, e la riga `- type: homeassistant` non va tolta, altrimenti gli accessi con password smettono di funzionare.
- Se hai già una sezione `homeassistant:` nel file, aggiungi le righe dentro quella esistente invece di duplicarla.
- **X-Frame-Options** non si imposta più in `configuration.yaml`: un blocco `http:` viene ignorato e Home Assistant mostra un avviso di riparazione. Vai invece in **Impostazioni → Sistema → Rete** e disattiva **Send X-Frame-Options**.

Controlla la configurazione (Strumenti per sviluppatori → YAML → Verifica configurazione) e riavvia Home Assistant.

**Sull'Orange Pi**

In `config.json` inserisci l'indirizzo della dashboard e riavvia con `sudo systemctl restart termostato`:

```json
"home_assistant": {
  "url": "http://192.168.1.20:8123/dashboard-display/0",
  "return_to_thermostat_seconds": 300,
  "preload": false
}
```

Sul display compare la barra laterale con le schede **Clima** e **Casa**. Se Proxmox si avvia dopo l'Orange Pi, tocca **Ricarica** nella barra.

## 10. Messa in servizio con i componenti

Quando arrivano sensore, relè e display, collegali, verifica che funzionino e togli la modalità prova. La caldaia si collega per ultima.

| Componente | Filo | Pin Orange Pi (connettore a 26 pin) |
| --- | --- | --- |
| SHT31 | VIN | 1 (3,3 V) |
| SHT31 | SDA | 3 |
| SHT31 | SCL | 5 |
| SHT31 | GND | 9 |
| Ventola 5 V | + | 2 (5 V) |
| Ventola 5 V | − | 6 (GND) |
| Relè 3 V | VCC | 17 (3,3 V) |
| Relè 3 V | GND | 20 |
| Relè 3 V | IN | 22 (PC7) |
| Relè 3 V | COM + NO | morsetti TA della caldaia |

Display: micro-HDMI + USB-A (touch). Alimentazione: USB-C 5 V 3 A.

Collega tutto a scheda spenta e con il touch scollegato; i pin 4 e 7 restano liberi (il 7 è collegato al chip di alimentazione).

**Il pin 1** è all’estremità del connettore opposta alla porta USB-C, nella fila interna (verso i chip). La fila esterna, sul bordo della scheda, ha i pin pari: 2 e 4 sono i 5 V.

**Ventola sul connettore a 13 pin (alternativa).** La ventola può prendere i 5 V anche dai primi due pin del connettore a 13 pin vicino alla porta Ethernet: pin 1 = 5 V (filo rosso), pin 2 = GND (filo nero). È la stessa alimentazione dell’USB-C e lascia liberi i pin 2 e 6. Su molte schede quel connettore ha solo i fori: va saldata una striscia di pin. Prima di collegare, misura circa +5 V tra i due pin a scheda accesa.

1. Spegni con `sudo poweroff`, aspetta che il LED si spenga e stacca l'alimentatore.
2. Collega sensore, relè, ventola e display come nello schema dei collegamenti (relè da 3 V: VCC pin 17, GND pin 20, IN pin 22). **Non collegare ancora la caldaia.**
3. Riaccendi e verifica il sensore: nella tabella deve comparire `44`.

```bash
sudo i2cdetect -y 2
```

Se la tabella è vuota il problema è nei collegamenti, non nel software. A scheda accesa misura con il tester, puntale nero sul pin 9 (GND):

| Puntale rosso | Valore atteso | Se no |
| --- | --- | --- |
| Pin 1 (VIN) | \~3,3 V | sensore non alimentato, pin contati dalla parte sbagliata |
| Pin 3 (SDA) | \~3,3 V | a 0 V: corto o filo sul pin sbagliato |
| Pin 5 (SCL) | \~3,3 V | a 0 V: corto o filo sul pin sbagliato |

Tutto a 3,3 V e tabella ancora vuota: prova a scambiare SDA e SCL e controlla le saldature del modulo. Se compare `45` invece di `44`, il pin ADDR del modulo è collegato a VCC: metti `"address": "0x45"` in `config.json`.

4. Togli la modalità prova e riavvia il programma:

```bash
sudo systemctl revert termostato
sudo systemctl restart termostato
sudo journalctl -u termostato -f
```

Nel log non devono comparire errori "Lettura sensore fallita" e l'interfaccia deve mostrare la temperatura vera della stanza.

5. **Prova del relè.** Alza la temperatura desiderata sopra quella attuale: si sente il clic del relè e nel log compare "Caldaia ACCESA". Abbassala sotto: dopo al massimo 3 minuti (tempo minimo di accensione) il relè si rilascia. Se fa l'opposto, metti `"active_low": true` in `config.json` e riavvia.
6. **Collegamento alla caldaia.** A caldaia spenta e senza corrente, misura la tensione sui morsetti TA del vecchio termostato. Collega i due fili ai contatti **COM** e **NO** del relè. Se sui morsetti ci sono 230 V, fai fare questo passo a un elettricista.
7. **Taratura.** Dopo qualche ora confronta la temperatura con un termometro affidabile. Se c'è differenza, correggila con `"offset"` nella sezione `sensor` di `config.json` (es. `-0.5`).

## 11. Riferimento di config.json

Tutte le impostazioni stanno in `/opt/termostato/config.json`. Dopo ogni modifica: `sudo systemctl restart termostato`. Modalità e temperatura scelte dall'utente si salvano a parte in `/var/lib/termostato/state.json` e sopravvivono ai riavvii.

| Voce | Predefinito | Significato |
| --- | --- | --- |
| `sensor.type` | `sht3x` | tipo di sensore: `sht3x`, `sht4x` o `ds18b20` |
| `sensor.i2c_bus` | `2` | numero del bus I2C (`/dev/i2c-2`) |
| `sensor.address` | `0x44` | indirizzo I2C del sensore |
| `sensor.offset` | `0.0` | correzione della lettura in °C |
| `relay.line` | `71` | linea GPIO del relè (pin 22) |
| `relay.active_low` | `false` | `true` per relè che scattano con livello basso |
| `control.hysteresis` | `0.3` | accende a set − 0,3 °C, spegne a set + 0,3 °C |
| `control.min_setpoint` / `max_setpoint` | `5` / `28` | limiti della temperatura impostabile (°C) |
| `control.default_setpoint` | `20` | temperatura al primo avvio (°C) |
| `control.eco_setpoint` | `17` | temperatura della modalità eco di Alexa (°C) |
| `control.antifreeze` | `5` | minimo garantito in modalità Spento (°C); `null` disattiva |
| `control.min_on_seconds` / `min_off_seconds` | `180` / `180` | tempo minimo prima di cambiare stato (s) |
| `control.read_interval_seconds` | `10` | intervallo tra le letture (s) |
| `control.sensor_timeout_seconds` | `300` | senza letture valide per questo tempo la caldaia si spegne (s) |
| `web.port` | `8080` | porta dell'interfaccia |
| `display.standby_minutes` | `5` | minuti senza tocchi prima dello standby; `0` = mai |
| `display.standby_clock` | `true` | in standby mostra ora e temperatura; `false` = nero |
| `home_assistant.url` | vuoto | indirizzo della dashboard; vuoto = scheda Casa nascosta |
| `home_assistant.return_to_thermostat_seconds` | `300` | ritorno automatico al termostato (s); `0` = mai |
| `home_assistant.preload` | `false` | `true` carica Home Assistant all'avvio (più RAM) |
| `sinric.enabled` | `false` | attiva Alexa |
| `sinric.app_key` / `app_secret` / `device_id` | vuoti | chiavi di Sinric Pro |
| `sinric.temperature_interval_seconds` | `120` | invio della temperatura ad Alexa (s, minimo 60) |

## 12. Comandi utili e problemi frequenti

**Comandi**

| Cosa | Comando |
| --- | --- |
| Vedere il log in tempo reale | `sudo journalctl -u termostato -f` |
| Riavviare il programma | `sudo systemctl restart termostato` |
| Stato del programma | `systemctl status termostato` |
| Modificare le impostazioni | `sudo nano /opt/termostato/config.json` |
| Stato attuale (temperatura, relè) | `curl -s localhost:8080/api/state` |
| Memoria libera | `free -h` |
| Verificare il sensore | `sudo i2cdetect -y 2` |
| Aggiornare il sistema | `sudo apt update && sudo apt full-upgrade -y` |
| Riavviare / spegnere l'Orange Pi | `sudo reboot` / `sudo poweroff` |

**Problemi frequenti**

| Sintomo | Cosa controllare |
| --- | --- |
| Avviso rosso "Sensore: …" | cavi SDA/SCL, `i2cdetect`, valore di `i2c_bus` |
| Il relè non scatta | VCC sul pin giusto (17 per il modulo da 3 V, 4 per quello da 5 V); prova `"active_low": true` |
| "Alexa: non connesso" | connessione internet, chiavi in `config.json` senza spazi, log del programma |
| Alexa non trova il dispositivo | skill Sinric Pro attiva e collegata, poi di nuovo "Scopri dispositivi" |
| Scheda "Casa" vuota o "connessione rifiutata" | `Send X-Frame-Options disattivato (Impostazioni → Sistema → Rete)`, indirizzo che si apre dal PC, poi **Ricarica** |
| Home Assistant chiede la password | `trusted_networks` con l'IP fisso dell'Orange Pi e l'ID dell'utente "display" |
| Il display resta nero | login automatico attivo, `video=HDMI-A-1:800x480@60 nella riga extraargs`, prova Chromium al posto di Cog |
| Display lento | `free -h`, dashboard di Home Assistant più semplice, `"preload": false` |
| Ora sbagliata in standby | `sudo timedatectl set-timezone Europe/Rome` |
| Pagina non raggiungibile dal telefono | stesso Wi-Fi di casa, IP giusto, programma attivo (`systemctl status termostato`) |
| i2cdetect -y 2 non mostra 44 | conteggio dei pin (pin 1 lontano dall’USB-C, fila interna), 3,3 V su pin 1, 3 e 5, SDA/SCL scambiati (sezione 10) |
| Il touch risponde solo a + e −, o solo tenendo premuto | touchfix.py e index.html aggiornati (sezione 7, punto 2), poi sudo systemctl restart touchfix termostato |
| Il touch smette di funzionare dopo ore | usbcore.autosuspend=-1 nella riga extraargs, sudo journalctl -u touchfix -n 30, prova con evtest (sezione 7, punto 4) |
| SSH resta appeso, la pagina dal telefono non risponde, Alexa si scollega (il display va) | Wi-Fi che perde pacchetti: risparmio energetico spento, guardiano del Wi-Fi, altra rete o cavo (sezione 3, Wi-Fi stabile) |
| Alexa a volte non risponde | sudo journalctl -u termostato \| grep -i “sinric pro”: cadute e riconnessioni; se coincidono con SSH bloccato è il Wi-Fi |

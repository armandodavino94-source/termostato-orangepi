Guida completa: [GUIDA.md](GUIDA.md)
# Termostato per caldaia con Orange Pi Zero 3

Sostituisce il termostato ambiente della caldaia autonoma. Offre:

- **regolazione automatica** con isteresi e tempi minimi di accensione/spegnimento, così la caldaia non fa cicli troppo brevi
- **display touch** a schermo intero; la stessa pagina si apre anche dal telefono: `http://IP-ORANGEPI:8080`
- **Home Assistant sul display**: una barra laterale permette di passare dal termostato alla tua dashboard di Home Assistant e viceversa
- **Alexa**: "imposta il termostato a 21 gradi", "spegni il termostato" (tramite Sinric Pro, piano gratuito)
- **sicurezza**: senza letture valide dal sensore per 5 minuti la caldaia si spegne. Se il programma si blocca, systemd lo riavvia. In modalità "Spento" resta attiva la protezione antigelo a 5 °C

---

## 0. Preparare l'Orange Pi prima che arrivino i componenti

Bastano la microSD, un alimentatore USB-C (anche un caricatore del telefono da almeno 2 A, per ora) e un **cavo di rete** collegato al router. Il display non serve: ti colleghi dal PC.

1. **Scrivi Armbian sulla microSD.** Scarica da armbian.com la versione *Orange Pi Zero 3 → Debian Minimal/IOT* e scrivila con **USBImager** o **balenaEtcher**.
2. **Primo avvio.** Inserisci la microSD, collega il cavo di rete e accendi. Dopo circa un minuto cerca l'IP della scheda nella pagina del router, tra i dispositivi collegati (nome "orangepizero3"). Poi, dal PC:
   ```bash
   ssh root@IP-ORANGEPI      # password iniziale: 1234
   ```
   Al primo accesso Armbian ti fa cambiare la password di root e creare il tuo utente.
3. **IP fisso.** Nel router crea una "prenotazione DHCP" per l'Orange Pi, così l'indirizzo non cambia più. Serve per Home Assistant e per aprire l'interfaccia dal telefono.
4. **Wi-Fi (facoltativo).** Se poi la vuoi senza cavo: `sudo nmtui` → *Activate a connection* → scegli la rete.
5. **Aggiorna e installa tutto** (sezioni 3, 4 e 5):
   ```bash
   sudo apt update && sudo apt full-upgrade -y
   sudo apt install -y python3-venv python3-libgpiod gpiod i2c-tools curl cog \
  libgles2 libegl1 libegl-mesa0 libgl1-mesa-dri
   ```
   - Aggiungi l'overlay `i2c3-ph` come spiegato nella sezione 3.
   - Copia il programma e installalo come nella sezione 4.
   - Prepara login automatico e `~/.bash_profile` come nella sezione 5. Senza display collegato semplicemente non si vede nulla.
6. **Fai girare il termostato in modalità prova**, con stanza e relè simulati:
   ```bash
   sudo systemctl edit termostato
   ```
   Inserisci:
   ```
   [Service]
   ExecStart=
   ExecStart=/opt/termostato/venv/bin/python /opt/termostato/termostato.py --config /opt/termostato/config.json --simulate
   ```
   Poi `sudo systemctl restart termostato` e apri dal telefono `http://IP-ORANGEPI:8080`. Puoi provare tutta l'interfaccia, compresa la scheda Home Assistant.
7. **Alexa.** Configura Sinric Pro (sezione 6). Funziona anche in modalità prova: "Alexa, imposta Termostato a 22 gradi" cambia la temperatura sul telefono e nel log compare il relè simulato che si accende.
8. **Home Assistant.** Fai fin d'ora le due impostazioni della sezione 5b (X-Frame-Options e accesso automatico).

**Quando arrivano i componenti:** collega sensore e relè **a scheda spenta**. Poi togli la modalità prova con `sudo systemctl revert termostato && sudo systemctl restart termostato`, controlla il sensore con `sudo i2cdetect -y 2` e collega il display.

## 1. Materiale

| Componente | Note |
|---|---|
| Orange Pi Zero 3 | va bene anche da 1 GB, seguendo i consigli di alleggerimento (sezioni 3 e 5) |
| microSD 16 GB o più, alimentatore USB-C 5 V 3 A | il display è alimentato dalla stessa scheda |
| Sensore **SHT31** (modulo GY-SHT31-D) | in alternativa SHT30/SHT35 oppure SHT40/41 (`"type": "sht4x"`) |
| Modulo relè 1 canale **con comando a livello alto, compatibile 3,3 V** | contatti con COM e NO. Va bene anche un modulo con jumper H/L impostato su H |
| Display **5" HDMI touch capacitivo 800×480 con touch via USB** | per esempio i modelli Waveshare 5" HDMI |
| Cavo micro-HDMI → HDMI, cavo USB, cavetti dupont femmina-femmina, scatola | |

## 2. Collegamenti

Connettore a 26 pin dell'Orange Pi Zero 3 (pin 1 = quadratino):

```
            3.3V [ 1] [ 2] 5V
   SDA (SHT31)   [ 3] [ 4] 5V   ← VCC relè (solo modulo da 5 V)
   SCL (SHT31)   [ 5] [ 6] GND  ← GND relè (modulo da 5 V)
                 [ 7] [ 8]
   GND (SHT31) → [ 9] [10]
                 [11] [12]
                 [13] [14]
                 [15] [16]
  VCC relè 3 V → [17] [18]
                 [19] [20] GND  ← GND relè (modulo da 3 V)
                 [21] [22] PC7  ← IN relè
                 [23] [24]
                 [25] [26]
```

| Da | A pin Orange Pi |
|---|---|
| SHT31 VIN | 1 (3,3 V) |
| SHT31 GND | 9 (GND) |
| SHT31 SDA | 3 (PH5) |
| SHT31 SCL | 5 (PH4) |
| Relè IN | **22 (PC7, linea GPIO 71)** |

**Alimentazione del relè**: va presa dal connettore dell'Orange Pi, ma **dal pin giusto per il tuo modulo**. Guarda la tensione scritta sul relè blu (es. "SRD-03VDC" = 3 V, "SRD-05VDC" = 5 V):

| Modulo | VCC | GND | Note |
|---|---|---|---|
| **Da 3 V** (es. ALAMSCN 3 V) | **17** (3,3 V) | 20 (GND) | non collegarlo ai 5 V: la bobina si scalda e si rovina |
| **Da 5 V** con jumper H/L | **4** (5 V) | 6 (GND) | jumper su **H**; ai 3,3 V il relè scatterebbe male o non scatterebbe |

Il pin IN va sempre al **22**: il comando a 3,3 V del GPIO va bene per entrambi i tipi. Se il modulo ha anche un jumper **JD-VCC**, lascialo inserito.

- Il **pin 7 è evitato di proposito**: sull'Orange Pi Zero 3 è collegato all'interrupt del chip di alimentazione.
- I pin 3 e 5 hanno già le resistenze di pull-up sulla scheda, quindi non ne servono altre.
- **Lato caldaia**: i morsetti **COM** e **NO** del relè vanno ai due fili del vecchio termostato (morsetti "TA" della caldaia). Il contatto NO è aperto quando il relè è a riposo, quindi senza comando la caldaia resta spenta.
- **Prima di toccare i fili della caldaia**, togli corrente e misura con il tester la tensione sui morsetti TA. In alcune caldaie ci sono 230 V. Il relè li regge, ma i cavi devono essere adatti, isolati e fuori dalla portata di chi tocca l'elettronica. Se hai dubbi, fai fare questo collegamento a un elettricista.
- Monta il sensore a 1–1,5 m da terra, lontano dall'Orange Pi e dal display (scaldano entrambi), dai termosifoni e dalle finestre. Per l'I²C usa un cavo di al massimo 1 m circa.

## 3. Sistema operativo

1. Scrivi sulla microSD **Armbian per Orange Pi Zero 3, versione Debian "Minimal / IOT"** (Bookworm o più recente). È la variante più leggera: niente desktop, solo i servizi essenziali. Evita le versioni Ubuntu e quelle con desktop.
   - *Alternativa equivalente*: **DietPi** per Orange Pi Zero 3, anch'esso basato su Debian e minimale. Questa guida però usa i nomi e i file di Armbian (per esempio `/boot/armbianEnv.txt`), che su DietPi sono diversi.
2. Al primo avvio crea l'utente e collega il Wi-Fi (`sudo armbian-config` → Network).
3. Pacchetti:
   ```bash
   sudo apt update
   sudo apt install -y python3-venv python3-libgpiod gpiod i2c-tools curl
   ```
4. Attiva l'I²C sui pin 3/5. Apri il file con `sudo nano /boot/armbianEnv.txt` e aggiungi `i2c3-ph` alla riga `overlays=`. Se la riga non c'è, creala:
   ```
   overlays=i2c3-ph
   ```
   Poi riavvia con `sudo reboot`.
5. Verifica il sensore:
   ```bash
   ls /dev/i2c-*          # di solito compare /dev/i2c-2
   sudo i2cdetect -y 2    # deve comparire "44"
   ```
   Se il bus ha un altro numero, scrivilo in `config.json` alla voce `"i2c_bus"`.

### Alleggerire il sistema (1 GB di RAM)

- **Memoria compressa (zram)**: Armbian la attiva già. Verifica con `zramctl`: deve comparire `/dev/zram0`. È una specie di "RAM in più" ottenuta comprimendo la memoria, molto più veloce dello swap su microSD.
- **Bluetooth**: se non ti serve, `sudo systemctl disable --now bluetooth` (il termostato e Alexa non lo usano).
- **Niente desktop**: non installare ambienti grafici. Al display basta il browser della sezione 5, che si avvia da solo.
- **Log in RAM**: Armbian li tiene già in memoria per non consumare la microSD. Non attivare log su disco più grandi.
- Per vedere quanta memoria resta libera: `free -h`. Con termostato e display attivi dovresti restare sotto i 600–700 MB usati.

## 4. Installazione del programma

Dal PC copia la cartella sull'Orange Pi:

```bash
scp -r termostato utente@IP-ORANGEPI:/tmp/
```

Poi, sull'Orange Pi:

```bash
sudo mv /tmp/termostato /opt/termostato
cd /opt/termostato
sudo python3 -m venv --system-site-packages venv
sudo venv/bin/pip install sinricpro
sudo cp config.example.json config.json
sudo chmod 600 config.json
sudo nano config.json        # vedi sezione 6 per Alexa

sudo cp systemd/termostato.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now termostato
journalctl -u termostato -f  # log in tempo reale
```

Apri `http://IP-ORANGEPI:8080` dal telefono: devi vedere la temperatura.

**Prova del relè**: alza la temperatura desiderata sopra quella attuale. Dovresti sentire il "clic" del relè e nel log comparirà "Caldaia ACCESA". Se il relè fa l'opposto (si accende quando dovrebbe spegnersi), imposta `"active_low": true`.

## 5. Display touch (modalità chiosco)

Per il display usiamo **Cog**, un browser minimale basato su WebKit, lo stesso motore di Safari. Disegna direttamente sullo schermo, senza finestre né compositor, e occupa molta meno RAM di Chromium.

```bash
sudo apt install -y cog
sudo chmod +x /opt/termostato/kiosk/avvia-display.sh
sudo usermod -aG video,input,render $USER
```

Attiva il login automatico sul display con `sudo systemctl edit getty@tty1` e inserisci queste righe (sostituisci `TUOUTENTE`):

```
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin TUOUTENTE --noclear %I $TERM
```

Aggiungi in fondo a `~/.bash_profile`:

```bash
if [ "$(tty)" = "/dev/tty1" ]; then
  exec /opt/termostato/kiosk/avvia-display.sh
fi
```

Riavvia. Il display mostrerà l'interfaccia a schermo intero, senza cursore.

- **Se Cog non funziona bene** (schermo nero, tocchi non riconosciuti, Home Assistant che non si apre), passa a Chromium, più pesante ma più compatibile: `sudo apt install -y cage chromium && sudo apt remove -y cog`. Lo script usa automaticamente Chromium quando Cog non è installato.
- Se l'immagine è tagliata o non compare, aggiungi a `/boot/armbianEnv.txt` la riga `extraargs=video=HDMI-A-1:800x480@60`.
- I tasti + e − si possono **tenere premuti** per cambiare la temperatura velocemente. Il valore viene inviato 0,7 s dopo l'ultimo tocco.

**Standby**: dopo 5 minuti senza tocchi lo schermo diventa nero e mostra solo l'ora e la temperatura in tenue. La scritta si sposta un poco ogni minuto. Il primo tocco riaccende lo schermo senza premere nessun pulsante, e al risveglio compare sempre il termostato. Se il sensore si guasta, lo schermo si riaccende da solo per mostrare l'avviso. Sul telefono lo standby non scatta mai. In `config.json`:

```json
"display": { "standby_minutes": 5, "standby_clock": true }
```

- `standby_minutes`: minuti senza tocchi prima dello standby (0 = mai).
- `standby_clock`: `false` per uno schermo completamente nero.
- Per avere l'ora giusta imposta il fuso orario: `sudo timedatectl set-timezone Europe/Rome`.
- I tocchi fatti dentro Home Assistant la pagina non li vede tutti. Se usi a lungo la scheda "Casa", lo standby potrebbe scattare prima del previsto.
- Il nero di uno schermo LCD lascia comunque la retroilluminazione accesa: consuma poco ma non è uno spegnimento vero. Per spegnerla del tutto, quando il display è montato si può provare a staccare il segnale HDMI durante lo standby. Non tutti i pannelli spengono la retroilluminazione quando manca il segnale.

## 5b. Home Assistant sul display

Se in `config.json` indichi l'indirizzo di Home Assistant, sul display compare una barra laterale con due schede:

- **Clima**: il termostato. La scheda mostra sempre la temperatura attuale, in arancione quando la caldaia è accesa.
- **Casa**: la dashboard di Home Assistant. In basso c'è il pulsante **Ricarica**.

Sul telefono la barra sta in basso.

```json
"home_assistant": {
  "url": "http://192.168.1.20:8123/lovelace/0",
  "return_to_thermostat_seconds": 300,
  "preload": false
}
```

- `url`: l'indirizzo della dashboard da mostrare. Lascialo vuoto per nascondere la scheda.
- `return_to_thermostat_seconds`: dopo questo tempo il display torna da solo al termostato (0 = mai). Il conto riparte quando tocchi il display, ma i tocchi fatti dentro Home Assistant la pagina non li vede tutti, quindi conviene un valore generoso.
- `preload`: con `true` Home Assistant viene caricato in background all'avvio, così il cambio di scheda è istantaneo, ma usa più RAM. Con 1 GB lascia `false`: Home Assistant viene caricato al primo tocco sulla scheda "Casa" e poi resta pronto.

Dopo aver modificato il file: `sudo systemctl restart termostato`.

**Due impostazioni da fare in Home Assistant**

1. **Permettere che la dashboard compaia dentro un'altra pagina.** Di norma Home Assistant lo impedisce con l'intestazione X-Frame-Options, e il riquadro resta vuoto o mostra un errore. Disattiva **"Send X-Frame-Options"** nelle impostazioni dell'integrazione **HTTP**. Se configuri la sezione `http:` in `configuration.yaml`, aggiungi lì `use_x_frame_options: false`. Poi riavvia Home Assistant.
2. **Accesso automatico dal display (consigliato).** Crea in Home Assistant un utente dedicato, per esempio "display", con permessi normali (non amministratore). Poi, in `configuration.yaml`:
   ```yaml
   homeassistant:
     auth_providers:
       - type: trusted_networks
         trusted_networks:
           - 192.168.1.50/32        # IP dell'Orange Pi
         trusted_users:
           192.168.1.50/32: ID_UTENTE_DISPLAY
         allow_bypass_login: true
       - type: homeassistant
   ```
   - Per trovare l'ID dell'utente apri `http://IP-HOMEASSISTANT:8123/config/users`, seleziona l'utente e copia l'ID. Serve l'ID, non il nome.
   - L'ordine conta: `trusted_networks` va prima di `homeassistant`.
   - Non togliere la riga `- type: homeassistant`, altrimenti gli altri accessi con password smettono di funzionare.
   - Dai all'Orange Pi un **IP fisso**: imposta una prenotazione DHCP sul router.

   Se non vuoi questa configurazione, puoi accedere una volta dal display toccando lo schermo. Lo script del display usa un profilo di Chromium permanente, quindi l'accesso resta salvato.

**Suggerimenti**

- Crea in Home Assistant una dashboard apposta per il display: poche schede grandi, tema scuro, pensata per 800×480. Mettine l'indirizzo in `url`.
- La dashboard di Home Assistant è la parte più pesante. Con 1 GB tienila semplice: schede di entità e pulsanti, niente telecamere, mappe, grafici storici lunghi o card personalizzate pesanti.
- Home Assistant deve girare su un'altra macchina (Raspberry, mini PC, NAS). Sullo stesso Orange Pi, insieme al display, sarebbe troppo pesante.

## 5c. Programma settimanale

Il termostato ha tre modalità, che si scelgono dal display:

- **Manuale**: tiene la temperatura impostata con + e −.
- **Programma**: segue le fasce orarie della scheda **Orari**.
- **Spento**: caldaia spenta, con l'antigelo a 5 °C.

**Impostare le fasce.** Nella scheda **Orari** scegli il giorno e tocca **+ Aggiungi fascia**. Per ogni fascia imposti con − e + l'ora di inizio (a passi di 15 minuti) e la temperatura; tenendo premuto il tasto il valore scorre. Con **✕** elimini una fascia. **Copia su lun–ven** e **Copia su tutti** ripetono le fasce del giorno scelto sugli altri giorni. Alla fine tocca **Salva**. Ogni fascia vale dalla sua ora fino alla successiva, anche oltre la mezzanotte. All'inizio non c'è nessuna fascia.

**Modifiche a mano.** In modalità Programma puoi comunque cambiare la temperatura con + e − o con Alexa: la modifica vale fino all'inizio della fascia successiva, poi il programma riprende. Sotto la temperatura il display mostra la fascia successiva ("Poi 21,0° alle 17:00") oppure "A mano fino a…".

**Ora e mancanza di corrente.** L'Orange Pi non ha un orologio a batteria e prende l'ora da internet. Finché l'ora non è sincronizzata, il programma resta in pausa e mantiene l'ultima temperatura ("Ora non sincronizzata · programma in pausa").

Il programma si salva insieme alla modalità in `/var/lib/termostato/state.json`.

Con Alexa: "Alexa, imposta Termostato in modalità automatica" attiva il Programma; "modalità riscaldamento" torna a Manuale.

## 6. Alexa con Sinric Pro

Sinric Pro fa da ponte tra Alexa e l'Orange Pi. Non serve aprire porte sul router e il piano gratuito comprende 3 dispositivi.

1. Registrati su **sinric.pro**.
2. **Devices → Add Device**. Come nome metti quello da usare con Alexa (per esempio *Termostato*), come tipo **Thermostat** e scegli la stanza. Salva e copia il **Device ID**.
3. **Credentials**: copia **App Key** e **App Secret**.
4. In `config.json`:
   ```json
   "sinric": {
     "enabled": true,
     "app_key": "…",
     "app_secret": "…",
     "device_id": "…",
     "temperature_interval_seconds": 120
   }
   ```
   Poi `sudo systemctl restart termostato`. In basso a destra sul display deve comparire **"Alexa: attivo"**.
5. Nell'app Alexa: **Altro → Skill e giochi → cerca "Sinric Pro" → Abilita → accedi con l'account Sinric → Scopri dispositivi**.

Comandi di esempio (il nome è quello dato al punto 2):

- "Alexa, imposta Termostato a 21 gradi". Se il termostato era spento, si riaccende
- "Alexa, spegni Termostato" / "Alexa, accendi Termostato"
- "Alexa, metti Termostato in modalità eco" (porta la temperatura a `eco_setpoint`, 17 °C)
- Puoi anche chiedere la temperatura del termostato o vederla nell'app Alexa: viene aggiornata ogni 2 minuti

Quello che cambi dal display viene inviato anche ad Alexa, così app e display restano allineati.

> Nota: il comando "alza/abbassa di un grado" dipende dal supporto della libreria Sinric Pro per Python, che non ho potuto verificare. "Imposta a X gradi" è il comando sicuro.

## 7. Impostazioni (`config.json`)

| Voce | Significato |
|---|---|
| `sensor.type` | `sht3x`, `sht4x` o `ds18b20` |
| `sensor.offset` | correzione della lettura, per esempio `-0.5` se il sensore segna mezzo grado in più |
| `relay.line` | linea GPIO del relè (71 = pin 22) |
| `relay.active_low` | `true` per i moduli relè che scattano con livello basso |
| `control.hysteresis` | 0,3 → accende a set − 0,3 °C, spegne a set + 0,3 °C |
| `control.min_on_seconds` / `min_off_seconds` | tempo minimo prima di cambiare stato (180 s) |
| `control.antifreeze` | temperatura minima garantita in modalità Spento (`null` per disattivare) |
| `display.standby_minutes` | minuti senza tocchi prima che lo schermo vada in standby (0 = mai) |
| `control.sensor_timeout_seconds` | dopo questo tempo senza letture valide la caldaia si spegne |

La modalità e la temperatura scelte vengono salvate in `/var/lib/termostato/state.json` e ripristinate al riavvio.

## 8. Provarlo sul PC senza hardware

```bash
python3 termostato.py --simulate
```

Poi apri `http://localhost:8080`. Una stanza simulata si scalda e si raffredda in base al relè virtuale.

## 9. Problemi comuni

| Sintomo | Cosa controllare |
|---|---|
| "Sensore: …" in rosso sul display | cablaggio SDA/SCL, `i2cdetect -y 2`, numero del bus in `config.json` |
| Il relè non scatta | VCC sul pin giusto per il modulo (17 se da 3 V, 4 se da 5 V)? Jumper su H? Prova `"active_low": true`. Controlla il log con `journalctl -u termostato` |
| "Alexa: non connesso" | connessione internet, chiavi in `config.json` (senza spazi), log del servizio |
| Scheda "Casa" vuota o con errore "rifiutato" | disattiva X-Frame-Options in Home Assistant (sezione 5b) e controlla che l'indirizzo si apra dal browser del PC |
| Home Assistant chiede sempre la password | configura `trusted_networks` con l'IP fisso dell'Orange Pi (sezione 5b) |
| Il display resta nero | Login automatico attivo? Prova la riga `extraargs`. Se usi Cog, prova Chromium (sezione 5) |
| Display lento o che si blocca | `free -h` per vedere la memoria; semplifica la dashboard di Home Assistant e lascia `"preload": false` |

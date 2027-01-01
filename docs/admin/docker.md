# confluxius mit Docker (NAS, Server, Proxmox)

Diese Anleitung ist für Sie, wenn confluxius auf einem NAS (etwa Synology oder QNAP), einem Linux-Server oder in einer VM als Docker-Container laufen soll. Das Image `ghcr.io/confluxius/core` gibt es für Rechner mit Intel/AMD (amd64) und für 64-Bit-ARM (arm64). Für einen Raspberry Pi 2 oder ein 32-Bit-System nehmen Sie die [Installation mit install.sh](installation.md).

## Das Wichtigste in Kürze

- Der Container läuft im **Netz des Rechners** (`network_mode: host`). Nur so empfängt er den SMA Energy Meter und findet Geräte im Heimnetz.
- Konfiguration, Daten und Sicherungen liegen in drei Ordnern auf dem Rechner. Ein neues Image lässt sie unverändert.
- Der Container startet kurz als root, übergibt diese drei Ordner an das Konto `confluxius` (UID 1000) und läuft dann ohne root-Rechte weiter.
- Beim ersten Start steht im Protokoll des Containers ein **Einmalcode**. Damit legen Sie im Browser den ersten Benutzer an.
- Aktualisiert wird, indem Sie das neue Image laden. Die Oberfläche zeigt an, wenn eines erschienen ist.

## Die Datei compose.yaml

```yaml
services:
  confluxius:
    image: ghcr.io/confluxius/core:latest
    container_name: confluxius
    restart: unless-stopped
    network_mode: host
    environment:
      TZ: Europe/Berlin
    volumes:
      - ./config:/config
      - ./data:/data
      - ./backups:/backups
    # USB-Adapter (RS485, Modbus RTU), nur wenn einer angeschlossen ist:
    # devices:
    #   - /dev/ttyUSB0:/dev/ttyUSB0
```

- **`restart: unless-stopped`** startet confluxius wieder, wenn Sie in der Oberfläche auf „Neu starten“ klicken, nach einer Wiederherstellung und nach einem Neustart des Rechners. Mit einer anderen Einstellung (`no`, `on-failure`) bleibt confluxius nach „Neu starten“ aus.
- **`network_mode: host`**: Die Oberfläche ist unter Port 8470 des Rechners erreichbar. Ist der Port belegt, stellen Sie in `config/confluxius.yaml` unter `web:` einen anderen `port` ein. Der Gesundheitscheck des Containers fragt allerdings immer Port 8470 ab und meldet den Container dann als „unhealthy“, obwohl confluxius läuft.
- **Ordner**: Die Pfade links vom Doppelpunkt sind die Ordner auf dem Rechner, relativ zum Ordner der `compose.yaml`. Legen Sie sie vor dem ersten Start an.
- **`TZ`** ist nur für die Uhrzeit im Protokoll des Containers. Die Zeitzone für Sonnenauf- und -untergang tragen Sie in der Oberfläche unter „Stammdaten“ ein.
- **USB-Adapter**: Tragen Sie jeden Adapter unter `devices:` ein. Der Container nimmt confluxius in die Gruppe des Geräts auf. Diese Gruppe muss das Gerät lesen und schreiben dürfen, sonst steht eine Warnung mit dem Namen des Geräts im Protokoll. Unter `/dev/serial/by-id/…` hat ein Adapter einen festen Namen, der sich auch nach einem Umstecken nicht ändert. Diesen Pfad können Sie links vom Doppelpunkt eintragen. Ein eingetragener Adapter muss stecken, sonst startet der Container nicht.
- **Ohne root-Start**: Wer den Container mit `user: "1234:1234"` startet, überspringt die Übergabe der Ordner. Die drei Ordner müssen dann diesem Benutzer gehören, und für USB-Adapter braucht er zusätzlich `group_add` mit der Gruppe des Geräts.

## Erster Start

1. Ordner anlegen, `compose.yaml` hineinlegen und starten: `docker compose up -d`.
2. Im Protokoll (`docker logs confluxius`) steht eine Zeile mit `one-time setup code` und dem Code, etwa `ABCD-EFGH-JKLM`. Derselbe Code steht in `data/setup-code.txt`.
3. Im Browser `https://<Adresse des Rechners>:8470/` öffnen. Der Browser warnt einmal vor dem Zertifikat: confluxius erzeugt es selbst, die Verbindung ist trotzdem verschlüsselt.
4. Den Einmalcode eingeben und den ersten Benutzer anlegen, oder eine Sicherung eines anderen Geräts wiederherstellen.

Bis der erste Benutzer angelegt ist, bedient confluxius im Netz nur diese Einrichtung, und nur mit dem Einmalcode. Die Startdatei `config/confluxius.yaml` schreibt der Container beim ersten Start selbst (mit `setup_from_network: true`). Eine vorhandene Datei ändert er nie.

## Synology (DSM 7.2)

Das braucht ein Synology-NAS mit dem Paket **Container Manager**, also die Plus-Modelle und andere mit Intel/AMD- oder 64-Bit-ARM-Prozessor. Sie brauchen weder SSH noch die Kommandozeile. Erprobt ist es auf einer DS218+ mit DSM 7.2.

1. **Ordner anlegen.** In der File Station im freigegebenen Ordner `docker` einen Ordner `confluxius` anlegen, darin die Ordner `config`, `data` und `backups`.
2. **Projekt anlegen.** Container Manager → „Projekt“ → „Erstellen“:
   - Projektname `confluxius`.
   - Pfad: der Ordner `docker/confluxius`.
   - Quelle: „docker-compose.yml erstellen“. Den Inhalt von [oben](#die-datei-composeyaml) unverändert einfügen.
   - Die Einstellungen für ein Webportal überspringen, dann „Fertig“.
3. **Einmalcode ablesen.** Container Manager → „Container“ → `confluxius` → „Protokoll“. Dort steht die Zeile mit `one-time setup code`.
4. **Einrichten.** Im Browser `https://<Adresse der Synology>:8470/` öffnen, die Zertifikatswarnung bestätigen, den Code eingeben und den ersten Benutzer anlegen.

Die Dateien in `config`, `data` und `backups` gehören danach dem Konto mit der UID 1000. Die File Station zeigt sie weiter an, bearbeiten Sie sie aber nicht von Hand, solange confluxius läuft.

**Firewall:** Ist die Firewall der Synology eingeschaltet, geben Sie dort den TCP-Port 8470 frei, für den SMA Energy Meter auch UDP-Port 9522.

**USB-Adapter an der Synology:**
- DSM bringt die Treiber für Adapter mit FTDI-Chip (`ftdi_sio`) und für CDC-ACM-Geräte mit, lädt sie aber nicht immer von selbst. An der DS218+ erschien ein Adapter mit FT232R nach dem Einstecken als `/dev/ttyUSB0`.
- Erscheint der Adapter nicht als `/dev/ttyUSB0`: Systemsteuerung → „Aufgabenplaner“ → „Erstellen“ → „Ausgelöste Aufgabe“ → „Benutzerdefiniertes Skript“. Benutzer `root`, Ereignis „Hochfahren“, Skript:

  ```
  modprobe usbserial
  modprobe ftdi_sio
  modprobe cdc-acm
  ```

- Adapter mit den Chips CH340/CH341, CP210x oder PL2303 unterstützt DSM 7 nicht von Haus aus. Nehmen Sie dort einen Adapter mit FTDI-Chip, oder besser einen Wandler von RS485 auf Ethernet (Modbus TCP), der ohne USB-Treiber auskommt.

## Aktualisieren

Ein neues Image ändert nur das Programm. Konfiguration, Daten und Sicherungen bleiben, wie sie sind.

- **Docker Compose:** im Ordner der `compose.yaml` `docker compose pull && docker compose up -d`.
- **Synology:** Container Manager → „Projekt“ → `confluxius` → „Aktion“ → „Erstellen“. Der Container Manager lädt dabei das neue Image und startet den Container damit neu.

Versionen dürfen Sie dabei überspringen; confluxius stellt die Datenbanken beim ersten Start selbst um. Anders als `install.sh` legt Docker vor dem Update **keine Sicherung** an: Laden Sie vorher auf der Seite „Sicherung“ eine herunter.

Ein älteres Image auf neue Daten zu setzen, geht nicht in jedem Fall: Hat eine neue Version die Datenbank umgestellt, startet eine ältere nicht mehr. Wollen Sie zurück, spielen Sie eine [Sicherung](sicherung.md) aus der Zeit vor dem Update ein.

## Meldungen im Protokoll

- **`database … created`:** Beim ersten Start legt confluxius seine Datenbanken an, jede meldet sich einmal. Nach einem Update kann stattdessen `database … updated from schema version …` erscheinen. Beides ist normal.
- **`time not synchronized after 300 s`:** Der Container übernimmt die Uhr des Rechners, auf dem er läuft. Nicht jedes System meldet dem Container, dass diese Uhr gestellt ist; an einer Synology kam die Meldung trotz eingetragenem Zeitserver. Stimmt die Uhrzeit des Rechners, können Sie die Meldung ignorieren. Bis sie erscheint, warten Zeitpläne mit fester Uhrzeit.

## Sicherung

Die tägliche Sicherung landet im Ordner `backups`. Liegt er auf derselben Platte wie `data`, weist die Seite „Sicherung“ darauf hin: Eine Sicherung auf demselben Gerät schützt nicht vor dessen Verlust. Laden Sie dann gelegentlich eine Datei herunter oder richten Sie die [Kopie per SFTP](sicherung.md#zusätzlich-auf-einen-anderen-server-kopieren-sftp) auf einen anderen Rechner ein. Die nötigen Programme bringt das Image mit.

Wiederherstellen geht wie überall auf der Seite „Sicherung“ oder bei der Ersteinrichtung. Danach startet der Container von selbst neu.

## Grenzen

- Kein Image für 32-Bit-ARM (Raspberry Pi 2, 32-Bit-Raspberry-Pi-OS): Dort gilt die [Installation mit install.sh](installation.md).
- [Akkus über Bluetooth](bluetooth.md) gehen im Container nicht: Dafür braucht confluxius den Bluetooth-Dienst des Rechners.
- Docker Desktop unter Windows oder macOS: Das Netz des Rechners und USB-Adapter stehen dem Container dort nur eingeschränkt zur Verfügung. Zum Ausprobieren reicht es, für den Dauerbetrieb nehmen Sie einen Linux-Rechner oder ein NAS.

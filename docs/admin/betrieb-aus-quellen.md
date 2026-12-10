# Betrieb aus den Quellen

Dieses Kapitel beschreibt, wie die Plattform aus den Quellen gestartet und betrieben wird, und dient danach als Nachschlagewerk für alle Einstellungen.

## Voraussetzungen

- Python 3.11 oder neuer
- Raspberry Pi 2: Raspberry Pi OS 32-Bit; Pakete kommen von piwheels
- Raspberry Pi 4: 64-Bit-System (geprüft mit Debian 13); Pakete kommen von PyPI
- Windows mit 32-Bit-Python: Für `cryptography` gibt es dort in den neuesten Fassungen kein fertiges Paket mehr; installieren Sie mit `pip install --only-binary=cryptography …`, dann nimmt pip die neueste Fassung, die eines hat (das fertige Windows-Archiv ist 64-Bit und nicht betroffen)
- Laufzeitabhängigkeiten: PyYAML, `packaging`, Starlette, uvicorn, h11 (HTTP-Client der Ressourcenart `http`) pyserial (diese reines Python), psutil (für die Systemwerte der Übersicht) und `cryptography` (für die verschlüsselte Sicherung); die beiden letzten sind kompilierte Erweiterungen, für die es auf Windows, Linux und beim Pi 2 über piwheels fertige Pakete gibt. `pip install` richtet alles ein. Starlette und uvicorn bringen ihrerseits `anyio`, `idna`, `typing_extensions` und `click` mit (unter Windows zusätzlich `colorama`), ebenfalls reines Python und in derselben Umgebung wie die Plugins

## Einrichten

Wer confluxius nur betreiben und nicht aus dem Quellcode bauen möchte, nimmt das fertige Archiv und folgt der [Installationsanleitung](installation.md). Die folgenden Schritte beschreiben die Installation aus dem Quellverzeichnis.

```
python3 -m venv /opt/confluxius/venv
/opt/confluxius/venv/bin/pip install --extra-index-url https://www.piwheels.org/simple /pfad/zum/quellverzeichnis
```

## Verzeichnisse

| Zweck | Linux als Dienst | Aus den Quellen (jedes System) |
| --- | --- | --- |
| Konfiguration | `/etc/confluxius` | `./config` |
| Daten | `/var/lib/confluxius` | `./data` |
| Sicherungen | `/var/backups/confluxius` | `./data-backups` |

Beide Orte lassen sich mit den Umgebungsvariablen `CONFLUXIUS_CONFIG_DIR` und `CONFLUXIUS_DATA_DIR` überschreiben.

**Was im Konfigurationsverzeichnis liegt:** `confluxius.yaml` (Ihre Einstellungen von Hand), `secrets.yaml` (Passwörter und Schlüssel) und `device-profiles/` (je Gerät die [Profildatei](geraet-einrichten.md#profil-eines-geräts-anpassen); die Plattform muss dort schreiben dürfen). In `confluxius.yaml` können auch die **Automationen** stehen, und zwar im Abschnitt `automations` (Aufbau und Beispiele: [Automationen](automationen.md)).

**Was im Datenverzeichnis liegt:** die Datenbanken der Plattform, darunter `confluxius.db` (Verlauf und Statistik), `config.db` (die **Konfigurationsversionen**) und `auth.db` (Benutzer). Alles, was Sie in der Weboberfläche anlegen oder ändern, also Geräte, Stammdaten und **Automationen**, landet nicht in `confluxius.yaml`, sondern als Konfigurationsversion in `config.db`. Die Plattform legt dafür zusätzlich Notfallkopien an.

**Wichtig für Automationen:** Eine Regel steht entweder in der Datei **oder** in `config.db`, nie in beiden. Steht der Abschnitt `automations` in `confluxius.yaml`, gehört er der Datei; die Oberfläche zeigt die Regeln dann nur an und ändert sie nicht. Die eingebaute Sicherung enthält beides, `config.db` und `confluxius.yaml`, dazu `secrets.yaml` (siehe „Sicherung und Wiederherstellung“).

## Konfiguration

Die Datei `confluxius.yaml` im Konfigurationsverzeichnis ist optional; ohne sie gelten die Vorgaben. Die Sprache gehört nicht hinein: Sie stellen Sie in der Oberfläche unter „Stammdaten“ ein (ohne Wahl gilt die Sprache des Geräts); ein Eintrag `language` wird ignoriert.

```yaml
logging:
  level: INFO           # DEBUG, INFO, WARNING, ERROR
  ring_buffer_size: 2000
lifecycle:
  stop_timeout_seconds: 20
watchdog:
  stall_seconds: 30
```

Zugangsdaten stehen nie in `confluxius.yaml`, sondern in `secrets.yaml` im selben Verzeichnis und werden mit `!secret name` eingebunden. Unter Linux beschränkt die Plattform die Rechte dieser Datei beim Start auf das Dienstkonto; unter Windows setzt die Plattform diese Rechte nicht, schützen Sie das Verzeichnis dort selbst.

Legt der Einrichtungsassistent ein Gerät mit Passwort an (zum Beispiel einen Shelly), schreibt er das Passwort als Zeile `<kennung>_password: "…"` in diese Datei und trägt in der Konfiguration nur den Verweis darauf ein; scheitert das Anlegen, entfernt er die Zeile wieder. Andere Zeilen und Kommentare der Datei bleiben unberührt.

Mit `--config /pfad/zu/confluxius.yaml` lässt sich eine andere Konfigurationsdatei wählen. Die Geheimnisdatei `secrets.yaml` wird immer neben dieser Datei gesucht, also im selben Verzeichnis.

Prüfen ohne Start:

```
confluxius --check-config
```

Eine Datei, die sich nicht lesen lässt (Verzeichnis statt Datei, fehlende Leserechte, keine UTF-8-Kodierung), wird wie jeder andere Konfigurationsfehler gemeldet; die Plattform startet dann im Diagnosemodus.

Jede Meldung nennt Datei, Zeile, Pfad der Einstellung und einen Korrekturhinweis. Der Rückgabewert ist 0 bei gültiger und 1 bei fehlerhafter Konfiguration.

## Starten und Stoppen

```
confluxius
```

Das Startskript `confluxius` entsteht bei der Installation im Verzeichnis `bin` der virtuellen Umgebung (unter Windows in `Scripts`); `python -m confluxius` bewirkt dasselbe.

Gestoppt wird mit Strg+C oder dem Signal SIGTERM. Die Plattform beendet laufende Aufgaben innerhalb von `stop_timeout_seconds`.

## Als systemd-Dienst

`packaging/systemd/confluxius.service` nach `/etc/systemd/system/` kopieren und das Dienstkonto anlegen:

```
sudo useradd --system --no-create-home confluxius
```

Für serielle Schnittstellen braucht das Konto die Gruppe `dialout`; die Unit setzt sie über `SupplementaryGroups`, es ist nichts weiter einzurichten.

Die Plattform schreibt in ihr Konfigurationsverzeichnis: je Gerät eine [Profildatei](geraet-einrichten.md#profil-eines-geräts-anpassen) unter `device-profiles/`, dazu Zugangsdaten, die Sie im Assistenten eingeben. systemd legt `/etc/confluxius` für `root` an; geben Sie es dem Dienstkonto:

```
sudo install -d -o confluxius -g confluxius -m 750 /etc/confluxius
```

Ohne Schreibrecht bleiben Geräte mit einem Geräteprofil stehen (`device_profile_unwritable`).

Die Datei `/etc/confluxius/secrets.yaml` muss dem Dienstkonto gehören und darf nur von ihm gelesen werden:

```
sudo chown confluxius:confluxius /etc/confluxius/secrets.yaml
sudo chmod 600 /etc/confluxius/secrets.yaml
```

Kann das Konto die Datei nicht lesen, startet die Plattform im Diagnosemodus. Den Ordner für die Sicherungen legt die Plattform als Dienst nicht selbst an:

```
sudo install -d -o confluxius -g confluxius -m 750 /var/backups/confluxius
```

Anschließend den Dienst aktivieren:

```
systemctl daemon-reload
systemctl enable --now confluxius
```

Der äußere systemd-Wächter ergänzt den inneren Wächter der Plattform; zwei Werte der Unit müssen zu `confluxius.yaml` passen:

- `WatchdogSec` muss größer sein als `watchdog.stall_seconds`.

Erkennt der innere Wächter eine Blockade, hält er sie zuerst in `watchdog.json` fest, schreibt dann die Meldung und die Aufrufstapel ins Log und beendet den Prozess mit dem Rückgabewert 70. Hängt dabei das Log selbst (etwa weil der Datenträger nicht antwortet), endet der Prozess spätestens 5 Sekunden nach dem Erkennen trotzdem; die Blockade ist dann schon gezählt.
- `TimeoutStopSec` muss größer sein als `lifecycle.stop_timeout_seconds` (Vorgabe 20 Sekunden; die Unit setzt 30), sonst beendet systemd die Plattform mitten im geordneten Stoppen.

## Diagnosemodus

Die Plattform startet im Diagnosemodus, wenn

- die Konfiguration fehlerhaft ist, oder
- die Ereignisschleife innerhalb von 15 Minuten dreimal blockiert hat.

Im Diagnosemodus laufen keine Plugins und keine Geräteabfragen. Die Status-API läuft auch im Diagnosemodus (siehe „Status-API“): `GET /api/v1/health` meldet dann `"status": "diagnose"` und listet unter `config_problems` die Fehler der Konfiguration. Die Ursache steht im Log. Nach Korrektur der Konfiguration genügt ein Neustart; nach Blockaden endet der Diagnosemodus von selbst, sobald die letzte Blockade älter als 15 Minuten ist und der Dienst neu gestartet wird.

## Status-API

Die Plattform stellt ihren Zustand über eine lesende HTTP-Schnittstelle bereit: Gesundheit, Geräte, Entitäten, Zustände, Plugins, Instanzen, Log und einen Ereignisstrom. Sie ist die Grundlage der Weboberfläche und dient auch der Diagnose. Ohne Benutzer ist die Schnittstelle rein lesend und nur auf dem eigenen Rechner erreichbar; mit Benutzern verlangt sie eine Anmeldung (Abschnitt „Anmeldung und Benutzer“). Die vollständige Beschreibung steht in `docs/api/status-api-v1.md`. Die Weboberfläche, die dieselbe Adresse nutzt, beschreibt `docs/admin/oberflaeche.md`; vor dem ersten Start aus den Quellen muss sie einmal gebaut werden (`npm --prefix ui ci && npm --prefix ui run build`), sonst zeigt `/` eine Hinweisseite.

### Abschnitt `web`

```yaml
web:
  enabled: true          # Vorgabe true
  host: 127.0.0.1        # Vorgabe 127.0.0.1
  port: 8470             # 1024 bis 65535
  max_streams: 4         # 1 bis 20
  allowed_hosts: []      # nur bei Netzbindung, siehe unten
  setup_from_network: false  # Ersteinrichtung aus dem Heimnetz, siehe „Netzbindung“
  tls: true              # HTTPS bei Netzbindung (false schaltet es ab)
  tls_cert: ""            # eigenes Zertifikat (Pfad), nur zusammen mit tls_key
  tls_key: ""
auth:
  session_hours: 12      # 1 bis 720
```

- `enabled` (Vorgabe `true`): Mit `false` startet die Plattform die Status-API nicht; dann lädt sie auch Starlette und uvicorn nicht.
- `host` (Vorgabe `127.0.0.1`): Adresse, auf der die API lauscht. Eine Loopback-Adresse (`127.0.0.1`, `::1`, `localhost`) gilt immer. Jede andere Adresse (auch `0.0.0.0` und `::`) heißt **Netzbindung** und wirkt nur, wenn mindestens ein Benutzer eingerichtet ist (siehe unten); sonst lauscht die API trotzdem nur auf `127.0.0.1` und das Log meldet `auth_required_for_network`.
- `allowed_hosts` (Vorgabe leer): Namen und Adressen, die bei Netzbindung im `Host`-Kopf stehen dürfen (ohne Port, Groß-/Kleinschreibung egal). Leer heißt: jeder Host-Kopf. Bei Loopback-Bindung gilt unverändert nur `localhost`/Loopback.
- `auth.session_hours` (Vorgabe 12, Bereich 1 bis 720): Lebensdauer eines Anmelde-Tokens.
- `port` (Vorgabe 8470, Bereich 1024 bis 65535).
- `max_streams` (Vorgabe 4, Bereich 1 bis 20): So viele Ereignisströme dürfen gleichzeitig offen sein, etwa so viele Browser-Tabs. Weitere Anfragen bekommen 503 `too_many_streams`.

### Anmeldung und Benutzer

**Ab Werk gibt es keinen Benutzer.** Dann lauscht die API nur auf dem eigenen Rechner, ist rein lesend und verlangt keine Anmeldung. Zusätzlich lehnt sie Anfragen ab, deren `Host`-Kopf nicht `localhost` oder eine Loopback-Adresse nennt (Schutz davor, dass eine fremde Webseite im Browser die lokale API liest).

**Ersteinrichtung.** Wer mit dem Linux-Archiv installiert, legt den ersten Benutzer schon bei der Abfrage von `install.sh` an (siehe [Installation](installation.md)); das Folgende gilt, solange es noch keinen gibt. Statt den ersten Benutzer anzulegen, kann man dabei auch eine Sicherung einspielen (siehe „Wiederherstellen“). Solange kein Benutzer existiert, legt jeder Start eine Datei `setup-code.txt` im Datenverzeichnis an (Rechte 600 unter Linux) mit einem Einmalcode wie `K7M2-PX9R-W4TD`; das Log nennt nur den Pfad. Damit richten Sie den ersten Benutzer ein, auf dem Rechner selbst:

```
curl -X POST http://127.0.0.1:8470/api/v1/auth/setup \
  -H "Content-Type: application/json" \
  -d '{"code": "K7M2-PX9R-W4TD", "name": "admin", "password": "mindestens zwölf Zeichen"}'
```

Der Aufruf geht nur von diesem Rechner und nicht über einen Proxy (Köpfe `X-Forwarded-For`, `Forwarded`, `X-Real-IP` werden abgelehnt, `setup_not_local`). Alternativ ohne HTTP, auch wenn die Plattform nicht läuft:

```
confluxius auth setup --name admin          # fragt das Passwort zweimal ab
confluxius auth setup --name admin --password-stdin   # liest es aus der Standardeingabe
confluxius auth reset                       # neuer Einmalcode, nur solange kein Benutzer existiert
```

`auth setup` fügt immer einen Operator hinzu, auch wenn schon Benutzer existieren (Zugriff auf das Datenverzeichnis ist dieselbe Berechtigung wie eine Änderung der Datei; so lässt sich ein verlorener Zugang ersetzen). Eine laufende Plattform übernimmt den neuen Benutzer erst beim nächsten Start.

**Sobald ein Benutzer existiert**, verlangt jeder Endpunkt außer `GET /api/v1/health` (nur Zustand und Anmeldeblock ohne Anmeldung) und `POST /api/v1/auth/login` ein Token: `Authorization: Bearer <token>`. Es gibt zwei Rollen: `viewer` (lesen) und `operator` (lesen, Benutzer und Token verwalten; auch Befehle absetzen). Ein Token holt man mit `POST /api/v1/auth/login` (Name und Passwort, gültig `auth.session_hours`); für Maschinen legt ein Operator mit `POST /api/v1/auth/tokens` Token ohne Ablauf an, die einzeln widerrufbar sind (`DELETE /api/v1/auth/tokens/{id}`). Das Token wird nur beim Anlegen angezeigt; gespeichert ist nur sein Hash. Eine Änderung von Rolle, Passwort oder Sperre eines Benutzers widerruft seine Token. In der Weboberfläche ändert jeder Benutzer sein Passwort selbst (`POST /api/v1/auth/password`, danach bleibt nur die benutzte Sitzung gültig), und Bediener verwalten dort Benutzer und Zugänge (siehe „Konto“ in `oberflaeche.md`). Der letzte aktive Operator kann nicht gelöscht, herabgestuft oder gesperrt werden. Benutzer und Token liegen in `auth.db` (in der Sicherung enthalten, Passwörter als scrypt-Ableitung, Token als SHA-256).

**Netzbindung.** Mit einem Benutzer darf `web.host` eine Adresse im Heimnetz sein (`192.168.1.20`) oder `0.0.0.0`/`::`. Das gilt nur für **vertrauenswürdige Heimnetze**: Es gibt keine Bremse gegen das Erraten von Passwörtern und keine Sperrzeiten. Wer den Port ins Internet legt, tut das auf eigene Gefahr und sorgt selbst für die Sicherheit; für den Zugriff von außen gehört ein VPN (etwa WireGuard) vor das Heimnetz, für ein Zertifikat einer öffentlichen Stelle ein Proxy (z. B. nginx) davor. Die Bindung wirkt ab dem nächsten Start; Log und `health.auth` nennen `network_binding`. Fehlt der Benutzer oder ist `auth.db` nicht lesbar, fällt die Bindung auf `127.0.0.1` zurück (`binding_fallback`), die Messung läuft weiter, außer die Ersteinrichtung aus dem Netz ist eingeschaltet (siehe unten).

**HTTPS.** Lauscht die Plattform im Netz, spricht sie HTTPS: Beim Start erzeugt confluxius ein selbstsigniertes Zertifikat für `localhost`, den Rechnernamen, seinen `.local`-Namen und die Adressen des Geräts (dazu die Namen aus `allowed_hosts`) und legt es mit dem Schlüssel unter `<Konfigurationsverzeichnis>/tls/` ab (`server.crt`, `server.key`; der Schlüssel ist nur für das Dienstkonto lesbar). Es bleibt, solange es alle Namen abdeckt und länger als 30 Tage gilt; ändert sich die Adresse des Geräts (DHCP), erzeugt confluxius ein neues, und der Browser warnt erneut. Eine feste Adresse vermeidet das. Der ganze Port spricht dann HTTPS, auch bei Aufrufen über `127.0.0.1` (zum Beispiel durch einen SSH-Tunnel). Der Browser warnt beim ersten Aufruf vor dem Zertifikat; `confluxius tls` zeigt Namen, Ablauf und den SHA-256-Fingerabdruck zum Vergleichen (er steht auch beim Start im Log, `tls_certificate`), und wer dem Zertifikat auf dem PC vertraut (die Datei `server.crt` in den Zertifikatsspeicher des Betriebssystems oder Browsers aufnehmen), sieht die Warnung nicht mehr. Zum Erneuern löschen Sie die beiden Dateien und starten neu.

- `tls_cert` und `tls_key` (Pfade, relativ zum Konfigurationsverzeichnis, nur zusammen) nennen ein eigenes Zertifikat samt Schlüssel; es hat Vorrang und wird nie überschrieben, und die Plattform spricht damit auch auf `127.0.0.1` HTTPS.
- `tls: false` schaltet HTTPS ab (für Betreiber, die einen Proxy davor haben). Zusammen mit `tls_cert` ist das ein Konfigurationsfehler.
- Lässt sich das Zertifikat nicht erzeugen oder laden (Datei fehlt, Schlüssel passt nicht, abgelaufen, Ordner nicht beschreibbar), lauscht die API nur auf `127.0.0.1` ohne TLS und meldet `tls_unavailable` im Log (`tls_fallback` in `health.auth`); sie lauscht dann nie unverschlüsselt im Netz.

**Ersteinrichtung aus dem Heimnetz.** Mit `web.setup_from_network: true` und einer Netzadresse als `web.host` lauscht die Plattform auch ohne Benutzer im Netz, bietet aber nur die Ersteinrichtung an: die Seite selbst, `GET /api/v1/ui/start`, das Anlegen des ersten Benutzers und die Wiederherstellung (`setup_only` für alles andere), und nur Anfragen von Adressen des Heimnetzes ohne Proxy-Köpfe (sonst `setup_not_local`); Anfragen von globalen IPv6-Adressen gelten nicht als Heimnetz. Den Einmalcode aus `setup-code.txt` verlangt sie wie immer. Mit dem ersten Benutzer endet das von selbst, die Anmeldung gilt dann für alles. Die Vorgabe ist `false`; wer es einschaltet, entscheidet für sein Netz selbst.

**Wenn `auth.db` nicht geöffnet werden kann** (beschädigt, Schema zu neu), bleibt die Datei liegen, die Plattform läuft weiter, die API ist offen und nur lokal erreichbar, Anmelde-Endpunkte antworten 503 `auth_unavailable`.

### Zugriff vom Arbeitsplatz

Ohne Netzbindung führt vom Arbeitsplatzrechner aus ein SSH-Tunnel zur Schnittstelle des Pi:

```
ssh -L 8470:127.0.0.1:8470 <pi>
```

Solange die Verbindung steht, ist die API auf dem Arbeitsplatzrechner unter `http://127.0.0.1:8470/` erreichbar; lauscht die Plattform im Netz, spricht der ganze Port HTTPS, dann gilt `https://127.0.0.1:8470/` (bei `curl` mit `-k`).

### Prüfen mit `curl`

Auf dem Pi oder im Tunnel:

```
curl http://127.0.0.1:8470/api/v1/health
curl http://127.0.0.1:8470/api/v1/integrations
curl "http://127.0.0.1:8470/api/v1/logs?level=WARNING&limit=50"
curl -N http://127.0.0.1:8470/api/v1/events
```

Die erste Antwort enthält `"status": "ok"` und `"mode": "normal"`. `"status": "degraded"` heißt: eine Gruppe oder eine Plugin-Instanz ist ausgefallen; `integrations` und das Log nennen die Ursache. Mit Strg+C beendet man `curl -N`.

### Belegter Port

Ist der Port belegt (zum Beispiel weil eine zweite Instanz oder ein anderes Programm ihn nutzt) oder die Adresse nicht bindbar, scheitert nur die Gruppe `web`. Die Plattform läuft weiter, Plugins und Speicherung sind nicht betroffen. Im Log steht:

```
web server cannot listen on 127.0.0.1:8470
```

Abhilfe: das andere Programm beenden oder `web.port` ändern und die Plattform neu starten. Die Gruppe wird nicht von selbst neu gestartet.

### Diagnosemodus

Die Status-API läuft in beiden Betriebsarten, denn sie dient gerade bei Fehlern der Diagnose. Ist die Konfiguration ungültig, gelten für den Abschnitt `web` die Vorgaben (`127.0.0.1:8470`, 4 Ströme, auch wenn die Datei etwas anderes sagt). Unter `config_problems` in `GET /api/v1/health` stehen dann Datei, Zeile und Pfad jedes Fehlers. Gestoppt wird die Schnittstelle zuerst, damit offene Ströme das Stoppen der Plattform nicht aufhalten.

## Wächter

Ein eigener Thread überwacht die Ereignisschleife. Reagiert sie länger als `stall_seconds` nicht, schreibt die Plattform die Aufrufstapel aller Threads ins Log und beendet sich mit dem Rückgabewert 70. Der Dienstmanager startet sie neu.

## Logs

Logs sind englisch und in UTC. Unter systemd stehen sie im Journal:

```
journalctl -u confluxius
```

## Datenbank

Die Plattform speichert Registry, zuletzt bekannte Zustände und die Rohhistorie in einer SQLite-Datenbank. Sie heißt `confluxius.db` und liegt im Datenverzeichnis. Zu ihr gehören die WAL-Dateien `confluxius.db-wal` und `confluxius.db-shm`; alle drei Dateien bilden zusammen den Datenbestand. Die Datenbank läuft im Modus WAL mit `synchronous=NORMAL`: Bei Stromausfall gehen höchstens die letzten Transaktionen verloren, die Datei bleibt konsistent.

### Sicherung

Von Hand kopieren Sie die Dateien nur bei gestoppter Plattform, und dann alle drei (`confluxius.db`, `confluxius.db-wal`, `confluxius.db-shm`); eine solche Kopie im laufenden Betrieb kann inkonsistent sein. Im laufenden Betrieb sichert die eingebaute Sicherung (siehe „Sicherung und Wiederherstellung“).

### Prüfung beim Start und beschädigte Datei

Beim Start führt die Plattform `PRAGMA quick_check` aus. Besteht die Datei die Prüfung nicht, wird sie samt `-wal`- und `-shm`-Datei nach `confluxius.db.damaged-<Zeit>` verschoben, zum Beispiel `confluxius.db.damaged-20261116T120000Z` (UTC). Die Plattform löscht sie nie, die alte Datei bleibt zur Untersuchung erhalten. Die Plattform startet mit einer leeren Datenbank und schreibt einen Fehler ins Log. Registry und letzte Zustände sind dann verloren, die Historie beginnt leer.

Eine gesperrte oder nicht lesbare Datei (zum Beispiel wegen fehlender Rechte) gilt nicht als beschädigt und wird nicht verschoben. Die Plattform startet dann im Diagnosemodus; die Ursache steht im Log.

### Zu neues Schema

Hat eine neuere Version der Plattform die Datenbank angelegt oder erweitert und wird danach versehentlich eine ältere Version gestartet, erkennt die ältere Version das Schema als zu neu. Sie startet im Diagnosemodus und lässt die Datei unverändert. Abhilfe: die neuere Version wieder installieren.

Bei Konfigurationsfehlern (Diagnosemodus) wird die Datenbank gar nicht erst geöffnet.

### Letzte Zustände

Beim Start stellt die Plattform die zuletzt gespeicherten Zustände wieder her. Sie sind als veraltet („restored“) gekennzeichnet, bis ein neuer Wert eintrifft. Gespeichert wird beim Stoppen und alle `storage.state_save_minutes` Minuten.

### Einstellungen

```yaml
state:
  stale_factor: 3           # 1.5 bis 100
  source_hold_seconds: 60   # 0 bis 3600
storage:
  state_save_minutes: 15    # 1 bis 1440
```

- `state.stale_factor` (Vorgabe 3): Ein gültiger Wert gilt als veraltet, wenn er länger als `stale_factor` mal das Abfrageintervall (Vorgabe: das Dreifache) nicht erneuert wurde. Das gilt nur für Entitäten mit bekanntem Abfrageintervall.
- `state.source_hold_seconds` (Vorgabe 60): Ein Wechsel zurück zu einer besser eingestuften Quelle erfolgt erst, nachdem sie so viele Sekunden lang gültig war. Die Haltezeit gilt auch, wenn sich die Registry ändert (zum Beispiel durch ein neu angemeldetes Gerät), und der Rückwechsel geschieht nach ihrem Ablauf auch ohne neuen Messwert: Die Plattform prüft die Quellenwahl alle 5 Sekunden neu. Bekommt die aktive Quelle eine andere Rolle, gibt sie ihre bisherige sofort frei; für die alte Rolle wird dann die beste gültige übrige Quelle gewählt.
- `storage.state_save_minutes` (Vorgabe 15): Abstand der regelmäßigen Sicherung der letzten Zustände in Minuten.

## Historie (Rohwerte)

Die Plattform schreibt Zustandsänderungen in eine Rohhistorie in `confluxius.db` (Tabellen `history_entities` und `raw_history`). Die Rohwerte dienen dem Nachvollziehen der letzten Tage und dem Diagramm der Oberfläche; Stunden-, Tages- und Monatswerte (Statistik) und die Bilanz beschreiben die folgenden Abschnitte. Abgerufen wird der Verlauf einer Entität über die Status-API (`GET /api/v1/history/{entity_id}`).

### Einstellungen

```yaml
storage:
  history:
    enabled: true            # false: keine Historie
    bundle_seconds: 30       # 1 bis 600
    raw_days: 7              # Aufbewahrung der Rohwerte in Tagen
    max_database_mb: 2048    # 0: keine Größengrenze
    cleanup_time: "03:30"    # Ortszeit, siehe location.timezone
    rules:
      - match:
          measurement_classes: [power]
          entities: ["sensor.sgi_*"]
        strategy: on_change
        threshold: 5
        support_minutes: 30
        keep_days: 30
      - match:
          integrations: [shelly1]
        strategy: interval
        min_interval_seconds: 60
```

- `bundle_seconds` (Vorgabe 30): Die Werte werden im Speicher gesammelt und in diesem Abstand in **einer** Transaktion geschrieben. Das schont die SD-Karte. Bei Stromausfall gehen höchstens die Werte dieses Abstands verloren; beim sauberen Beenden wird der Rest noch geschrieben.
- `raw_days` (Vorgabe 7): Rohwerte werden nach so vielen Tagen gelöscht. Eine Regel mit `keep_days` ändert das je Entität.
- `max_database_mb` (Vorgabe 2048): Überschreitet die belegte Größe der Datenbank (ohne freie Seiten) die Grenze, entfernt die Bereinigung die ältesten Rohwerte, bis 90 % der Grenze erreicht sind, und schreibt eine Warnung ins Log. Die Rohwerte der letzten 24 Stunden löscht sie dafür nie: Ist die Grenze kleiner als der Rest der Datenbank (Registry, Statistik, Zustände) plus ein Tag Rohwerte, bleibt dieser Tag stehen, das Log meldet „size limit … too small“ und `health.history.size_limit_unreachable` zählt mit. Die Datei selbst schrumpft dabei nicht; freie Seiten werden wiederverwendet.
- `cleanup_time` (Vorgabe `03:30`, zweistellig `HH:MM`; Anführungszeichen sind nicht nötig, Uhrzeiten bleiben in der ganzen Konfiguration Text): Zeitpunkt der täglichen Bereinigung in der Zeitzone aus `location.timezone`, ohne Zeitzone in UTC. Zusätzlich läuft eine Bereinigung zwei Minuten nach jedem Start. Sie arbeitet in Portionen von höchstens 5000 Zeilen mit kurzen Pausen, damit andere Schreibvorgänge nicht warten.
- `rules`: Liste in Reihenfolge, die **erste** Regel, die zur Entität passt, gilt. `match` wählt wie `include` des MQTT-Exports nach `integrations`, `devices` (`<integration>/<gerät>`) und `entities` (Muster mit `*` und `?`) und zusätzlich nach `measurement_classes`; eine leere Auswahl passt auf alles, mehrere Listen gelten als „oder“, `measurement_classes` zusätzlich als „und“. Eine Regel ohne `strategy` ändert nur die Aufbewahrung. `threshold` wirkt nur bei `on_change`; steht es bei einer anderen oder ohne Strategie, warnt das Log beim Start.

### Speicherstrategien

| `strategy` | Verhalten |
| --- | --- |
| `every` | jeder Wert |
| `on_change` | nur bei Änderung um mindestens `threshold` (Vorgabe 0: jede Änderung; Wahrheits- und Textwerte: jede Änderung); zusätzlich ein Stützwert nach `support_minutes` (Vorgabe 60) ohne Änderung, damit Diagramme und die Ausfallerkennung funktionieren |
| `interval` | höchstens alle `min_interval_seconds` (Vorgabe 10) |
| `never` | nicht speichern |

Ohne passende Regel gilt: Entitäten einer Messklasse mit Zählerverhalten (Energie und „other“) werden bei Änderung gespeichert (Schwelle 0, Stützwert 60 Minuten), alle anderen (auch der Leistungsfaktor) höchstens alle 10 Sekunden. Ein Qualitätswechsel (zum Beispiel `valid` nach `stale` oder `unavailable`) wird bei `on_change` und `interval` immer gespeichert, damit Lücken im Verlauf sichtbar sind. Er trägt den Zeitpunkt, zu dem die Plattform ihn bemerkt (nicht den der letzten Messung), und überschreibt so nie den letzten gültigen Wert; `unavailable` wird ohne Wert gespeichert. Ein Wert mit Qualität `implausible` kommt aus einer frischen Messung und behält deren Zeit, solange sie nach der letzten Zeile liegt. Zustände, die beim Start aus der Datenbank wiederhergestellt werden („restored“), werden nicht erneut geschrieben; bestätigt sie bis zum Ablauf der Karenzzeit kein Gerät, wird ihr Wechsel nach `unavailable` als Lücke gespeichert.

### Überschlagsrechnung

Eine Zeile braucht rund 24 bis 30 Byte (gemessen: 23,6 Byte bei 5 Millionen Zeilen). 50 Entitäten im 10-Sekunden-Takt ergeben rund 158 Millionen Zeilen im Jahr, bei 7 Tagen Aufbewahrung aber höchstens etwa 3 Millionen Zeilen (rund 70 bis 90 MB). Im Feldlauf mit 67 Entitäten kamen etwa 6700 Zeilen je Stunde zusammen, weil die Zähler nur bei Änderung gespeichert werden. Wer Rohwerte länger behalten will, wählt gröbere Strategien in `rules` statt nur ein größeres `raw_days`.

Zum Vergleich: 50 Entitäten im 10-Minuten-Takt ergeben rund 2,6 Millionen Rohwerte im Jahr. Die Statistik (Abschnitt „Statistik (Stunden)“) braucht dagegen eine Zeile je Entität und Stunde, für 50 Entitäten also 438 000 Zeilen im Jahr, unabhängig vom Abfragetakt. Deshalb bleiben Rohwerte kurz und die Statistik dauerhaft.

### Welche Stufe?

`GET /api/v1/history/{entity_id}` wählt die Stufe selbst (Vorgabe `resolution=auto`): Zeiträume bis 48 Stunden innerhalb der Rohfrist kommen aus den Rohwerten, längere aus der Statistik, und zwar in der feinsten Stufe (Stunde, Tag, Monat, Jahr), die höchstens `max_points` Punkte ergibt. Die Antwort nennt die Stufe in `level`. Zähler zeigen in der Statistik den Zuwachs je Periode statt des Zählerstands; das ist die Energie je Stunde, Tag oder Monat. Schalter, Texte und Sensoren ohne Einheit (etwa ein Statuscode) kommen immer aus den Rohwerten, also höchstens bis zur Rohfrist zurück. Die genauen Regeln stehen in der Status-API.

### Senden aus der Historie

Exportziele, deren Plugin aus der Historie sendet (Manifestfeld `reads_history`; beigelegt ist `influxdb_export`, siehe „Export nach InfluxDB“), führen keine eigene Warteschlange. Sie lesen die Rohhistorie und merken sich, bis wohin die Gegenseite bestätigt hat. Was gespeichert wird und wie lange, bestimmen damit weiter `rules` und die Aufbewahrungsfrist.

- **Laufende Nummer.** Jede neue Zeile bekommt eine fortlaufende Nummer. Der Stand eines Ziels ist eine solche Nummer und hängt deshalb nicht an der Uhr. Keine Zeile ersetzt mehr eine andere: Ist die Millisekunde eines Werts schon belegt, bekommt er die nächste freie.
- **Platzbedarf.** Auf dem PC gemessen braucht eine nummerierte Zeile rund 24 Byte mehr; die Rohhistorie wächst dadurch auf fast das Doppelte (rund 1,1 Millionen Zeilen: 53,8 statt 27,6 MB). Die Überschlagsrechnung oben stammt aus der Zeit davor.
- **Umstellung.** Beim ersten Start mit dieser Version wird die Datenbank erweitert (Schema 5). Vorhandene Zeilen bleiben ohne Nummer und werden nie gesendet.
- **Rückweg nur mit Sicherung.** Eine ältere Version erkennt das Schema als zu neu und startet im Diagnosemodus (siehe „Zu neues Schema“). Wer zurück will, braucht eine vorher angelegte Sicherung der Datenbank.
- **Ein neues Ziel** sendet nur, was ab seinem Anlegen gespeichert wird. Dasselbe gilt für einen Wert, der abgewählt oder abgeschaltet war und wieder hinausgehen darf: Nichts Älteres wird nachgeschickt.
- **Stand behalten oder neu beginnen.** Der Stand hängt an Kennung und Plugin des Ziels. Er bleibt beim Ändern und Abschalten und wenn das Plugin vorübergehend fehlt; die Auswahl des Eintrags gilt auch dann, ein währenddessen abgewählter Wert bekommt später nichts aus dieser Zeit. Er wird gelöscht, wenn das Ziel in der Oberfläche entfernt wird oder wenn es bei einem Start in der Konfiguration fehlt, ein anderes Plugin bekommen hat oder sein Plugin nicht mehr aus der Historie sendet. Stammt die Konfiguration aus einer Sicherung oder ist sie verloren, wird nichts gelöscht. Wer ein Ziel aus der YAML-Datei neu beginnen lassen will, startet einmal ohne seinen Eintrag oder gibt ihm eine neue Kennung; wortgleich wieder eingetragen, ohne Start dazwischen, macht es am alten Stand weiter. Hat ein Ziel keinen Stand, steht beim Start eine Warnung mit seiner Kennung im Log.
- **Lücken.** Löscht die Bereinigung Zeilen, die ein Ziel noch nicht bestätigt hat, wird das beim Ziel vermerkt. Es heißt „möglicherweise fehlt etwas“.
- Ohne Historie (`enabled: false`, Diagnosemodus) gibt es nichts zu senden.

### Verhalten bei Störungen

- Ist die Datenbank beschädigt, startet die Plattform mit leerer Historie (siehe „Prüfung beim Start“). Die Historie ist dann verloren; legen Sie deshalb regelmäßig eine Sicherung an (siehe „Sicherung und Wiederherstellung“).
- Im Diagnosemodus und mit `enabled: false` gibt es keine Historie; die Abfrage antwortet mit 503 `history_unavailable`.
- Läuft die Warteschlange zwischen Zustandsverwaltung und Schreiber über (sehr viele Änderungen auf einmal), werden die ältesten Werte verworfen und gezählt (`health.history.dropped`).

### Export nach InfluxDB

Das eingebaute Plugin `influxdb_export` schreibt die Historie fortlaufend in eine InfluxDB 1 oder 2. Nach einem Ausfall oder Neustart liefert es nach, was in der Rohhistorie noch vorhanden ist (siehe „Senden aus der Historie“). Die Historie muss eingeschaltet sein, und es geht nur hinaus, was `rules` speichert. **Geprüft sind InfluxDB OSS 1.8 und 2.7;** InfluxDB Cloud und InfluxDB 3 sind ungeprüft. Datenbank bzw. Bucket, Benutzer und Token legen Sie in der InfluxDB selbst an; confluxius legt nichts an. Das Ziel legen Sie in der Oberfläche an oder trägst es in der YAML-Datei ein.

**In der Oberfläche** („Exporte“, neues Ziel, „InfluxDB-Export“):

1. **Server.** Name des Ziels, Adresse und Port (Vorgabe 8086), Version der InfluxDB, dazu bei Version 1 Datenbank und, wenn die InfluxDB eine Anmeldung verlangt, Benutzer und Passwort, bei Version 2 Organisation, Bucket und Token. Eine abweichende Aufbewahrungsregel (nur Version 1) steht unter „Erweitert“. Möglich ist hier nur **HTTP im Heimnetz**: `localhost` und Adressen außerhalb werden nicht angenommen (läuft die InfluxDB auf demselben Rechner, nehmen Sie dessen Adresse im Heimnetz). HTTPS und Server außerhalb gehen über die YAML-Datei.
2. **Verbindung testen.** confluxius schickt eine **leere** Schreibanfrage; gespeichert wird dabei nichts. Geprüft wird, ob der Server antwortet, ob er die Anmeldung annimmt und ob er das Ziel kennt. Ob jeder spätere Wert angenommen wird (etwa Typkonflikt oder zu alt für die Aufbewahrung), zeigt sich erst beim Senden. Ist der Server nur gerade aus, lässt sich das Ziel „trotzdem“ anlegen; bei Angaben, die nicht zusammenpassen, nicht.
3. **Was senden.** Wie beim MQTT-Export. Gesendet wird nur, was die Historie speichert. Vor dem Speichern dieser Auswahl geht nichts hinaus.

Die **Seite des Ziels** zeigt den Zustand mit Hinweis zur Abhilfe, die letzte erfolgreiche Übertragung, wie alt der Rückstand ist (abgewählte und ausgeschaltete Werte zählen dabei nicht mit), eine Lücke, die nicht nachgeliefert werden konnte, ausgewählte Werte, die die Historie nie speichert, und die Zähler seit dem letzten Start. Die Liste „Exporte“ zeigt den Zustand in Kurzform.

**Passwort oder Token ändern** geht nach dem Anlegen nur in der Datei `secrets.yaml` (der Eintrag trägt die Kennung des Ziels im Namen), mit anschließendem Neustart. Adresse, Datenbank, Organisation und Bucket lassen sich in der Oberfläche nicht ändern. **Entfernen** vergisst den Übertragungsstand: Ein später neu angelegtes Ziel beginnt von dem Zeitpunkt an, an dem seine Auswahl gespeichert wird.

In der YAML-Datei sieht ein Ziel so aus. InfluxDB 1:

```yaml
# confluxius.yaml
resources:
  - {id: influx, kind: http, adapter: http, host: 192.168.1.20, port: 8086}
integrations:
  - id: influxdb
    plugin: influxdb_export
    connection: {resource: influx, address: haus}
    settings:
      version: 1
      database: confluxius
      username: confluxius          # weglassen, wenn die InfluxDB keine Anmeldung verlangt
      password: !secret influx_password
      # retention_policy: langzeit  # leer: die Standardregel der Datenbank
# secrets.yaml
#   influx_password: "…"
```

InfluxDB 2:

```yaml
# confluxius.yaml
resources:
  - {id: influx2, kind: http, adapter: http, host: 192.168.1.21, port: 8086}
integrations:
  - id: influxdb2
    plugin: influxdb_export
    connection: {resource: influx2, address: haus}
    settings:
      version: 2
      org: zuhause
      bucket: confluxius
      token: !secret influx_token   # mit dem Recht, in diesen Bucket zu schreiben
# secrets.yaml
#   influx_token: "…"
```

- **Verbindung.** `address` ist ein frei gewählter Name. `localhost` ist als `host` in der YAML-Datei erlaubt. HTTPS wird an der Ressource eingeschaltet (`tls`, siehe „HTTP-Ressourcen“). Benutzer, Passwort und Token gehören **in die Einstellungen des Ziels**: Hat die Ressource ein `username`, sendet das Ziel nichts und meldet `resource_credentials`.
- **Zwei Ziele am selben Server** teilen sich die Ressource und brauchen verschiedene `address`. Empfohlen ist `connections: 2` an der Ressource, sonst wartet ein Ziel auf das langsamere andere. Jedes Ziel hat seinen eigenen Stand. Mit `include` und `exclude` (wie beim MQTT-Export) oder `export_selection` wählen Sie, was ein Ziel bekommt.
- **Datenform.** Je Wert eine Zeile, Zeit in Millisekunden: `power,entity=sensor.wr_dach_power,unit=W value=1234.5 1795780800000`. Der Messname ist die Messgrößenklasse (ohne: `other`), die Tags sind `entity` und `unit` (ohne Einheit kein `unit`). Zahlen stehen im Gleitkommafeld `value`, Schalter in `state`, Texte in `text`. Texte gehen unverändert hinaus, auch mit Zeilenumbrüchen (geprüft mit 1.8 und 2.7; die CSV-Ausgabe einer Flux-Abfrage in 2.7 zeigt `\n` als `\r\n` und lässt ein einzelnes `\r` weg, gespeichert ist der Text unverändert). Geschrieben werden nur gültige Werte. Dieselbe Zeile zweimal gesendet ergibt in der InfluxDB einen Punkt.
- **Tempo.** Höchstens 1000 Zeilen und rund 1 MB je Anfrage; beim Nachliefern etwa 1000 Zeilen je Sekunde. Auf eine Antwort wartet confluxius mindestens 15 s (`connection.response_timeout_seconds` am Ziel ändert das).
- **Bei Störungen** wartet das Ziel und wiederholt (5 s, wachsend bis 300 s; nach einer abgelehnten Anmeldung alle 300 s). Der Stand bleibt stehen, nichts geht dadurch verloren, solange die Zeilen noch in der Historie sind. Jede Antwort, die confluxius nicht sicher zuordnen kann, zählt so. Nach drei Zeitüberschreitungen steht im Log „a device on … is offline“; gesperrt wird dabei nichts.

**Zustand** des Ziels und seine Ursache. Läuft alles (`ok`), zeigt die Oberfläche „verbunden“ wie beim MQTT-Export. Das gibt den letzten Versuch wieder und ist keine laufende Prüfung: Gibt es nichts zu senden, fällt ein Ausfall erst beim nächsten Wert auf.

| Zustand | Bedeutung |
|---|---|
| `starting` | noch nichts gesendet |
| `ok` | die letzte Anfrage mit Werten wurde angenommen |
| `unreachable` | nicht erreichbar oder eine unbekannte Antwort; es wird wiederholt |
| `login_refused` | Anmeldung oder Schreibrecht abgelehnt (401, 403) |
| `unknown_target` | Datenbank, Bucket, Organisation oder Aufbewahrungsregel unbekannt |
| `too_large` | schon eine einzelne Zeile ist dem Server zu groß |
| `rejected` | der Server hat zuletzt Werte abgelehnt (etwa Typkonflikt oder älter als die Aufbewahrung) |
| `all_refused` | 100 Zeilen nacheinander abgelehnt, keine angenommen: Das Ziel hält an und versucht es alle 300 s |
| `history_off` | die Historie ist ausgeschaltet |
| `resource_credentials` | die Ressource hat ein eigenes `username` |

**Zähler:** `sent` (angenommene Werte), `refused` (abgelehnt), `send_errors` (fehlgeschlagene Versuche). Sie beginnen nach jedem Neustart bei null. **„Abgelehnt“** heißt: Dieser Wert wird nicht noch einmal gesendet. Dazu zählen Werte, die der Server verweigert hat, Werte, die sich nicht unverändert senden lassen (Zeilenumbruch in Einheit oder Messklasse; Einheit oder Messklasse mit `\` am Ende; keine endliche Zahl; Text über 65 536 Byte), unlesbare Zeilen der Historie und Zeilen, deren Gerät sich nicht angemeldet hat (siehe Plugin-Handbuch). Antworttexte des Servers stehen nie im Log.

**Grenzen:**

- Um eine abgelehnte Zeile zu finden, liest das Ziel immer kleinere Pakete. Eine solche Zeile kostet rund 10 bis 30 Anfragen, und je Sekunde geht höchstens etwa eine durch. Bei sehr vielen davon holt der Export nicht mehr auf.
- „Älter als die Aufbewahrung“ glaubt confluxius nur, wenn der Server höchstens so viele Zeilen verwirft, wie im Paket nach der eigenen Uhr älter als eine Stunde sind; sonst wartet das Ziel. **Geht die Uhr der InfluxDB um mehr als die Aufbewahrungszeit vor** (oder ist die Aufbewahrung versehentlich zu kurz), können deshalb Zeilen, die älter als eine Stunde sind, übersprungen werden; sie zählen als abgelehnt (Zustand `rejected`).
- Lässt sich etwas zum Übertragungsstand nicht speichern (Fehler der Datenbank, etwa auf der Speicherkarte; im Log „database write failed“), versucht confluxius es höchstens einmal je Minute erneut. Bis das klappt, gilt: Ein wieder gewählter Wert **bleibt ausgelassen**, und ein neues oder neu gebundenes Ziel **sendet nichts**. Was in dieser Zeit aufgezeichnet wird, wird **nicht nachgeliefert**; die Zielseite zeigt dafür weder Rückstand noch Lücke. Ein abgewählter Wert bleibt sofort draußen. Klappt das Speichern der Abwahl aber bis zu einem Neustart nicht, und ist der Wert danach wieder erlaubt, können noch unbestätigte Werte aus der Abwahlzeit doch hinausgehen.
- Die 100er-Bremse zählt je Lauf neu; nach jedem Neustart können wieder bis zu 100 Zeilen als abgelehnt durchgehen.

## Statistik (Stunden)

Aus dem Strom der Zustände bildet die Plattform eine **Stundenstatistik** (Tabelle `statistics` in `confluxius.db`). Sie bleibt dauerhaft, anders als die Rohwerte, und ist die Grundlage der Bilanz. Tag, Monat und Jahr entstehen beim Abruf aus den Stunden (`GET /api/v1/statistics/{entity_id}`, siehe Status-API).

### Einstellungen

```yaml
storage:
  statistics:
    enabled: true        # false: keine Statistik
    flush_seconds: 300   # 10 bis 3600
```

`flush_seconds` (Vorgabe 300): Die Summen werden im Speicher geführt und in diesem Abstand als Teilzeilen geschrieben; beim sauberen Beenden wird der Rest noch geschrieben. Bei Stromausfall oder Absturz gehen höchstens die Werte dieses Abstands verloren. Die Teilzeilen einer Stunde werden in der Datenbank zusammengeführt, ein Neustart mitten in der Stunde zählt nichts doppelt.

### Was gezählt wird

- Die Statistik rechnet **zeitgewichtet aus dem Zustandsstrom**, nicht aus den Rohwerten: Ein Wert gilt vom Eintreffen bis zum nächsten Ereignis. Die Speicherstrategie der Rohhistorie verfälscht sie deshalb nicht.
- Nur gültige Zahlen zählen. Ist ein Wert `stale`, `unavailable` oder `implausible`, bringt er keine „gültigen Sekunden“; `valid_seconds` zeigt je Stunde, wie viele Sekunden tatsächlich belegt sind (Grundlage für „unvollständig“ in der Bilanz). Wahrheitswerte und Texte werden übergangen.
- Die gültige Zeit wird auf Millisekunden genau geführt und erst bei der Ausgabe auf Sekunden gerundet; eine lückenlose Stunde zeigt 3600. Springt die Systemuhr gegen die monotone Uhr (Zeitabgleich nach einem Start ohne Echtzeituhr, wie beim Pi), zählt die Zeit bis zum Sprung nach der monotonen Uhr und die Zeit dazwischen gar nicht.
- **Momentanwerte:** Mittel (gewichtet nach gültigen Sekunden), Minimum, Maximum.
- **Leistungen** (Messklasse `power`): zusätzlich `energy_positive` und `energy_negative`, die Energie je Richtung in Einheit mal Stunde (W → Wh). So gehen Bezug und Einspeisung nicht im Saldo des Stundenmittels unter, wenn die Leistung in der Stunde das Vorzeichen wechselt.
- **Zähler** (`total_increasing`, `total_resetting`): `increase`, der Zuwachs in der Stunde, in der der neue Wert eintrifft (keine Interpolation, es werden keine Werte erfunden). Ist der neue Wert kleiner als der letzte (Rücksetzung, zum Beispiel um Mitternacht, oder ein getauschtes Gerät), zählt der neue Wert selbst als Zuwachs. Der zuletzt gezählte Stand jedes Zählers wird in derselben Transaktion wie die Zeilen gespeichert (Tabelle `statistics_counters`); nach einem Start, auch nach einem Absturz oder Stromausfall, zählt der erste Wert gegen ihn. Gibt es keinen gespeicherten Stand, ist der erste Wert nur die Grundlage (der beim Start wiederhergestellte Zustand zählt nicht: er kann aus einer Zeit stammen, als die Entität noch kein Zähler war). Ein Zuwachs über eine Ausfallzeit landet deshalb in der Stunde des ersten neuen Werts; Tages- und Monatssummen stimmen. Negative Zählerwerte (ein durchgereichter Lesefehler) werden ignoriert und gezählt.

### Stundenraster und Ortszeit

Die Stunden liegen auf **UTC-Stunden**. Jede Zeile speichert den Versatz der Ortszeit (`location.timezone`, ohne Zeitzone UTC) zu Beginn der Stunde. Tage, Monate und Jahre werden beim Abruf aus der Ortszeit der Stunde gebildet: Ein Tag hat bei der Zeitumstellung 23 oder 25 Stunden, und ein späterer Wechsel der Zeitzone ändert die Tage der Vergangenheit nicht. Zeitzonen mit einem Versatz von 30 oder 45 Minuten haben keine sauberen Tagesgrenzen (bekannte Einschränkung der ersten Version).

### Verhalten bei Störungen

- Im Diagnosemodus und mit `enabled: false` gibt es keine Statistik; die Abfrage antwortet mit 503 `statistics_unavailable`.
- Zahlen am Rand des Dezimalbereichs und negative Zählerwerte werden übersprungen und gezählt (`health.statistics.errors`), sie beenden den Dienst nicht. Scheitert beim Zusammenführen nur ein Feld (etwa das Mittel), behält es seinen gespeicherten Wert; Zuwachs, Energie und gültige Zeit werden trotzdem übernommen. Scheitert ein Schreibauftrag mit einem SQLite-Fehler (zählt in `database.failed_writes`), hält die Statistik seine Teilzeilen zurück und schreibt sie mit dem nächsten Auftrag (`health.statistics.retried`); doppelt gezählt wird nichts. Zurückgehalten werden höchstens 2000 Teilzeilen, darüber gehen die ältesten verloren (`dropped_parts`).
- Die Zeit eines Ereignisses ist die des Verarbeitens. Staut sich die Warteschlange (bis 10 000 Ereignisse), werden die Segmente entsprechend verschoben; läuft sie über, zählt `health.statistics.dropped`.
- Ist die Datenbank beschädigt, beginnt die Statistik leer (siehe „Prüfung beim Start“).

## Bilanz (Energiefluss)

Aus der Stundenstatistik rechnet die Plattform eine **Energiebilanz**: Erzeugung, Netzbezug, Einspeisung, Batterieladung und -entladung und Hausverbrauch je Stunde, Tag, Monat und Jahr, in kWh, dazu Eigenverbrauch, Eigenverbrauchsquote und Autarkiegrad. Die **Momentanbilanz** zeigt dieselben Größen aus den aktuellen Zuständen in W. Abruf über `GET /api/v1/balance`, `/api/v1/balance/now` und `/api/v1/balance/assignment` (siehe Status-API). Gespeichert wird nichts; die Bilanz rechnet beim Abruf. Ohne Statistik (Diagnosemodus, `enabled: false`) gibt es keine Bilanz.

### Rollen zuordnen

Welche Entität welche Größe liefert, sagt ihre **Rolle**. Ein Profil kann eine Rolle vorgeben (der Schüco SGI gibt `ac_power` die Rolle `pv_production`). Der Zähler (`meter`), Shelly und die Eastron-Zähler (`eastron`) vergeben keine Rollen: Ob ein Zähler Netz-, PV- oder Unterzähler ist, weiß nur der Anwender. Die SMA-Profile (`sma`) geben PV- und Akku-Rollen vor, den Netzwerten aber keine, weil jedes SMA-Gerät denselben Energiezähler meldet (siehe [Gerät einrichten](geraet-einrichten.md#sma-wechselrichter)). Das Fronius-Plugin (`fronius`) vergibt PV-, Netz- und Akku-Rollen; misst ein weiteres Gerät dasselbe, nehmen Sie einem der beiden die Rolle (siehe [Gerät einrichten](geraet-einrichten.md#fronius-anlagen)). Die Kostal-Profile (`kostal`) geben den Wechselrichtern PV- und Akku-Rollen und dem Smart Energy Meter die Netzrollen (siehe [Gerät einrichten](geraet-einrichten.md#kostal-geräte)). Die Rolle steht in der Konfiguration je Punkt unter `entities:` einer Integration oder unter `devices.<gerät>.entities:`:

```yaml
integrations:
  - id: netz
    plugin: meter
    connection: {resource: ir_kopf}               # eine serial_stream-Ressource
    entities:
      obis_1_0_1_8_0_255: {role: grid_import}   # Bezug, Zähler 1.8.0
      obis_1_0_2_8_0_255: {role: grid_export}   # Einspeisung, Zähler 2.8.0
  - id: sgi_2
    plugin: schueco_inverter
    profile: sgi_3502
    variant: serial
    connection: {resource: sgi_bus, address: 2}
    entities:
      ac_power: {role: none}   # die Vorgabe des Profils entfernen (eigener PV-Zähler)
```

- Für ein einzelnes Gerät einer Integration gilt dieselbe Form unter `devices: {"<gerät>": {entities: {…}}}`; der Geräteschlüssel ist `device_key` aus `GET /api/v1/devices`.
- Die Schlüssel sind die **Punktnamen** der Entität (`point` in `GET /api/v1/entities`), beim Zähler `obis_…`, beim SGI `ac_power`.
- Vorrang: Gerät vor Integration vor Profil. `role: none` entfernt eine Rolle. Ein Eintrag kann `role` und `schedules` zugleich haben.
- Rollen: `pv_production`, `grid_import`, `grid_export`, `house_consumption`, `battery_charge`, `battery_discharge` (gerichtet, für Leistungen und Zähler) sowie `grid_power` (positiv = Bezug) und `battery_power` (positiv = Laden), nur für Leistungen mit passender Vorzeichenkonvention. Die Momentanleistungen des Zählers (16.7.0 usw.) tragen „positiv = Bezug“. Sie können `grid_power` bekommen oder eine gerichtete Rolle (zum Beispiel `house_consumption` an einem Unterzähler); eine gerichtete Rolle zählt nur die positive Richtung.
- Eine unbekannte Rolle ist ein Konfigurationsfehler (`role_unknown`). Passt die Rolle nicht zur Entität (eine Leistungsrolle an einem Zähler, `grid_power` ohne Vorzeichenkonvention), bleibt die Entität ohne Rolle, das Gerät läuft weiter, und es gibt einen Befund `role_rejected`. Eine Rolle für einen Punkt, den das Gerät nicht hat, ergibt `role_point_unknown`; eine Rolle für einen Geräteschlüssel, den die Integration nicht angemeldet hat (etwa ein Tippfehler), ergibt `role_device_unknown`.
- `GET /api/v1/entities` zeigt die wirksame Rolle und mit `role_source` ihre Herkunft (`profile` oder `config`).

### Summe und Doppelmessung

- Entitäten derselben Rolle werden **über die Geräte summiert** (zwei Wechselrichter ergeben die Erzeugung).
- **Innerhalb eines Geräts** zählt je Größe nur eine Entität: die mit dem besten `source_rank`, dann ein Zähler vor einer Leistung, dann eine gerichtete vor einer vorzeichenbehafteten Rolle. Ein Wechselrichter mit Wirkleistung und Ertragszähler wird so nicht doppelt gezählt.
- Messen **zwei Geräte** dieselbe Energie (Wechselrichter und eigener PV-Zähler), entfernt man die Rolle bei einem. `GET /api/v1/balance/assignment` zeigt, welche Entität welcher Größe zugeordnet ist. Liefert ein Gerät Erzeugung und eine andere Größe, nennt die Zuordnung den Hinweis `possible_double_count` (nur ein Hinweis).
- Einheiten werden nach kWh umgerechnet (W, kW, Wh, kWh). Eine Entität mit anderer Einheit geht nicht ein (`unit_unconvertible`).

### Rechnung

- Energie je Stunde aus der Statistik: bei Zählern der Zuwachs, bei Leistungen die Energie der Richtung; `grid_power` liefert Bezug (positiv) und Einspeisung (negativ) getrennt, auch wenn die Leistung in der Stunde das Vorzeichen wechselt.
- **Hausverbrauch:** gemessen, wenn eine Entität `house_consumption` hat; sonst berechnet als Erzeugung + Bezug + Batterieentladung − Einspeisung − Batterieladung. Eine Anlage ohne Batterie ist ohne Batterie vollständig.
- **Kennzahlen:** Eigenverbrauch = Erzeugung − Einspeisung; Eigenverbrauchsquote = Eigenverbrauch / Erzeugung; Autarkiegrad = 1 − Bezug / Hausverbrauch. Ist der Nenner 0, ist die Kennzahl `null` (`no_production`, `no_consumption`). Fehlen in einer Periode Stunden, rechnen die Kennzahlen über die Stunden, in denen ihre Größen vollständig sind, und tragen `partial`. Lädt eine Batterie aus dem Netz, stimmt die Eigenverbrauchsquote nicht mehr: Die Ladung aus dem Netz zählt dann als Eigenverbrauch.
- Energien werden auf 9 Nachkommastellen (kWh) gerundet, Quoten auf 6.
- Erzeugung, Bezug und Einspeisung braucht jede Bilanz. Fehlt eine dieser Rollen ganz, ist die Bilanz unvollständig (`missing_roles`), und der Hausverbrauch ist nicht berechenbar.

### Lücken und Abdeckung

- Fehlt in einer Stunde die Statistikzeile einer zugeordneten Entität, ist die Größe in dieser Stunde nicht berechenbar. Die Periode nennt `missing_hours` und die ersten fehlenden Stunden; die Summe über die übrigen Stunden steht trotzdem da, mit `status: partial`.
- **Nachts:** Ein Wechselrichter, der nachts schweigt, hat keine Zeilen. Für die Erzeugung zählt eine fehlende Stunde als 0, wenn die Sonne die ganze Stunde unter dem Horizont stand oder die Stunde weniger als eine Stunde nach Sonnenaufgang beginnt oder weniger als eine Stunde vor Sonnenuntergang endet: Dann schlafen viele Wechselrichter noch (beim SGI etwa mit `offline_at_night`), und die Erzeugung ist klein. Eine echte Lücke in dieser Zeit fällt dadurch nicht auf. Dafür braucht es den Standort (`location` mit Breite, Länge und Zeitzone). Ohne Standort ist jede fehlende Stunde eine Lücke, und die Antwort sagt warum (`location_missing`).
- **Nachholstunden:** Nach einer Lücke trägt die erste Stunde eines Zählers den Zuwachs der ganzen Ausfallzeit (siehe Statistik). Die Bilanz markiert sie als `catch_up`. Über die Periode stimmt die Summe, die Verteilung auf die Stunden nicht. Liegt die Lücke über einer Periodengrenze, ist die Periode davor unvollständig und die danach trägt den Nachholwert. Eine Lücke direkt vor dem Beginn der Abfrage erkennt die Bilanz nicht.
- `coverage` ist der Anteil der Stunden mit allen Zeilen, `valid_share` die gültige Zeit der Zeilen im Verhältnis zur Periode (nachts bei Wechselrichtern entsprechend klein). Die Statistik kennt nur „gültig“ und „nicht gültig“; eine Aufteilung nach veraltet, unplausibel und nicht verfügbar gibt es noch nicht.

### Prüfung beim Start

Zwei Minuten nach dem Start und danach alle zwei Minuten prüft die Plattform die Zuordnung und schreibt jeden neuen Befund einmal als Warnung ins Log, zum Beispiel `balance: missing roles grid_export`, `balance: role_rejected netz … sign_convention_mismatch` oder `balance: possible_double_count …`. Die Prüfung wartet, weil sich Geräte erst nach dem Start anmelden. Gemeldet wird auch `source_not_present`: Eine Entität mit Rolle gehört zu einem Gerät, das in diesem Lauf keine Integration angemeldet hat (Integration entfernt oder Gerät noch nicht erreicht, etwa ein Wechselrichter nachts). Ihre Stunden fehlen dann in der Bilanz. Die Plattform läuft trotz Befunden weiter; scheitert die Prüfung selbst, steht `balance check failed` im Log, die Aufzeichnung läuft weiter.

### Grenzen

Höchstens 10 000 Perioden und 50 000 Stunden (fast sechs Jahre) je Abfrage, wie bei der Statistik; anders als dort zählt die Länge des Zeitraums, nicht die Zahl der gespeicherten Zeilen, weil die Bilanz jede Stunde betrachtet. Ohne `from` reicht `period=year` fünf Jahre zurück. Gerechnet wird im Datenbankthread.

## Tagesabschlüsse

Die Plattform schreibt jeden abgeschlossenen Tag der Energiebilanz automatisch fest, damit eine spätere Änderung der Zuordnung oder nachgelieferte Zählerwerte ihn nicht stillschweigend verändern. Die Abschlüsse liegen in einer eigenen Datei `closings.db` im Datenverzeichnis. Sie wird nur angehängt: Datenbankauslöser verbieten `UPDATE` und `DELETE`.

### Einstellungen

```yaml
storage:
  closings:
    enabled: true        # false: keine Tagesabschlüsse
    wait_minutes: 120    # 0 bis 1440
    lookback_days: 14    # 1 bis 366
```

- `wait_minutes` (Vorgabe 120): Ein Ortstag gilt als abgeschlossen, wenn Mitternacht (Ortszeit) plus diese Wartezeit vorbei ist. Die Wartezeit lässt späte Zählerwerte noch eingehen.
- `lookback_days` (Vorgabe 14): So viele Tage zurück schreibt und prüft die Plattform. Ältere Tage bleiben endgültig; sie werden nicht mehr automatisch korrigiert.

### Wann ein Tag festgeschrieben wird

- Ein periodischer Dienst (erste Prüfung eine Minute nach dem Start, danach alle 10 Minuten) schreibt jeden abgeschlossenen Ortstag im Rückblickfenster ohne Abschluss als **Version 1** fest. Der Tag zählt nach der Ortszeit der Plattform (ohne `location` nach UTC); die Zeitzone steht je Abschluss in der Datei. Ein Tag mit Zeitumstellung hat 23 oder 25 Stunden.
- Nicht festgeschrieben wird ein Tag, für den keine zugeordnete Entität eine Statistikzeile hat (vor der Inbetriebnahme, Anlage aus), und kein Tag, solange eine der drei Pflichtrollen (Erzeugung, Bezug, Einspeisung) fehlt. Wird die Rolle innerhalb des Rückblickfensters nachgeholt, entsteht der Abschluss dann.
- Ein Tag mit Lücken wird festgeschrieben (`complete: false`, die Größen nennen ihre fehlenden Stunden) und später korrigiert, wenn die Werte nachkommen.
- **Korrekturen:** einmal pro Stunde (und beim Start) rechnet der Dienst alle Tage im Rückblickfenster neu. Weicht das Ergebnis oder die Rollenzuordnung von der neuesten Version ab, hängt er die nächste Version an, mit dem Grund `late_data` oder `roles_changed`. Die alten Versionen bleiben lesbar, gleiche Ergebnisse erzeugen nichts.
- Tage außerhalb des Rückblickfensters bleiben endgültig; eine spätere Korrektur ist (noch) nicht vorgesehen.
- Abruf: `GET /api/v1/balance/closings` und `/closings/{day}`, als JSON oder CSV (Status-API).

### Rollen, Zeitzone und Wartezeit

- Ändert sich die Rollenzuordnung (auch nur der Name einer Entität), entsteht für die Tage im Rückblickfenster eine neue Version mit dem Grund `roles_changed`; `roles` zeigt je Version, welche Entitäten eingingen. So lässt sich eine falsch zugeordnete Rolle nachträglich korrigieren. Wird dagegen eine Rolle ohne Vorgeschichte ergänzt (etwa eine Batterie ohne Statistik der letzten Tage), kann die neue Version dieser Tage schlechter ausfallen (`complete: false`); die frühere Version bleibt lesbar.
- Ein festgeschriebener Tag behält seine Zeitzone: Wird `location` erst später gesetzt, schreibt die Plattform die alten Tage nicht mehr neu. Neue Tage zählen in der neuen Zone.
- `wait_minutes` sollte größer sein als `storage.statistics.flush_seconds` (in Minuten): Sonst fehlt die letzte Stunde des Tages bei der ersten Version oft noch, und es folgt gleich eine Korrektur.
- Die Tage werden mit einem Tag Vorlauf gerechnet, damit der Nachholwert eines Zählers nach einer Lücke (`catch_up_hours`) in der ersten Version schon steht.

### Wenn `closings.db` nicht geöffnet werden kann oder beschädigt ist

Die Aufzeichnung läuft weiter, die Abschlüsse sind dann nicht verfügbar (Warnung im Log, die API antwortet 503 `closings_unavailable`). Anders als die Hauptdatenbank ersetzt die Plattform eine beschädigte `closings.db` **nicht** durch eine leere und verschiebt sie auch nicht: Die Datei bleibt, wie sie ist, bis der Administrator handelt (aus einer Sicherung zurückspielen oder die Datei beiseite legen; dann beginnt eine neue). Die Datei wird mit gesichert (siehe „Sicherung und Wiederherstellung“). Fehler beim Schreiben (`closings failed: <Fehlerart>`) werden je Art einmal gemeldet und beim nächsten Lauf erneut versucht.

Ist die Statistik abgeschaltet, schreibt die Plattform keine neuen Abschlüsse, die vorhandenen bleiben über die API lesbar.

## Reihen (Preise und Prognosen)

Dienste wie Strompreis oder Wetterprognose liefern Werte für die **Zukunft**. Die Plattform speichert sie als Reihen in einer eigenen Datei `series.db` im Datenverzeichnis. Jede Änderung ist eine neue **Version**, alte Versionen bleiben lesbar (so lässt sich später nachvollziehen, welche Prognose zu einem Zeitpunkt galt). Die Datei wird nur angehängt: Datenbankauslöser verbieten `UPDATE` und `DELETE`; nur das Aufräumen alter Versionen löscht.

Ein Plugin schreibt nur unter dem Schlüssel `<Instanzkennung>/<name>`; zwei baugleiche Geräte (`sgi_1`, `sgi_2`) haben deshalb getrennte Reihen. Eine Veröffentlichung mit denselben Punkten, derselben Auflösung und Einheit wie die jüngste Version schreibt nichts. Lesen kann man über die Status-API (`GET /api/v1/series`, Rolle `viewer`, siehe API-Referenz) und über die Plugin-API.

### Einstellungen

```yaml
storage:
  series:
    enabled: true     # false: keine Reihen; Plugins erhalten series_unavailable
    keep_days: 90     # 1 bis 3650
```

- `keep_days` (Vorgabe 90): Versionen, die älter sind, räumt die Plattform auf (zwei Minuten nach dem Start, danach alle 6 Stunden, in Päckchen zu 50 Versionen). Die jüngste Version jedes Schlüssels bleibt immer, auch wenn sie älter ist.
- Je Reihe höchstens 10 000 Punkte. Bei einem Preis je Stunde und einer Veröffentlichung am Tag wächst die Datei um wenige Kilobyte je Tag.

### Wenn `series.db` nicht geöffnet werden kann oder beschädigt ist

Wie bei `closings.db`: Die Plattform läuft weiter, die Reihen sind nicht verfügbar (Warnung im Log, die API antwortet 503 `series_unavailable`, Plugins erhalten `series_unavailable`). Eine beschädigte Datei wird **nicht** ersetzt oder verschoben; aus einer Sicherung zurückspielen oder beiseite legen (dann beginnt eine neue). Fehler beim Schreiben (`series failed: <Fehlerart>`) werden je Art einmal gemeldet. Der Block `series` in `GET /health` ist `null`, wenn die Reihen abgeschaltet sind, und `{"available": false}`, wenn sich die Datei nicht öffnen ließ; sonst zeigt er die Zähler (`versions_written`, `unchanged`, `publish_errors`, `cleaned`).

## Befehlskern (`control`)

Die Plattform führt ein dauerhaftes Befehlsprotokoll und kann Geräte schalten, wenn ihr Plugin das unterstützt (mitgeliefert: das Shelly-Plugin). Im Auslieferungszustand ist die Steuerung aus (`control.active: false`, kein Ausgang freigegeben). Wer die Plattform betreibt, merkt vom Befehlskern nur die Datei `commands.db`, den Block `commands` in der Gesundheitsanzeige und diesen Abschnitt.

Was der Kern leistet (für spätere Stufen und für Prüfungen durch Tests):

- Jeder Befehl durchläuft feste Zustände: angefordert, geprüft, eingereiht, gesendet, bestätigt oder fehlgeschlagen, abgelehnt, dazu „Bestätigung ausstehend“, „gesendet, unbestätigt“ und „Zustand unbekannt“.
- Ein Sollwert wird gegen Grenzen und Schrittweite des Schreibpunkts geprüft, Schalter nehmen nur 0 und 1.
- Eine Kennung verhindert doppelte Befehle (Vorgabe 60 s). Eine Kennung steht für einen Sollwert **eines** Werts: dieselbe Kennung mit demselben Wert und Sollwert ist ein Duplikat; mit einem anderen Sollwert oder für einen anderen Wert ist sie ein Konflikt und wird abgelehnt. Ausnahme ist der Stopp: Hält gerade ein anderer Wert die Kennung, zählt er wie ein Befehl ohne Kennung, und die Kennung bleibt bei jenem Wert.
- Mindestabstände gelten je **Ausgang** (siehe unten) und je Gerät. Verlangt wird je Ausgang der Abstand des **neuen** Befehls, gemessen ab dem letzten gesendeten Befehl an irgendeinen Wert desselben Ausgangs; dazu kommt der Abstand je Gerät (`device_min_interval_seconds`). Auch ein noch wartender Befehl zählt. Ein zu früher Befehl wird mit `too_soon` abgelehnt, die Wiederholung ist Sache des Aufrufers. Ein Stopp braucht keinen Abstand und setzt selbst keinen.
- Wird ein Befehl gesendet, enden die auf Bestätigung wartenden Befehle **desselben Ausgangs** als „unbestätigt“ (Grund `superseded`, beim Stopp `stopped`).
- Der Befehl steht als „gesendet“ dauerhaft im Protokoll, **bevor** das Gerät angesprochen wird. Nach einem Absturz oder Neustart wird nichts erneut gesendet: Was nie gesendet wurde, wird `failed` (Grund `restart`), was gesendet sein könnte, wird `unknown`.

Die Einstellungen (Abschnitt `control` in `confluxius.yaml`, alle mit Vorgabe):

| Schlüssel | Vorgabe | Grenzen | Bedeutung |
| --- | --- | --- | --- |
| `enabled` | `true` | | schaltet den Kern (Protokoll, Wiederherstellung) ab; ändert nichts am Schreibschutz |
| `active` | `false` | | Hauptschalter für das Schreiben auf Geräte; aus: ein Befehl an einen bekannten Wert wird mit `control_off` abgelehnt |
| `devices` | `[]` | bis 256 Einträge | **ohne Wirkung**. Der Schlüssel wird noch angenommen, damit eine alte Datei nicht in den Diagnosemodus führt; er gibt nichts frei |
| `dedup_seconds` | 60 | 10–600 | Fenster, in dem dieselbe Kennung als doppelt gilt |
| `device_min_interval_seconds` | 2 | 0–3600 | Mindestabstand zwischen zwei Befehlen an dasselbe Gerät |
| `execute_timeout_seconds` | 30 | 1–300 | Zeitgrenze für das Ausführen eines Befehls |
| `queue_limit` | 16 | 1–256 | höchstens so viele wartende Befehle je Gerät |
| `keep_days` | 365 | 30–3650 | so lange bleiben abgeschlossene Befehle im Protokoll |
| `reconcile_seconds` | 300 | 10–86400 | Abstand des Abgleichs der Befehle mit unbekanntem Ausgang (`unknown`); der erste Lauf folgt 15 s nach dem Start |

### Die vier Schutzebenen

Ein Befehl erreicht ein Gerät nur, wenn **alle vier Ebenen** offen sind, jede mit eigenem Ablehnungsgrund:

1. **Hauptschalter** `control.active` (sonst `control_off`).
2. **Schreibpunkt:** Er steht im Geräteprofil, nach dem das Gerät gerade gelesen wird, dieses Profil ist **verifiziert** (`verified_document`, `field_tested`) oder **vom Gerät gemeldet** (`device_reported`, nur im Code gebaute Profile wie das des Shelly), die Instanz läuft und das Plugin kann schreiben (sonst `point_not_writable`). Ein unverifiziertes Profil hat keine Schreibpunkte, und eine Profildatei kann `device_reported` nicht behaupten.
3. **Freigabe des Ausgangs** (sonst `output_not_released`).
4. **Rolle** des Aufrufers: nur `operator` (sonst `role_forbidden`).

Geprüft wird bei der Annahme in der Reihenfolge `unknown_entity`, `control_off`, `point_not_writable`, `output_not_released`, `role_forbidden`, dann der Sollwert, dann `on_not_allowed`, dann Duplikat oder Konflikt, `queue_full` und `too_soon`.

Hauptschalter und Freigaben werden bei jeder Prüfung neu gelesen: bei der Annahme, bevor ein Befehl als „gesendet“ gespeichert wird, und noch einmal unmittelbar bevor das Plugin schreiben soll. Abschalten und Entziehen wirken damit ohne Neustart auch auf wartende Befehle (`failed` mit `control_off` bzw. `output_not_released`). **Einen Schreibvorgang, den das Plugin schon ausführt, hält das nicht zwingend auf.** Auch ein Befehl, der gerade übergeben wurde, kann noch beim Gerät ankommen.

`control.devices` ist entfallen. Steht es noch in der Konfiguration, gibt es **nichts** frei; die Plattform meldet beim Start `control_devices_obsolete` im Log und zählt die Einträge in `health.commands.control.legacy_devices`. Jeder Ausgang muss neu beim Gerät freigegeben werden.

### Ausgänge freigeben

Ein **Ausgang** ist das, was als eine Sache bedient wird, etwa ein Relais oder ein Rollladen. Welche Werte zu einem Ausgang gehören und welcher **Art** er ist (Schalter `switch`, Licht `light`, Rollladen `roller`, Einzelwert `value`), sagt das Plugin. Ein beschreibbarer Wert, zu dem das Plugin nichts sagt, bildet einen Ausgang für sich; Schlüssel ist dann sein Punktname.

**Stand des mitgelieferten Shelly-Plugins:** Es fasst die Werte eines Kanals zu einem Ausgang zusammen. Die Schlüssel sind `relay_N` (Generation 1), `switch_N` (Generation 2), `light_N`, `roller_N` (Generation 1) und `cover_N` (Generation 2); `N` ist die Nummer des Kanals.

| Ausgang | Art | Werte (Aufgabe) | Mögliche `attached` |
| --- | --- | --- | --- |
| `relay_N`, `switch_N` | `switch` | Ein/Aus (`state`); Auslösen `relay_N_pulse` bzw. `switch_N_pulse` (`pulse`, Knopf) | `light`, `socket`, `door`, `other` |
| `light_N` | `light` | Ein/Aus (`state`) und Helligkeit `light_N_brightness` (`level`, 1 bis 100); kein Auslösen | `light`, `socket`, `door`, `other` |
| `roller_N`, `cover_N` | `roller` | Position `roller_N_position` bzw. `cover_N_position` (`position`, 0 bis 100, nur bei kalibriertem Rollladen) und die Knöpfe `…_open`, `…_close`, `…_stop` (`up`, `down`, `stop`) | `cover`, `door`, `other` |

Auf, Ab und Stopp gibt es für jeden Rollladenkanal, der seinen Zustand meldet, **auch ohne Kalibrierung**; nur die Position braucht sie. Ein Shelly 2.5 im Rollladenbetrieb hat kein Relais und darum kein Auslösen. Das Auslösen gibt es nur bei Relais (Generation 1) und Schaltern (Generation 2), nicht beim Licht. Die Freigabe gilt dem Ausgang: Wer `relay_0` freigibt, gibt Ein/Aus **und** Auslösen frei, wer `roller_0` freigibt, Position, Auf, Ab und Stopp. Die früheren Schlüssel `light_N_brightness`, `roller_N_position` und `cover_N_position` sind keine Ausgänge mehr, sondern Werte von `light_N`, `roller_N` bzw. `cover_N`. Ein/Aus des Lichts gehört seit 1b zur Art `light` (vorher `switch`).

**Kennung `layout: 2`.** Wegen der Zuordnung nach Ausgängen zählt eine Freigabe in einer **Konfigurationsversion** (über die API gespeichert) nur noch, wenn der Eintrag `layout: 2` trägt. Die API setzt die Kennung bei jedem Speichern selbst; sie erscheint nicht in `GET /api/v1/outputs`, und `PATCH` verlangt sie nicht. Ein Eintrag mit `allowed: true` ohne `layout: 2` (zum Beispiel aus einer sehr alten, zurückgespielten Sicherung) gibt **nichts** frei: Der Ausgang ist gesperrt und erscheint als zurückgenommen (`withdrawn`). Dann **geben Sie den Ausgang einmal neu frei**; das Speichern der Einstellung genügt. Beim Start steht dazu je Ausgang `output_release_outdated` im Log. Die Kennung ist ein neuer Schlüssel im gespeicherten Eintrag: Eine ältere Programmversion lehnt ihn als unbekannt ab und startet im Diagnosemodus (siehe „Zurück auf eine ältere Programmversion“).

**YAML braucht die Kennung nicht.** Instanzen aus `confluxius.yaml` schreibt der Anwender selbst, und die Plattform ändert sie nie; dort gilt `allowed: true` wie bisher, auch ohne `layout`. Das heißt für Freigaben, die **vor 1b** in der YAML-Datei geschrieben wurden: Sie bleiben gültig und gelten mit 1b für den ganzen Ausgang. Eine Freigabe von `relay_N` oder `switch_N` erlaubt nun auch das Auslösen, eine von `light_N` auch die Helligkeit, und bei `light_N` mit `attached: door` ist „Ein“ nun **gesperrt** (`on_not_allowed`, wie bei einem Schalter; die Helligkeit bleibt erlaubt). Wer so betreibt, prüft die Datei nach dem Update und ändert `attached` oder nimmt die Freigabe zurück.

**Entfallene Schlüssel.** Gespeicherte Einträge unter `light_N_brightness`, `roller_N_position` und `cover_N_position` lassen sich nicht erneut freigeben (`invalid_parameter`), weil diese Werte zum Ausgang `light_N`, `roller_N` bzw. `cover_N` gehören. Geben Sie stattdessen `light_N`, `roller_N` bzw. `cover_N` frei und entfernen Sie den alten Eintrag mit `null`. Wer in der YAML-Datei noch einzelne Schlüssel dieser Art hat, verschiebt die Freigabe auf den gruppierten Schlüssel; `output_gone_yaml` steht bei jeder Erkennung im Log, bis das geschehen ist.

Die Einstellungen stehen im Eintrag der Integration beim Gerät:

```yaml
integrations:
  - id: shelly_hof
    plugin: shelly
    # settings und connection wie bisher
    devices:
      <device_key>:
        outputs:
          relay_0:
            allowed: true
            attached: door      # light | socket | door | cover | other
            confirm: true
            name: "Garagentor"
```

- **Ab Werk ist alles gesperrt.** Fehlt der Eintrag oder `allowed: true`, ist der Ausgang gesperrt; ein neu erkannter Ausgang ist nie von selbst schaltbar. Die Freigabe gilt dem ganzen Ausgang: Bekommt er später einen weiteren Wert, ist auch dieser bedienbar.
- **`attached`** (was angeschlossen ist) ist zum Erlauben nötig. Bei den Arten `switch` und `light`: `light`, `socket`, `door`, `other`; bei `roller`: `cover`, `door`, `other`; bei `value`: nur `other`.
- Steht `allowed: true` ohne `attached`, mit einem unbekannten oder mit einem zur Art nicht passenden Wert, ist **nur dieser Ausgang** gesperrt; die Plattform startet normal. Sie meldet das je Ausgang einmal je Lauf mit `attached_mismatch` im Log, sobald ein Befehl ihn prüft. Ein falscher Schlüssel in einem Eintrag (zum Beispiel `atached`) oder ein falscher Typ (`allowed: "ja"`, `attached: null`) ist dagegen ein Konfigurationsfehler (`output_invalid`) und führt in den Diagnosemodus.
- **Tor/Tür:** Bei `attached: door` an einem Ausgang der Art `switch` oder `light` lehnt die Plattform das Einschalten (Sollwert 1 des Ein/Aus-Werts) mit `on_not_allowed` ab; Ausschalten, Knöpfe und die Helligkeit eines Lichts bleiben erlaubt. Bei Rollläden und Werten gibt es diese Sperre nicht. Wer ein dauerhaftes Ein braucht, wählt `other`.
- **`confirm`** sagt, ob vor dem Schalten nachgefragt werden soll; ohne Angabe gilt es nur bei `door`. Es ist ein Hinweis für Bedienoberflächen: **Die API fragt nicht nach.**
- **`name`** ist optional (höchstens 80 Zeichen). Die Namen in Exporten ändern sich dadurch nicht.
- Die Einstellungen hängen am Geräteschlüssel (beim Shelly aus der MAC), nicht an der Adresse. Haben zwei Instanzen dasselbe Gerät angemeldet, gelten die Einstellungen der Instanz, der es gerade gehört. Mit dem Entfernen des Geräts verschwinden sie.

**Wo ändern:** Die Weboberfläche hat dafür den Schalter auf „Stammdaten“, den Abschnitt „Schalten“ im Dialog „Bearbeiten“ und Bedienelemente in der Geräteliste (siehe `oberflaeche.md`, Abschnitt „Steuerung“). Geräte aus einer Konfigurationsversion ändert man auch über die API (`PATCH /api/v1/integrations/{id}` mit `changes.outputs`, siehe Status-API), ohne Neustart. `GET /api/v1/outputs` listet die Ausgänge mit Schlüssel, Art, Einstellung und Sperrgrund. Geräte aus `confluxius.yaml` stellt man nur in der Datei ein; ihre Freigaben gelten so, **wie die Datei beim Start gelesen wurde**, eine Änderung wirkt erst nach einem Neustart. Über die API erlauben lässt sich nur ein Ausgang, den das Gerät gerade kennt; ein gespeicherter lässt sich auch sonst sperren.

### Hauptschalter

Den Hauptschalter liest `GET /api/v1/control` und ändert `PUT /api/v1/control`. Die Änderung wird als eigene Konfigurationsversion gespeichert und gilt sofort, ohne „Neustart nötig“; eine schon vorher wartende Änderung bleibt wartend. Diese Änderung und das Ändern von Freigaben verlangen **immer** die Anmeldung eines `operator`, auch wenn noch kein Benutzer angelegt ist (dann antwortet die API mit 401).

**Quelle:** Steht ein Abschnitt `control` in `confluxius.yaml` (auch ohne `active`), gehört der Schalter der Datei. Die API zeigt ihn dann nur an und lehnt jede Änderung ab, auch das Ausschalten (409 `section_owned_by_yaml`). Es gilt der Stand beim Start; zum Abschalten ändert man die Datei und startet neu.

**Beides geht nicht:** Wurde der Schalter einmal über die API gespeichert, steht `control` in der Konfigurationsversion. Wird danach ein Abschnitt `control:` in die YAML-Datei geschrieben, auch nur mit `keep_days`, steht der Abschnitt in beiden Quellen (`section_owned_by_yaml`), und **der nächste Start führt in den Diagnosemodus**. Abhilfe: den Abschnitt wieder aus der Datei nehmen. Wer andere Einstellungen des Abschnitts ändern will, führt den ganzen Abschnitt samt `active` in der YAML-Datei und schaltet dort.

**Ausschalten wirkt immer sofort:** mit dem Aufruf, auch während eine andere Änderung läuft, und unabhängig von `base_revision` (ein veralteter Stand verhindert kein Ausschalten). Lässt es sich nicht speichern, bleibt die Steuerung trotzdem aus, auch ohne Konfigurationsversionen (503). Die Fehlerantwort trägt dann `control_off_unsaved: true`, und `GET /api/v1/control` meldet `unsaved_off: true`: Die Steuerung ist aus, aber die gespeicherte Konfiguration sagt das nicht ausdrücklich. **Ein Neustart schaltet dann wieder ein, wenn dort noch „an“ steht.** (`unsaved_off` erscheint auch, wenn dort gar nichts steht; dann bleibt sie nach dem Neustart aus.) Abhilfe: Ursache beheben und noch einmal ausschalten. Das gilt nicht für einen Schalter aus der YAML-Datei. Zwei Grenzen: Die Antwort sagt nicht, ob die Notfallkopie in `config-backup/` geschrieben wurde; scheiterte das (`config_backup_failed` im Log), kann die neueste Kopie noch „an“ enthalten. Und nach einer Fehlerantwort auf ein **Einschalten** prüft man den Stand mit `GET`, weil ein Fehler nach dem Speichern die Steuerung eingeschaltet lassen kann.

### Stopp

Ein Wert, den das Plugin als Stopp ausweist (ein Knopf), wird bevorzugt behandelt. Die vier Schutzebenen gelten auch für ihn. Er wird weder wegen Mindestabständen noch wegen voller Warteschlange abgelehnt, kommt an den Anfang der Warteschlange seines Geräts (hinter schon wartende Stopps) und beendet die noch nicht geschriebenen Befehle desselben Ausgangs, die vor ihm angenommen wurden (`failed`, `stopped`). Je Ausgang wartet höchstens ein Stopp; ein weiterer wird als Duplikat beantwortet. Ein angenommener Stopp wird auch dann ausgeführt, wenn der Aufrufer die Anfrage abbricht, sofern die Prüfungen vor dem Schreiben ihn noch zulassen und die Plattform läuft.

Ein laufender Schreibvorgang wird nicht abgebrochen. Der Stopp wartet deshalb auf den **gerade laufenden Schreibvorgang desselben Geräts** (auch an einem anderen Ausgang; Zeitgrenze `execute_timeout_seconds`, Vorgabe 30 s; **beim Shelly höchstens 10 s**, denn das Plugin gibt jedem Schreibvorgang eine eigene Frist von 10 s, siehe „Was geschrieben wird“) und auf vor ihm wartende Stopps anderer Ausgänge. Läuft auf der Verbindung gerade eine Abfrage, wartet der Schreibvorgang auch diese ab; weiteren wartenden Abfragen geht er vor, sofern das Plugin ihn als Steuerzugriff ausführt (so beim Shelly). Dazu kommt die Zeit für das Befehlsprotokoll.

**Der Stopp ist kein Not-Halt.** Er braucht das Netz, eine laufende Plattform, eingeschaltete Steuerung und die Freigabe des Ausgangs. **Das Abschalten der Steuerung oder das Entziehen einer Freigabe hält keinen fahrenden Rollladen an;** danach wird auch ein Stopp abgelehnt. Not-Halt und Endschalter gehören in die Installation, nicht in confluxius.

### Verschwundene Ausgänge

Zeigt eine erfolgreiche Erkennung eines Geräts einen erlaubten Ausgang nicht mehr (zum Beispiel nach einem Wechsel der Betriebsart von Relais auf Rollladen), **nimmt die Plattform die Freigabe zurück**: Er ist sofort gesperrt, und eine neue Konfigurationsversion speichert `allowed: false` mit `withdrawn: true` (Log `output_withdrawn`, in `GET /api/v1/outputs` als `withdrawn`). Taucht er später wieder auf, wird nichts von selbst freigegeben; auch das Zurücknehmen einer gescheiterten Änderung belebt die Freigabe nicht. Erneutes Speichern der Einstellung durch den Anwender hebt den Vermerk auf. Eine gescheiterte Erkennung entzieht nichts.

- **Jede** erfolgreiche Erkennung ohne den Ausgang entzieht die Freigabe **dauerhaft**, auch wenn die Ursache nur diesen einen Start betrifft: etwa ein Profil, das fehlt, oder ein Profil, das nicht verifiziert ist und darum keine Schreibpunkte hat (auch nach der Bestätigung am Gerät, siehe `allow_unverified_profiles`).
- Lässt sich der Entzug nicht speichern, steht `output_withdraw_not_saved` im Log. Der Ausgang bleibt dann nur **bis zum Neustart** gesperrt, sofern sich der Entzug nicht vorher doch speichern lässt (die nächste Erkennung des Geräts versucht es erneut). Nach einem Neustart gilt die gespeicherte Freigabe, bis eine Erkennung den Ausgang wieder nicht zeigt.
- Jedes betroffene Gerät erzeugt eine eigene Konfigurationsversion. Viele Entzüge verdrängen so ältere Versionen aus den aufbewahrten.
- Bei Geräten aus der **YAML-Datei** ändert die Plattform nichts: Sie meldet nur `output_gone_yaml`. Die Freigabe bleibt in der Datei, und taucht ein Ausgang unter demselben Schlüssel wieder auf, ist er wieder erlaubt. Entfernen Sie den Eintrag selbst.
- Die Plattform bemerkt nur, was sie erkennt (beim Start der Instanz oder wenn das Plugin sein Gerät im Betrieb neu meldet). Wechselt ein Gerät zweimal, bevor sie es neu erkennt, bleibt das unbemerkt. Eine geänderte Kalibrierung eines Shelly-Rollladens übernimmt die Plattform bei der nächsten Erkennung; die Freigabe des Rollladens bleibt dabei bestehen, nur die Position kommt hinzu oder fällt weg.
- Eine Änderung an Ausgängen, an der Anzeigeauswahl oder an der Exportauswahl wird zu Ende geführt, auch wenn der Aufrufer die Anfrage abbricht.

### Zurück auf eine ältere Programmversion

Eine ältere Version kennt `outputs` nicht, meldet einen Konfigurationsfehler und startet im **Diagnosemodus, also ohne jedes Gerät**, sobald die aktive Konfigurationsversion oder die YAML-Datei `outputs` enthält. Wer zurück will, braucht die **Sicherung von vor dem Update**; der alte Programmstand allein genügt nicht. Legen Sie sie vor dem Update an.

### Nur im Heimnetz

Wer steuern kann, kann Tore, Lasten und Rollläden bewegen. Die Netzbindung hat keine Bremse gegen das Erraten von Passwörtern: Betreiben Sie die Steuerung nur in einem vertrauenswürdigen Heimnetz und stellen Sie den Port nie ins Internet. Maschinentoken gehören zu keinem Benutzer; das Sperren eines Benutzers widerruft sie nicht, widerrufen Sie sie einzeln. Solange kein Benutzer angelegt ist, lassen sich Adresse und Einstellungen eines Geräts auf dem Rechner selbst ohne Anmeldung ändern, auch bei einem freigegebenen Gerät. Beim Shelly wandert die Freigabe dabei nicht auf ein anderes Gerät: Sie hängt an der MAC, und das Plugin prüft vor jedem Schreiben, ob unter der Adresse noch dieses Gerät antwortet.

### Was geschrieben wird

Das **Shelly-Plugin** (Generation 1 und 2) die Punkte, die es bei der Erkennung des Geräts findet: Relais und Schalter (0/1), Rollladenposition (0–100, nur kalibrierte Rollläden), Lichter und Dimmer (Ein/Aus und Helligkeit 1–100; Generation 1 nur Dimmer, Bulb, Duo und Vintage, nicht der RGBW2). Dazu kommen die Knöpfe Auslösen, Auf, Ab und Stopp dazu (Tabelle oben). Jeder Ausgang muss freigegeben sein. Schalter und Licht gelten nach 10 s als bestätigt (die Helligkeit mit zwei Prozent Toleranz), die Rollladenposition nach 120 s mit zwei Prozentpunkten Toleranz. Der Mindestabstand eines Befehls ist 2 s für Ein/Aus, 10 s für Rollladenposition, Auf und Ab, 5 s für das Auslösen und 0 für den Stopp; ein früherer Befehl wird mit `too_soon` abgelehnt (der Stopp nie). Zugangsdaten der Geräte stehen wie beim Lesen an der Ressource. Wechselrichter werden nicht beschrieben.

- **Auslösen** schaltet das Relais für 1 s ein; das Gerät schaltet danach selbst zurück, die Plattform sendet kein „Aus“. Vor dem Impuls liest das Plugin in derselben Verbindung den Zustand des Relais. Ist es eingeschaltet, endet der Befehl `failed` mit `relay_on`; lässt sich der Zustand nicht als Ein oder Aus lesen, mit `state_unknown`. In beiden Fällen wird nichts gesendet.
- **Auf, Ab und Stopp** gehen an den Rollladen, auch wenn er nicht kalibriert ist. Der Stopp ist kein Not-Halt (siehe „Stopp“).
- **Knöpfe lesen nichts zurück.** HTTP 200 des Geräts gilt als Ergebnis, der Befehl ist dann `confirmed`. Das heißt nur, dass das Gerät den Befehl angenommen hat, nicht, dass der Rollladen angekommen oder das Tor bewegt ist.
- **Eine Schreibanfrage wird nie wiederholt** (Plugin-Option `once`), auch nicht, wenn die Verbindung abbricht. Dann bleibt der Befehl `unconfirmed`, weil das Gerät ihn schon ausgeführt haben kann. Nur die Antwort auf eine 401-Aufforderung (Anmeldung) wird gesendet, ebenfalls nur einmal.
- **Frist von 10 s:** Das Plugin gibt jedem Schreibvorgang vom Aufruf an eine eigene Frist von 10 s, einschließlich des Wartens auf die Verbindung (etwa eine Abfrage, die gerade läuft). Läuft sie ab, bevor die Anfrage gesendet wurde, endet der Befehl `failed` mit `write_deadline` (nichts ist angekommen). Läuft sie danach ab, endet er `unconfirmed` mit `timeout`. Das Plugin kennt `execute_timeout_seconds` nicht, aber der Kern bricht den Schreibvorgang zu dieser Zeit ab: Ist der Wert kleiner als 10 s, endet der Befehl dann `unconfirmed` mit `timeout`, auch wenn noch nichts gesendet war, und das Plugin sendet danach nichts mehr.
- **Abschalten hält nichts an, was das Plugin schon ausführt.** Schaltet man die Steuerung ab oder zieht eine Freigabe zurück, während ein Schreibvorgang des Shelly-Plugins läuft oder auf die Verbindung wartet, kann er noch ankommen, beim Shelly höchstens 10 s lang. Danach wird nichts mehr gesendet.
- **Offene Punkte bis zum Feldtest.** Die Herstellerdokumentation sagt nicht alles ausdrücklich, und es wurde noch kein echtes Gerät beschrieben. Dass der Parameter `timer` (Generation 1) im Gerät abläuft und das Relais nach 1 s auch ohne die Plattform zurückschaltet, ist wahrscheinlich, steht aber nicht ausdrücklich in der Dokumentation. `go=open`, `close` und `stop` an einem nicht kalibrierten Rollladen der Generation 1 sind nur abgeleitet. Wie `timer` bzw. `toggle_after` mit den Geräteeinstellungen `auto_off` und `auto_on` zusammenspielen, ist nicht beschrieben. Diese drei Punkte gelten als **offen**, bis der Feldtest (nur mit ausdrücklicher Freigabe je Gerät) sie klärt.

Ein **Knopf** (Typ `button`, nur Sollwert 1) hat keinen Zustand: Schreibt das Plugin ohne Fehler, gilt der Befehl als `confirmed`. Das heißt nur, dass das Gerät ihn angenommen hat.

Befehle mit unbekanntem Ausgang (nach einem Absturz mitten im Senden) werden nie wiederholt. Der Abgleich liest den Wert, den das Gerät nach dem Start meldet, und markiert den Befehl als abgeglichen (`reconciled`, Ereignis `reconciled_match` bei Übereinstimmung innerhalb der Toleranz, sonst `reconciled_differs`); sein Zustand bleibt `unknown`, weil nicht belegbar ist, dass der Wert vom Befehl stammt. Ein Knopf hat keinen Wert zum Vergleichen: Er wird beim nächsten Abgleichlauf mit `not_checkable` abgeschlossen, auch bei ausgeschalteter Steuerung. Abgeglichene Zeilen werden wie abgeschlossene Befehle nach `keep_days` gelöscht. Alle anderen Befehle bleiben offen, solange ihr Schreibpunkt gesperrt ist (auch durch Hauptschalter oder fehlende Freigabe) oder die Entität keinen gültigen Wert hat.

Werte außerhalb der Grenzen sind Konfigurationsfehler; es wird nichts still korrigiert. Das Protokoll liegt in der eigenen Datei `commands.db` im Datenverzeichnis und wird nur angehängt: Datenbankauslöser verbieten das Ändern und Löschen abgeschlossener Befehle (Ausnahmen sind die beiden Übergänge der Wiederherstellung beim Start und das Aufräumen alter Zeilen). Jede Stunde werden abgeschlossene Befehle gelöscht, die älter als `keep_days` sind (höchstens 500 je Lauf); offene Befehle und solche mit unbekanntem Ausgang bleiben.

### Befehle über die API

Ein angemeldeter `operator` Befehle über `POST /api/v1/commands` ab (Beschreibung im Status-API-Dokument). Ein Befehl braucht alle vier Schutzebenen (siehe oben). Ein Token mit der Rolle `viewer` kann Befehle nur lesen; ein Befehl von dort wird schon vom Zugriffsschutz mit 403 `role_forbidden` abgewiesen, und der Befehlskern prüft die Rolle noch einmal. Ohne angelegten Benutzer ist die API auf Loopback offen, aber `POST /commands` antwortet 401: Befehle gibt es nur mit Anmeldung (Einrichtung siehe „Anmeldung und Benutzer“). Im Protokoll steht bei API-Befehlen in der Spalte `actor` die Kennung des Tokens; `commands.db` wird beim Öffnen bei Bedarf auf den aktuellen Aufbau gebracht.

Beispiel (Sollwert 40 für eine Entität, mit Wartezeit bis zum Endzustand):

```
curl -s -X POST "http://127.0.0.1:8470/api/v1/commands?wait=10" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"entity_id": "number.beispiel_ladegrenze", "setpoint": "40", "key": "abend-1"}'
```

Mit `GET /api/v1/system/ports` und `POST /api/v1/system/listen` lassen sich serielle Schnittstellen auflisten und passiv abhören, wie mit `--list-ports` und `--listen`; ein Anschluss, den eine Ressource nutzt, wird abgelehnt. Der Verbindungstest einer Instanz (`--probe`) ist über die API noch nicht möglich.

### Wenn `commands.db` nicht geöffnet werden kann

Der Befehlskern ist dann aus (Warnung im Log, `commands.available` ist `false`); Messen, Aufzeichnen und Lesen laufen weiter. Wie bei `closings.db` ersetzt die Plattform die Datei **nicht** durch eine leere und verschiebt sie nicht: Sie bleibt liegen, bis der Administrator handelt (aus einer Sicherung zurückspielen oder die Datei beiseite legen). Die Datei wird mit gesichert (siehe „Sicherung und Wiederherstellung“); beim Zurückspielen einer älteren Sicherung ohne diese Datei wird eine vorhandene beiseite gelegt, und es beginnt ein leeres Protokoll.

## Sicherung und Wiederherstellung

Die Anleitung für Anwender steht in [Sicherung und Wiederherstellung](sicherung.md); dieser Abschnitt beschreibt die Einzelheiten.

Eine Sicherung ist **eine verschlüsselte Datei** `confluxius-backup-<JJJJMMTT>T<HHMMSS>Z.cfxbackup` (Zeit in UTC; entsteht in derselben Sekunde eine zweite, endet ihr Name auf `-2`). Sie entsteht im laufenden Betrieb: Die Datenbanken werden mit der Online-Sicherung von SQLite über eine eigene, lesende Verbindung kopiert und geprüft (`integrity_check`), die Aufzeichnung wird nicht angehalten. Enthalten sind

- `confluxius.db` (Verlauf, Statistik, Metadaten), `closings.db` (Tagesabschlüsse), `series.db` (Reihen), `commands.db` (Befehlsprotokoll), `config.db` (Konfigurationsversionen), `auth.db` (Benutzer),
- `config-backup/` (die Notfallkopien der Konfigurationsversionen), `confluxius.yaml` und **`secrets.yaml`**,
- `device-profiles/` (die Profildateien der Geräte, auch die beiseitegelegten),
- `manifest.json` (Format, Zeitpunkt, Plattformversion, je Datei Größe, SHA-256 und Schemaversion, dazu die nicht enthaltenen und die beschädigten Dateien).

Während der Sicherung liegen die Kopien kurz in einem Arbeitsordner `backup-work-*` im Datenverzeichnis; dort und im Ziel muss genug Platz frei sein (grob das Doppelte beziehungsweise Einfache der Datenbankgröße), sonst scheitert der Lauf mit `no_space`. Eine abgebrochene Sicherung hinterlässt nie eine Datei mit gültigem Namen.

### Passwort

Die Datei öffnet sich mit dem Passwort des **ersten Bedieners**, das ist der älteste aktive Benutzer mit der Rolle `operator`. confluxius speichert dieses Passwort nicht: Auf dem Gerät liegt ein eigener Sicherungsschlüssel, der damit verschlossen ist. Er entsteht, sobald der erste Bediener sich einmal anmeldet, sein Passwort ändert oder eingerichtet wird; bis dahin wird nicht gesichert (Zustand `waiting_for_password`). Das gilt auch nach einem Update einer bestehenden Anlage.

- Jede Datei behält das Passwort ihrer Zeit. Nach einem Passwortwechsel (oder wenn ein anderer Benutzer erster Bediener wird) gilt das neue Passwort erst für Dateien, die danach entstehen.
- **Ist das Passwort vergessen, sind die Dateien nicht lesbar.** Es gibt keinen zweiten Weg. Auf dem Gerät selbst, das die Datei angelegt hat, braucht `restore` kein Passwort, solange sein Schlüssel noch derselbe ist.
- Unverschlüsselt lesbar sind nur die Kopfdaten der Datei (Zeitpunkt, Plattformversion, Angaben zum Verschließen des Schlüssels), keine Inhalte.
- Wer Datei und Passwort hat, hat auch die Zugangsdaten aus `secrets.yaml`.

### Zeitgesteuert

Die Sicherung ist ab Werk eingeschaltet. Die Einstellungen ändern Sie auf der Seite „Sicherung“ der Weboberfläche oder in `confluxius.yaml`:

```yaml
storage:
  backup:
    enabled: true      # Vorgabe
    target: ""         # leer: der Standardordner
    time: "03:30"      # Ortszeit
    keep: 7            # Tage (1 bis 365)
```

Steht der Abschnitt `storage` in `confluxius.yaml`, gehört er der Datei; die Oberfläche zeigt die Werte dann nur an. Änderungen wirken nach einem Neustart.

| System | Standardordner | wird angelegt von |
| --- | --- | --- |
| Linux als Dienst | `/var/backups/confluxius` | `install.sh` (nicht von der Plattform) |
| Aus den Quellen, Windows | neben dem Datenverzeichnis, mit dem Zusatz `-backups` (`data-backups`) | der Plattform |

Die Umgebungsvariable `CONFLUXIUS_BACKUP_DIR` legt einen anderen Standardordner fest. Ein eigener Ordner unter `target` muss außerhalb des Datenverzeichnisses liegen und **vorhanden** sein (ein nicht eingehängter USB-Stick wird nicht stillschweigend zu einem Verzeichnis auf der Systemplatte); unter Linux muss das Dienstkonto darin schreiben dürfen. Liegt der Ordner auf demselben Datenträger wie die Daten, warnt die Plattform beim Start und auf der Seite: Eine Sicherung auf demselben Gerät schützt nicht vor dem Verlust des Geräts. Laden Sie dann gelegentlich eine Datei herunter oder legen Sie `target` auf einen anderen Datenträger.

Gesichert wird einmal am Tag zur eingestellten Ortszeit. Gibt es kurz nach dem Start keine Datei aus den letzten 24 Stunden, wird nachgeholt; gibt es noch gar keine, entsteht die erste, sobald der Schlüssel da ist. Beim Anhalten der Plattform bricht eine laufende Sicherung ab, sobald der gerade laufende Kopier- oder Prüfschritt einer Datenbank endet; bei großen Datenbanken kann das länger dauern, als der Dienst warten darf (`TimeoutStopSec`). Reste eines so beendeten Laufs entfernt ein späterer Start oder Lauf, sobald sie eine Stunde alt sind.

`keep` zählt **Tage**: Von jedem der neuesten `keep` Tage mit einer Sicherung bleibt die neueste Datei, die übrigen werden nach einem gelungenen Lauf entfernt. Die gerade entstandene Datei wird nie entfernt, und Dateien, deren Zeitstempel mehr als einen Tag in der Zukunft liegt (falsch gehende Uhr), bleiben liegen. Entfernt werden nur Dateien mit dem Namensmuster der Sicherung; deshalb braucht jedes Gerät seinen eigenen Ordner. Verzeichnis-Sicherungen aus früheren Fassungen bleiben unangetastet.

Weitere Einstellungen: `pages` (Vorgabe 0: jede Datenbank in einem Schritt) und `pause_ms` (Vorgabe 20, nur bei `pages` über 0). Ein Kopieren in Abschnitten beginnt von vorn, sobald die Plattform dazwischen schreibt, und kann bei großen Datenbanken sehr lange dauern. `include_secrets` hat keine Wirkung mehr (`secrets.yaml` ist immer enthalten); steht es in der Konfiguration, sagt das eine Warnung im Log.

Fehler stehen als `backup failed: <Art>` im Log (je Art einmal); `GET /api/v1/health` zeigt unter `backup` den Zustand (nie den Pfad). Eine beschädigte Datenbank führt zu einer Sicherung ohne sie, `last_error: source_damaged` und einer Logzeile mit dem Dateinamen.

### Von Hand

In der Weboberfläche: „Jetzt sichern“ auf der Seite „Sicherung“. Auf der Kommandozeile:

```
confluxius backup /mnt/usb/confluxius
```

Das Ziel muss außerhalb des Datenverzeichnisses liegen; ein fehlendes wird hier angelegt. Der Befehl benutzt den Sicherungsschlüssel des Geräts (ohne ihn: `error: no_key`). Die Ausgabe ist JSON (`path`, `size`, `damaged`, `seconds`); bei einem Fehler steht `error: <Stichwort> …` auf stderr und der Ausgangscode ist 1, auch wenn eine Sicherung ohne eine beschädigte Datenbank geschrieben wurde. Die Option `--include-secrets` gibt es noch, sie hat keine Wirkung.

**Unter Linux als Dienst** rufen Sie den Befehl als Dienstkonto auf, nicht als `root`; sonst gehören die Dateien `root`, und die Plattform kann sie weder herunterladen lassen (`backup_unreadable`) noch aufräumen:

```
sudo -u confluxius CONFLUXIUS_CONFIG_DIR=/etc/confluxius CONFLUXIUS_DATA_DIR=/var/lib/confluxius   /opt/confluxius/venv/bin/confluxius backup /var/backups/confluxius
```

### Wiederherstellen

Auf einem Gerät **ohne Benutzer** geht das auch in der Ersteinrichtung der Oberfläche, nur vom Gerät selbst aus (ohne Bildschirm: `ssh -L 8470:127.0.0.1:8470 <benutzer>@<gerät>`) und mit dem Einmalcode. Die Datei wird dabei hochgeladen und im Ordner `<Datenverzeichnis>/restore-pending/` (nur für das Dienstkonto) geprüft und vorgemerkt; bis zum Neustart liegen die ausgepackten Daten dort unverschlüsselt, das Passwort wird nicht gespeichert. Eingespielt wird beim nächsten Start, bevor die Konfiguration gelesen und eine Datenbank geöffnet wird, und immer samt `confluxius.yaml` und `secrets.yaml`. Gelingt das nicht, wird der alte Stand zurückgeholt, auch nach einem Stromausfall mitten im Einspielen; das Log nennt `restore failed: <Grund>`. Ein nicht bestätigter Vormerkstand wird beim nächsten Start gelöscht.

Auf der Kommandozeile: Stoppen Sie die Plattform und rufen Sie auf (unter Linux als Dienst wie oben als Dienstkonto, mit denselben Umgebungsvariablen):

```
confluxius restore /pfad/confluxius-backup-20261122T033000Z.cfxbackup --with-config
```

Passt der Schlüssel des Geräts nicht zur Datei, fragt der Befehl nach dem Passwort der Sicherung; mit `--password-stdin` liest er es aus der ersten Zeile der Eingabe. Wurde das Passwort gebraucht, übernimmt das Gerät den Schlüssel der Datei.

- Ohne `--with-config` kommen nur die Daten zurück; `confluxius.yaml` und `secrets.yaml` bleiben, wie sie sind. Mit `--with-config` werden beide ersetzt. Konfigurations- und Datenverzeichnis dürfen auf verschiedenen Datenträgern liegen. Heißt Ihre Konfigurationsdatei anders (`--config /pfad/anlage.yaml`), geben Sie `--config` auch bei `backup` und `restore` an: Gesichert und zurückgespielt wird dann diese Datei.
- Die ganze Datei wird zuerst entpackt und geprüft (Vollständigkeit, nur die bekannten Namen, Prüfsummen, Integrität, Schemaversion). Eine veränderte oder abgeschnittene Datei (`damaged`), ein falsches Passwort (`password_wrong`), eine Sicherung aus einer **neueren** Plattformversion (`schema_too_new`) und eine noch laufende Plattform (`platform_running`) werden abgelehnt, bevor etwas angefasst wird.
- Der ganze Datenstand wird ersetzt. Die bisherigen Datenbanken (samt `-wal`/`-shm`, auch solche, die in der Sicherung fehlen) und `config-backup/` werden nach `<Datenverzeichnis>/before-restore-<Zeit>/` verschoben, nicht gelöscht; scheitert das Einspielen, kommen sie zurück. Die Profildateien der Geräte (`device-profiles/` im Konfigurationsverzeichnis) kommen auch ohne `--with-config` zurück, weil sie zu den Geräten gehören; die vorhandenen werden ebenso beiseitegelegt. Enthält eine Sicherung keine, bleiben die vorhandenen, wie sie sind.
- Alle Anmeldungen der Browser werden beendet. Zugänge für andere Programme gelten weiter, im Stand der Sicherung; auch Benutzer und Passwörter sind die von damals.
- Meldet der Befehl `sessions_not_revoked` oder `key_not_restored`, sind die Daten eingespielt: Ändern Sie im ersten Fall die Passwörter, melden Sie sich im zweiten einmal als erster Bediener an.

Verzeichnis-Sicherungen aus früheren Fassungen (`confluxius-backup-<Zeit>/` mit `manifest.json`) lassen sich weiterhin einspielen, indem man das Verzeichnis angibt; dabei werden keine Anmeldungen beendet.

**Eine Sicherung bringt Freigaben mit.** Mit den Konfigurationsversionen kommen Hauptschalter und Ausgangsfreigaben auf dem Stand der Sicherung zurück, auch solche, die seitdem entzogen oder ausgeschaltet wurden. Was in `confluxius.yaml` steht, kommt nur mit `--with-config` zurück; sonst gilt die vorhandene Datei. Nach einem gelungenen `restore` steht deshalb auf stderr eine Zeile, die mit `note:` beginnt; stdout bleibt reines JSON. Soll nach dem Zurückspielen nichts geschaltet werden können, prüfen Sie nach dem Start sofort `GET /api/v1/control` und `GET /api/v1/outputs` und schalten Sie die Steuerung gegebenenfalls aus. Auf einem zweiten Gerät bedenken Sie, dass es dieselben Geräte schalten kann.

### Schnittstelle

| Aufruf | Rolle | Zweck |
| --- | --- | --- |
| `GET /api/v1/backups` | `viewer` | Zustand, vorhandene Dateien, Einstellungen |
| `POST /api/v1/backups` | `operator` | jetzt sichern |
| `PUT /api/v1/backups/settings` | `operator` | Einstellungen ändern |
| `GET /api/v1/backups/{name}` | `operator` | eine Datei herunterladen |

Einzelheiten: [Status-API](../api/status-api-v1.md).

## Updates

Die Plattform fragt einmal am Tag bei GitHub nach der neuesten Fassung (erstmals eine Minute nach dem Start; scheitert die Anfrage, nach einer Stunde erneut) und zeigt auf der Übersicht einen Hinweis, wenn sie neuer ist als die laufende, sonst eine Zeile mit dem Zeitpunkt der letzten erfolgreichen Prüfung. Der Hinweis installiert nichts; eingespielt wird mit `sudo confluxius-update` ([Installation](installation.md#linux-zum-beispiel-raspberry-pi)). Die Anfrage trägt nur die Programmversion im `User-Agent`. Der Stand ist auch unter `GET /api/v1/system/update` (Rolle `viewer`) abrufbar.

```yaml
updates:
  check: true                  # false: keine tägliche Anfrage, kein Hinweis
  repository: confluxius/core  # GitHub-Projekt, Form Betreiber/Name
```

- `check` (Vorgabe `true`): Mit `false` schaltet sich die tägliche Anfrage ab.
- `repository` (Vorgabe `confluxius/core`): das GitHub-Projekt, bei dem der **tägliche Hinweis** nachsieht. Es gilt **nicht** für `confluxius-update`: Der Befehl nimmt das Projekt nur aus seinem Schalter `--repository` oder den eingebauten Vorgabewert, weil er als root läuft und die Konfigurationsdatei für den Dienst und die Bediener der Oberfläche beschreibbar ist. Ein Fork lässt sich so für den Hinweis eintragen, zum Einspielen aber nur mit `--repository` ausdrücklich angeben.

Ein Fehler der Anfrage (kein Netz, GitHub nicht erreichbar) lässt die Plattform unberührt; es gibt dann keinen Hinweis.

## Konfigurationsversionen

Die Konfiguration kann außer in `confluxius.yaml` auch in **Konfigurationsversionen** stehen. Die Weboberfläche bearbeitet sie; hier steht, wie sie gespeichert werden und wie die Plattform damit startet. Jede Version hat eine fortlaufende Nummer (Revision), die nie wiederverwendet wird. Eine Version ist ein Entwurf, die aktive Version oder abgelöst. Aufbewahrt werden die aktive Version und je die 20 neuesten abgelösten Versionen und Entwürfe.

### Dateien

- `config.db` im Datenverzeichnis (mit `config.db-wal` und `config.db-shm`): eine eigene kleine SQLite-Datenbank nur für die Versionen, getrennt von `confluxius.db`. Eine beschädigte `confluxius.db` berührt die Konfiguration nicht.
- `config-backup/` im Datenverzeichnis: Nach jeder Aktivierung schreibt die Plattform eine JSON-Kopie der aktiven Version (`rev-000003.json` usw.), die 20 neuesten bleiben.

Beide gehören in jede Sicherung; die eingebaute nimmt sie mit. Keine der Dateien wird von Hand bearbeitet: Die Kopien sind eine Rückfallebene für den Start, keine Eingabe.

### Start

Die Plattform startet mit `confluxius.yaml` **und** der aktiven Version. Integrationen beider Quellen werden über ihre `id` zusammengeführt; jeder andere Abschnitt (zum Beispiel `resources` oder `location`) kommt aus genau einer Quelle. Steht dieselbe `id` in beiden Quellen, ist das ein Fehler (`id_in_yaml_and_version`): Die Plattform startet im Diagnosemodus, der Befund nennt die Version und die Zeile in der YAML-Datei. Die Version bleibt aktiv; abhelfen lässt sich, indem man den Eintrag aus der YAML-Datei entfernt. Ohne `config.db` und ohne Kopie startet die Plattform wie bisher nur mit der YAML-Datei; dabei wird keine Datei angelegt, bevor die Datenbank geöffnet wird.

Geheimnisse stehen in einer Version nur als Verweis `{"$secret": "<name>"}` auf einen Eintrag in `secrets.yaml`, nie im Klartext.

Eine Aktivierung wirkt erst beim nächsten Start. Bis dahin meldet die Status-API `restart_required: true` (siehe `docs/api/status-api-v1.md`).

### Rückfall auf die Kopie

- Fehlt `config.db`, ist sie nicht lesbar oder leer (ohne Schema oder ohne jede Version, etwa nach einem Stromausfall auf 0 Byte gekürzt), startet die Plattform mit der neuesten lesbaren Kopie aus `config-backup/` und meldet `config_versions_from_backup`. Eine beschädigte `config.db` wird beim Öffnen beiseitegelegt (`config.db.damaged-<Zeit>`, wie bei `confluxius.db`), die neue Datenbank erhält die Version aus der Kopie mit ihrer Revision (`config_versions_restored`). Ältere Versionen und Entwürfe sind dann verloren.
- Gibt es keine lesbare Kopie, startet die Plattform nur mit der YAML-Datei und meldet `config_versions_lost` (Fehler).
- Eine lesbare `config.db` mit Versionen, aber ohne aktive, gilt als „keine Version“; die Kopien werden dann nicht verwendet.
- Lässt sich die Kopie nach einer Aktivierung nicht schreiben, bleibt die Aktivierung gültig und die Plattform meldet `config_backup_failed` (Warnung).
- Lässt sich `config.db` beim Start gar nicht öffnen (zum Beispiel zu neues Schema oder fehlende Rechte), läuft die Plattform mit dem Geladenen weiter, Versionen sind dann nicht verfügbar; das ist kein Grund für den Diagnosemodus.

`--check-config` prüft dieselbe Zusammenführung und nennt in der ersten Zeile die geprüfte Version, zum Beispiel `version 3 active` oder `version 3 from backup`. `--sun`, `--list-ports` und `--listen` lesen ebenfalls die aktive Version.

## Messwerte

Die Plattform schreibt alle fünf Sekunden `metrics.json` ins Datenverzeichnis: Betriebsart, Laufzeit und Verzögerung der Ereignisschleife (p99 und Maximum in Millisekunden).

Sobald die Datenbank geöffnet ist, enthält `metrics.json` außerdem `db_bytes` (Summe der Größen der drei Datenbankdateien) und `db_failed_writes` (Zahl der gescheiterten Schreibarbeiten; im Normalbetrieb 0, ein Anstieg verlangt einen Blick ins Log). Das Schließen der Datenbank beim Stoppen ist durch die Stoppfrist begrenzt: Endet der Datenbank-Thread nicht rechtzeitig, steht ein Fehler im Log und die Plattform beendet sich trotzdem.

Mit Kommunikationsressourcen kommen `bus_transactions` und `resources` hinzu (siehe „Ressourcen und Verbindungen“).

## Plugins

Plugins erweitern die Plattform um Protokolle, Geräte, Dienste und Exporte. Ab Werk ist **keine Instanz konfiguriert**; es läuft nur, was unter `integrations` steht. Im Diagnosemodus laufen nie Plugins. Wie ein Plugin aufgebaut ist, steht im Plugin-Entwicklerhandbuch (`docs/plugin-entwickler/handbuch.md`).

Beim Start findet die Plattform die Plugins, prüft ihr Manifest (ohne Plugin-Code auszuführen) und lädt nur die angenommenen. Jede Ablehnung steht mit Plugin, Grund und Hinweis im Log. Änderungen an Plugins wirken nach einem Neustart der Plattform.

### Abschnitt `plugins`

```yaml
plugins:
  setup_timeout_seconds: 30     # 1 bis 600
  stop_timeout_seconds: 10      # 1 bis 120
  retry_initial_seconds: 5      # 1 bis 3600
  retry_max_seconds: 300        # 1 bis 86400
  retry_attempts: 5             # 1 bis 100
  stable_seconds: 600           # 1 bis 86400
  allow_unverified_profiles: false
  search_paths: []
```

- `setup_timeout_seconds` (Vorgabe 30): Frist für das Einrichten einer Instanz; bei Geräteintegrationen gehört die Erkennung des Geräts dazu.
- `stop_timeout_seconds` (Vorgabe 10): Frist für das Stoppen einer Instanz. Sie wird zusätzlich durch die gemeinsame Stoppfrist `lifecycle.stop_timeout_seconds` begrenzt. Hängt ein Plugin beim Stoppen, bekommt es nach der Frist noch 1 Sekunde zum Beenden und wird dann aufgegeben (Fehler im Log); die Plattform beendet sich trotzdem rechtzeitig. Damit hängende Plugins nicht die ganze Stoppzeit aufbrauchen, endet die Frist für alle Plugins früher als die gemeinsame Stoppfrist: Davon bleiben `min(5 s, ein Viertel von lifecycle.stop_timeout_seconds)` für Speichern der Zustände und Schließen der Datenbank reserviert.
- `retry_initial_seconds` (Vorgabe 5), `retry_max_seconds` (Vorgabe 300): Pause vor dem ersten Wiederholungsversuch; sie verdoppelt sich bei jedem weiteren Versuch bis zur Obergrenze.
- `retry_attempts` (Vorgabe 5): Nach so vielen gescheiterten Versuchen bleibt die Instanz im Zustand `failed`, bis die Plattform neu gestartet wird. Als gescheiterter Versuch zählen eine Zeitüberschreitung, eine Ausnahme beim Einrichten (auch im Konstruktor des Plugins) und ein Absturz oder vorzeitiges Ende im Betrieb.
- `stable_seconds` (Vorgabe 600): Läuft eine Instanz so lange ohne Fehler, beginnt die Zählung der Versuche neu.
- `allow_unverified_profiles` (Vorgabe `false`): **Expertenschalter.** Geräteprofile mit dem Prüfstatus `unverified` werden immer geladen und sind nie schreibbar. Ein Gerät mit einem solchen Profil liest aber erst, wenn es einen Abschnitt `profile_check` trägt: die Bestätigung, die der Assistent beim Einrichten ausstellt, nachdem Sie einen Wert mit dem Display oder der App des Geräts verglichen haben. Ohne sie bleibt die Instanz im Zustand `failed` mit dem Hinweis `profile_unconfirmed`. Gelesen wird nach der Profildatei des Geräts (`device-profiles/`, siehe [Profil eines Geräts anpassen](geraet-einrichten.md#profil-eines-geräts-anpassen)); ein Update ändert sie nicht, und ein von Ihnen geändertes Profil liest ohne Bestätigung. Mit `true` entfällt diese Pflicht für alle ungeprüften Profile; Schreiben bleibt trotzdem gesperrt.
- `profile_check` (im Eintrag unter `integrations`): die Bestätigung eines ungeprüften Profils an diesem Gerät mit `profile`, `variant`, `content_hash`, `confirmed_at`, `compared` (die verglichenen Werte) und freiwillig `model`, `firmware`. Gerät aus der Oberfläche: wird gespeichert. Gerät aus YAML: Der Assistent gibt nach der Bestätigung den fertigen Abschnitt zum Einfügen aus.
- `search_paths` (Vorgabe leer): **Entwickleroption.** Zusätzliche Verzeichnisse, in denen nach Plugins gesucht wird. Relative Pfade gelten relativ zum Konfigurationsverzeichnis. Für den Normalbetrieb nicht nötig; sie dient Plugin-Entwicklern und den Beispielplugins aus `examples/plugins`.

### Abschnitt `integrations`

Jeder Eintrag legt eine Instanz eines Plugins an:

```yaml
integrations:
  - id: wetter_garten          # eigene Kennung der Instanz, eindeutig
    plugin: example_service    # Kennung des Plugins
    enabled: true              # Vorgabe true
    settings:
      interval_seconds: 60
      token: !secret wetter_token
```

- `id`: Kleinbuchstaben, Ziffern und Unterstrich, beginnt mit einem Buchstaben, höchstens 64 Zeichen. Jede Kennung darf nur einmal vorkommen. Die Kennung der Instanz lässt sich ändern, ohne dass Geräte ihre Historie verlieren: Die internen Kennungen von Geräten und Entitäten hängen von der Kennung des Plugins ab, nicht von der Instanz.
- `plugin`: Kennung eines Plugins, das die Plattform gefunden und angenommen hat.
- `enabled`: Mit `false` bleibt der Eintrag stehen, die Instanz startet aber nicht (Zustand `stopped`).
- `profile` und `variant` (Vorgabe leer): Geräteprofil und Anschlussweg (Variante) dieser Instanz, nur für Geräteplugins mit Profilen. `profile` ist der Schlüssel eines Profils des Plugins (der Dateiname ohne `.yaml`); `variant` nennt eine Variante des Profils. Hat das Profil genau eine Variante, darf `variant` fehlen; bei mehreren ist die Angabe Pflicht. Die Plattform prüft beim Start, ob Profil und Variante existieren und ob der Adapter der Ressource die Adressierung der Variante lesen kann. Ein Fehler (`profile_unknown`, `variant_unknown`, `variant_needs_reader`, `profile_without_variant`) setzt nur diese Instanz auf `config_invalid`; die übrigen laufen. `confluxius --check-config` kennt diese vier Codes nicht, weil es keine Plugins lädt; sie erscheinen erst beim Start im Log.
- `connection`: Anschluss an eine Ressource, nur für Plugins, die mit einem Gerät über einen Bus sprechen; siehe „Ressourcen und Verbindungen“.
- `settings`: Einstellungen des Plugins. Welche es gibt, steht im Schema des Plugins; Zugangsdaten gehören wie überall in `secrets.yaml` und werden mit `!secret name` eingebunden.

Fehlerhafte Einstellungen einer Instanz betreffen nur diese: Sie geht in den Zustand `config_invalid`, im Log steht Datei, Zeile und Pfad der Einstellung; die Plattform bleibt im Normalmodus. Die Einstellungen der Instanzen werden erst beim Start gegen das Schema des Plugins geprüft; `confluxius --check-config` prüft die Form der Abschnitte `plugins` und `integrations`.

Der Abschnitt `scheduler` hat bisher eine Einstellung: `default_interval_seconds` (Vorgabe 30, 1 bis 86400) ist das Abfrageintervall einer Lesegruppe, die im Profil oder Plugin kein eigenes nennt.

### Standort und Zeitzone (`location`)

Der Abschnitt `location` legt fest, wo die Anlage steht. Die Plattform berechnet daraus Sonnenaufgang und Sonnenuntergang. Auf diesen Zeiten bauen auch die Zeitpläne auf.

```yaml
location:
  latitude: 52.52        # Breite in Grad, -90 bis 90, Norden positiv
  longitude: 13.405      # Länge in Grad, -180 bis 180, Osten positiv
  elevation: 35          # Höhe über dem Meer in Metern, -500 bis 9000 (Vorgabe 0)
  timezone: Europe/Berlin
```

- `latitude` und `longitude` gehören zusammen: Nur eine der beiden Angaben ergibt `location_incomplete`.
- `timezone` ist ein IANA-Name aus Region und Ort (`Europe/Berlin`, nicht nur `Europe`). Ein unbekannter Name ergibt `timezone_unknown`. Die Zeitzonen kommen aus dem Paket `tzdata`, nicht vom Betriebssystem; unter Windows und Linux gelten dieselben Regeln.
- Ohne Standort läuft die Plattform wie bisher; er ist nur nötig, wo er gebraucht wird (siehe `availability`).

**Definition von Auf- und Untergang.** Gerechnet wird nach dem Verfahren der NOAA. Die Sonne gilt als aufgegangen, wenn ihr Mittelpunkt 0,833 Grad unter dem geometrischen Horizont steht (Sonnenradius plus mittlere Strahlenbrechung). Bei `elevation` über 0 liegt der Horizont tiefer; die Grenze sinkt zusätzlich um `2,076 * Wurzel(Höhe in m) / 60` Grad. In der Polarnacht und am Polartag gibt es weder Aufgang noch Untergang; dann ist es durchgehend dunkel beziehungsweise hell.

**Sonnenzeiten ansehen.** `confluxius --sun` gibt die Zeiten des heutigen Tages als JSON in Ortszeit aus (`date`, `timezone`, `sunrise`, `sunset`, `polar`) und endet mit 0. Ohne vollständigen Standort oder mit einer fehlerhaften Konfiguration steht der Text des Problems auf der Ausgabe und der Exit-Code ist 1.

### Nachts erwartet offline (`availability`)

Manche Geräte, etwa Wechselrichter, schalten sich nachts ab. Ihr Schweigen ist dann kein Fehler. Eine Integration sagt das mit `availability`:

```yaml
integrations:
  - id: wechselrichter_1
    plugin: ...
    availability:
      offline_at_night: true
      after_sunset_minutes: 30     # dunkel ab 30 min nach Sonnenuntergang (-240 bis 240, Vorgabe 0)
      before_sunrise_minutes: -30  # dunkel bis 30 min nach Sonnenaufgang (-240 bis 240, Vorgabe 0)
    connection: {resource: bus1, address: 1}
```

Zwischen diesen Zeiten gelten Lesefehler des Geräts als erwartet: Sie zählen nicht als Fehler (eigener Zähler `expected_offline_failures` in der Diagnose und in `metrics.json`), das Gerät steht auf `expected_offline`, und die Wiederholung wird nicht abgebrochen, sondern verlangsamt wie sonst auch. Endet die Nacht, wird die Sperre aufgehoben und der Fehlerzähler beginnt von vorn: Das nächste planmäßige Lesen wird nicht mehr durch die in der Nacht gewachsene Wartezeit verzögert, und ein Gerät, das auch morgens noch schweigt, gilt erst nach der üblichen Zahl aufeinanderfolgender Fehler als `offline`. Die Kennung (Modell und Firmware) wird in der Nacht nicht gelesen; ein fälliges Lesen holt die Plattform kurz nach dem Ende der Nacht nach. Dunkel ist es ab Sonnenuntergang plus `after_sunset_minutes` bis Sonnenaufgang minus `before_sunrise_minutes`: Positive Werte verkürzen die Nacht, negative verlängern sie. Für Wechselrichter passt etwa `before_sunrise_minutes: -30`: Die Nacht dauert dann bis 30 Minuten nach Sonnenaufgang, weil PV-Wechselrichter erst einige Minuten nach Sonnenaufgang antworten.

`offline_at_night: true` verlangt `latitude`, `longitude` und `timezone` unter `location`; sonst meldet die Prüfung `requires_location` am Eintrag. Die Codes `location_incomplete`, `timezone_unknown` und `requires_location` erscheinen beim Start der Plattform. `confluxius --check-config` führt die Prüfungen zwischen Abschnitten (Stufe 2) nicht aus und meldet sie daher nicht.

**Nachttakt.** Wer nachts schweigt, wird nachts seltener gefragt: `night_interval_seconds` unter `availability` (Vorgabe 300, 60 bis 3600, `0` = nachts gar nicht) ist der kürzeste Abstand der Intervall-Läufe in der Nacht. Antwortet das Gerät nachts doch, gilt wieder der Tagestakt, bis eine Zeitüberschreitung (`response_timeout`) oder eine Sperre (`device_blocked`) es zurück in den Nachttakt schickt; andere Fehler ändern daran nichts. Zu Beginn der Nacht bleibt eine Gruppe wach, wenn ihr letzter Lauf eine Antwort brachte; sonst gilt sofort der Nachttakt. Feste Uhrzeiten und Sonnenzeitpläne laufen auch nachts wie geplant. Eine Gruppe, die ohnehin seltener als der Nachttakt läuft (etwa stündlich), bleibt dabei. Ob eine Gruppe nachts gerade wach ist oder schläft, zeigt die Diagnose unter `schedule.night` (`awake`, `asleep`; am Tag `null`).

### Zeitpläne (`schedules`)

Ohne Zeitplan liest eine Gruppe im Intervall ihres Plugins (`interval_seconds`) oder, wenn das Plugin keines nennt, im `scheduler.default_interval_seconds`. Mit `schedules` bestimmt die Integration selbst, wann gelesen wird: tagsüber, zu festen Uhrzeiten, bei Sonnenauf- oder -untergang oder abhängig vom Zustand einer anderen Entität. Eine Angabe „von – bis“ für Geräte, die nachts schweigen, ist dafür nicht nötig: Das erledigt `availability` mit dem Nachttakt.

Ein Zeitplan hat genau einen Auslöser und optional Bedingungen unter `when`. Alle Bedingungen eines Zeitplans müssen gelten (UND); von mehreren Zeitplänen genügt einer (ODER). Je Liste sind höchstens 16 Zeitpläne und je Zeitplan höchstens 16 Bedingungen erlaubt. Eine leere Liste (`schedules: []`) an einer Entität oder einem Gerät ist ein Fehler (`schedules_empty`); wer dort keinen eigenen Zeitplan will, lässt den Schlüssel weg.

| Auslöser | Bedeutung |
| --- | --- |
| `every` | Festes Intervall: Zahl in Sekunden oder Text mit `s`, `m`, `h` (`10`, `"10s"`, `"5m"`, `"1h"`); 1 s bis 86400 s. |
| `at` | Feste Ortszeit `"HH:MM"` oder eine Liste davon; `catch_up: true` holt einen beim Start versäumten Lauf des Tages einmal nach. |
| `sun` | `sunrise` oder `sunset`, dazu `offset_minutes` (-240 bis 240) und optional `fallback_at: "HH:MM"` für Tage ohne Auf- oder Untergang. |

| Bedingung | Bedeutung |
| --- | --- |
| `{window: {from: "08:00", to: "18:00"}}` | Zeitfenster in Ortszeit; Beginn gehört dazu, Ende nicht. Ende vor Beginn läuft über Mitternacht. |
| `{sun: up}` / `{sun: down}` | Sonne über bzw. unter dem Horizont; `after_sunrise_minutes` und `before_sunset_minutes` (-240 bis 240) verkürzen den Tag (positiv) oder verlängern ihn (negativ). |
| `{entity: <kennung>, is: <wert>}` | Der aktuelle Zustand der Entität ist gleich dem Wert; statt `is` auch `in: [...]`, `above: <zahl>`, `below: <zahl>`. Die Kennung ist die aus der Status-API (`<plugin>:<geräteschlüssel>:<punkt>`). |

Beispiel: ein Wechselrichter, der tagsüber alle 10 s gelesen wird, dessen Tagesertrag aber nur stündlich bei Sonne und einmal am Abend, und ein Wetterdienst, der nur tagsüber stündlich abgefragt wird:

```yaml
integrations:
  - id: wechselrichter_1
    plugin: ...
    availability: {offline_at_night: true, before_sunrise_minutes: -30}
    schedules:
      - every: 10s
    entities:
      energy_today:
        schedules:
          - every: 1h
            when: [{sun: up}]
          - at: "22:30"
    connection: {resource: bus1, address: 1}

  - id: wetter
    plugin: ...
    schedules:
      - every: 1h
        when: [{window: {from: "06:00", to: "21:00"}}]

  - id: heizstab
    plugin: ...
    schedules:
      - every: 30s
        when: [{entity: "beispiel_relais:relais1:switch", is: true}]
```

**Wo Zeitpläne stehen.** An der Integration (`schedules`), für einen Punkt auf jedem Gerät der Integration (`entities: {<punkt>: {schedules: [...]}}`), für ein Gerät (`devices: {<geräteschlüssel>: {schedules: [...]}}`) und für einen Punkt auf einem Gerät (`devices: {<geräteschlüssel>: {entities: {<punkt>: {schedules: [...]}}}}`). Schlüssel unter `entities` sind die Punktnamen des Profils, etwa `ac_power`.

**Welcher gilt.** Die erste vorhandene Angabe in dieser Reihenfolge gilt ganz, Angaben werden nicht gemischt:

1. Punkt am Gerät
2. Punkt an der Integration
3. Gerät
4. Integration
5. Intervall der Lesegruppe aus dem Plugin
6. `scheduler.default_interval_seconds`

Punkte mit demselben wirksamen Zeitplan werden zusammen gelesen; ein Punkt mit eigenem Zeitplan bekommt eine eigene Lesegruppe (Name `<gruppe>~<kennzeichen>`). Eine Gruppe, die das Plugin als zusammenhängend liest (`contiguous`), wird nie geteilt: Ein Zeitplan für einen ihrer Punkte ergibt beim Einplanen die Warnung `schedule_ignored_contiguous` und wird nicht angewandt. Unbekannte Punktnamen ergeben die Warnung `schedule_unknown_point`, Geräteschlüssel, die kein Gerät der Integration hat, `schedule_unknown_device` (Schlüssel werden als Text verglichen, `1` und `"1"` sind gleich). Zeitpläne für ein Gerät, das die Plattform nicht abfragt, weil es seine Werte selbst meldet (etwa ein Zähler mit Datenstrom), wirken nicht; das meldet `schedule_not_applicable`.

**Verhalten.**

- Intervalle laufen auf der monotonen Uhr; Zeitumstellung und Uhrsprünge ändern ihren Takt nicht. Wird eine Zeitbedingung wahr (etwa bei Sonnenaufgang), läuft die Gruppe sofort und von dort im Takt.
- Feste Uhrzeiten laufen in der doppelten Stunde der Zeitumstellung einmal, in der übersprungenen Stunde gleich nach dem Sprung. Eine Uhrzeit, die schon gelaufen ist, läuft nach einem Rücksprung der Uhr nicht noch einmal.
- Dauert ein Lauf länger als das Intervall, entfallen die versäumten Termine und werden als `skipped` gezählt; es läuft nie dieselbe Gruppe doppelt.
- Ist eine Entitätsbedingung zum Termin falsch, fällt der Lauf aus und zählt als `condition_skipped`. Ein Zustand mit einer anderen Qualität als `valid` (auch ein veralteter) erfüllt keine Bedingung. Hängt eine Gruppe von einem Wert ab, den sie selbst liest, warnt die Plattform mit `schedule_self_condition`. Hat fünf Minuten nach dem Start noch niemand einen Wert für die genannte Entität gemeldet, steht einmal `schedule_entity_unknown` im Log.
- Scheitert eine Lesegruppe nicht beim Lesen selbst, sondern beim Planen, Prüfen der Bedingungen oder Zählen (ein Programmfehler), bleibt sie bestehen: Im Log steht einmal je Fehlerart `read <instanz>/<gruppe>: scheduling failed: <Fehlertyp>`, und die Gruppe versucht es nach 60 Sekunden erneut.
- Zeitpläne mit `at` oder `window` brauchen `location.timezone`, Zeitpläne mit `sun` den vollständigen Standort. Die Zeitzone bestimmt der Anwender; die Plattform nimmt nie die Zeitzone des Systems. Fehlt die Angabe, meldet die Prüfung `requires_timezone` bzw. `requires_location`, und die Gruppe wird nicht gelesen.

**Zeitstatus.** Ein Raspberry Pi hat keine Uhr mit Batterie: Bis NTP die Zeit gestellt hat, kann sie weit falsch sein. Die Plattform wartet höchstens `scheduler.time_sync_grace_seconds` (Vorgabe 300, 0 bis 3600) darauf, dass das System die Uhr als synchron meldet. Bis dahin laufen Intervalle weiter; Zeitfenster und Sonnenbedingungen gelten als erfüllt, feste Uhrzeiten und Sonnenauslöser (`at`, `sun`) warten, die Nachtregel gilt nicht, und gelesene Werte tragen das Merkmal `time_uncertain`. Sprünge der Uhr um mehr als 2 s stehen im Log (`time jump of +3600 s`). `GET /api/v1/health` zeigt den Zustand unter `time`: `state` (`synchronized`, `waiting`, `grace_expired`) und `last_jump` (`at`, `seconds`).

**Lastmeldungen.** Für jede Ressource schätzt die Plattform, welchen Anteil der Zeit ihre Lesegruppen sie belegen (Dauer eines Laufs geteilt durch sein Intervall; nach den ersten Läufen mit der gemessenen Zeit auf dem Bus, ohne das Warten auf andere Gruppen). Über 80 % steht `bus_overbooked` im Log, dauert ein Lauf länger als sein Intervall `interval_shorter_than_run`; sinkt die Last unter 75 %, folgt `load ok`. Feste Uhrzeiten, Sonnenzeitpläne und der Nachttakt zählen dabei nicht, MQTT- und Stream-Ressourcen werden nicht geprüft. `GET /api/v1/health` zeigt unter `load` je Ressource `utilization` und `findings`.

**Diagnose.** `GET /api/v1/devices/{uid}/diagnostics` zeigt je Lesegruppe unter `schedule` den nächsten Lauf (`next_run`), den Zeitplan des letzten Laufs (`active_schedule`, nachts gegebenenfalls in der Nachtform), den Nachtzustand (`night`) und die wirksamen Zeitpläne (`schedules`) in der Form der Konfiguration. Unter `stats` stehen zusätzlich `condition_skipped` und für Werte, die ein Plugin selbst meldet, `rate_per_minute` (Meldungen je Minute im Mittel der letzten zehn Minuten).

### Schüco SGI einrichten

Die Schüco-Wechselrichter SGI 3502 hängen an einem RS485-Bus und werden über das Geräteplugin `schueco_inverter` mit dem Profil `sgi_3502` und dem Adapter `schueco` gelesen. Jeder Wechselrichter ist eine eigene Instanz mit seiner Adresse; mehrere Geräte teilen sich eine Ressource.

```yaml
location: {latitude: 50.11, longitude: 8.68, timezone: Europe/Berlin}   # Beispielort
resources:
  # RS485 am USB-Adapter; den stabilen Namen unter /dev/serial/by-id verwenden
  - {id: sgi_bus, kind: serial, device: /dev/serial/by-id/usb-..., adapter: schueco,
     baudrate: 9600, response_timeout_seconds: 1.0}
  # oder RS485 hinter einem Netzwerkadapter:
  # - {id: sgi_bus, kind: tcp, host: 192.0.2.10, port: 8899, serial_bus: true, adapter: schueco,
  #    baudrate: 9600, response_timeout_seconds: 1.0}
integrations:
  - id: sgi_1
    plugin: schueco_inverter
    profile: sgi_3502
    variant: serial              # tcp beim Netzwerkadapter
    settings: {interval_seconds: 10}
    availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30}
    connection: {resource: sgi_bus, address: 1}
  - id: sgi_2
    plugin: schueco_inverter
    profile: sgi_3502
    variant: serial
    settings: {interval_seconds: 10}
    availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30}
    connection: {resource: sgi_bus, address: 2}
```

- **Adresse:** am Gerät eingestellt, 1 bis 99, an jedem Gerät des Busses verschieden. Eine Adresse außerhalb dieses Bereichs scheitert beim Lesen mit `invalid_address`.
- **Netzwerkadapter:** Die `tcp`-Ressource braucht `serial_bus: true`. Dann gibt es genau eine Verbindung, und die Plattform hält die Pausen aus der Baudrate ein.
- **Antwortfrist:** Ein SGI antwortet nach etwa 0,12 s und ist nach etwa 0,25 s fertig. `response_timeout_seconds: 1.0` lässt Reserve und hält den Bus kurz frei, wenn ein Gerät schweigt.
- **Nacht:** Der SGI ist nachts stromlos und antwortet nicht. Mit `availability` und einem Standort gilt das als erwartet (siehe oben). Empfohlen sind `after_sunset_minutes: -30` und `before_sunrise_minutes: -30`: Die Nacht beginnt 30 Minuten vor Sonnenuntergang und endet 30 Minuten nach Sonnenaufgang. Im Feldtest (November, Abend regnerisch, Morgen neblig) antworteten die Geräte bis etwa 17 Minuten nach Sonnenuntergang und wieder ab etwa 24 Minuten vor Sonnenaufgang. Ein Gerät, das in der Nacht antwortet, wird weiter im normalen Takt gelesen; zu früh beginnende Nächte kosten deshalb nichts, zu spät beginnende würden an dunklen Tagen echte Fehler zählen.
- **Erste Antwort am Morgen:** Beim Anlauf meldet ein SGI einmal Spannungen 0 und als Tagesertrag manchmal noch den Wert des Vortags (im Feldtest an einem Morgen ja, am nächsten nicht). Der Wert wird unverändert übernommen; `energy_today` ist ein täglich zurückgesetzter Zähler (`total_resetting`), der nächste Wert 0 gilt als Rücksetzung.
- **Prüfen:** `confluxius --probe sgi_1` liest einmal und zeigt das Modell (`SG3502`) sowie alle Werte mit Rohfeld und Zwischenstufen.

### Lesen nach Profil

Eine Geräteintegration mit `profile` und `variant` liest die Plattform selbständig: Für jede Lesegruppe des Geräts läuft eine Aufgabe im festen Takt (das Intervall nennt das Plugin, oft als Einstellung `interval_seconds`; sonst gilt `scheduler.default_interval_seconds`). Die Werte erscheinen als Zustände (`GET /api/v1/states`). Ein Gerät ohne Profil oder ohne Lesegruppen wird nicht gelesen.

```yaml
integrations:
  - id: wechselrichter
    plugin: example_device
    profile: ex_1000          # Schlüssel des Profils (Dateiname ohne .yaml)
    variant: modbus           # Anschlussweg; bei genau einer Variante darf er fehlen
    settings: {serial: sn1, interval_seconds: 5}
    connection: {resource: bus1, address: 1}
```

Dauert ein Lauf länger als das Intervall, entfällt der nächste Takt und wird gezählt (`skipped`); ein Kommunikationsfehler beendet nur den laufenden Lauf, die nächste Abfrage kommt im Takt. Bleibt ein Gerät stumm, das nach seiner Nachtregel gerade offline sein darf (zum Beispiel ein Wechselrichter in der Nacht), zählt das nicht als Fehler und erzeugt keine Warnung: Zeitüberschreitungen (`response_timeout`) und Sperren (`device_blocked`) steigern dann `expected_offline_failures` statt `errors`; die Messwerte der Gruppe werden trotzdem `unavailable`. Die Kennzahlen je Gruppe (`runs`, `skipped`, `errors`, `expected_offline_failures`, `postprocess_errors`, `last_duration`, `last_error`) stehen in `metrics.json` im Abschnitt `scheduler` und im Diagnose-Endpunkt.

**Diagnose.** `GET /api/v1/devices/{uid}/diagnostics` (siehe Status-API, `docs/api/status-api-v1.md`) zeigt je Lesegruppe den letzten Lauf: Dauer, Fehlercode, Kennzahlen und je Punkt die Rohdaten, den Wert nach jeder Stufe der Aufbereitung und den Endwert samt Qualität. Damit lässt sich bei einem falschen Wert erkennen, in welcher Stufe er entsteht. Rohdaten und Zwischenwerte sind Gerätedaten und kommen nie in das Log, nur in diese Antwort. Die Antwort ist wie die übrige Status-API nur lokal erreichbar (siehe „Status-API“).

### Verbindung testen

`python -m confluxius [--config DATEI] --probe INSTANZ` liest eine Instanz genau einmal, als Verbindungstest nach dem Eintragen: Es lädt die Konfiguration und die Plugins, öffnet nur die Ressource dieser Instanz, liest jede Lesegruppe einmal und gibt das Ergebnis auf der Standardausgabe als JSON aus (`{"instance": ..., "items": [...]}`, je Gruppe im Format des Diagnose-Endpunkts mit Rohdaten, Zwischenwerten, Endwert und Qualität; `stats` zählt nur diesen einen Lauf). Gespeichert wird nichts: keine Datenbank, keine Logdatei, kein `metrics.json`, kein `watchdog.json`. Die Logzeilen gehen auf die Fehlerausgabe, die Standardausgabe enthält nur das JSON.

| Exitcode | Bedeutung |
| --- | --- |
| 0 | alle Gruppen ohne Kommunikationsfehler gelesen |
| 1 | Fehler in der Konfiguration (wie bei `--check-config`, auch in anderen Einträgen), Instanz unbekannt oder deaktiviert, Fehler im Profil der Instanz |
| 2 | Kommunikationsfehler (etwa `response_timeout`), Ressource nicht verfügbar oder belegt (`resource_unavailable`), Instanz ließ sich nicht starten oder kein Leseplan |

Der Test endet auch dann, wenn das Gerät nicht antwortet: spätestens nach der Antwortzeit der Verbindung (`response_timeout_seconds`) je Anfrage. **Läuft der Dienst schon** und hält eine serielle Schnittstelle, kann das Probelesen sie nicht öffnen und endet mit dem Code der Ressource (Exitcode 2); das ist gewollt. Den Dienst vorher anhalten oder eine zweite Schnittstelle verwenden.

### Zustände einer Instanz

| Zustand | Bedeutung |
| --- | --- |
| `rejected` | Das Plugin wurde abgelehnt oder ist unbekannt; der Grund steht dabei |
| `config_invalid` | Die Einstellungen sind fehlerhaft; die Instanz startet nicht |
| `starting` | Die Instanz wird eingerichtet |
| `running` | Die Instanz läuft |
| `retrying` | Der letzte Versuch ist gescheitert; nach einer Pause folgt der nächste |
| `failed` | Alle Versuche sind gescheitert; Neustart der Plattform nötig |
| `stopped` | Die Instanz läuft nicht (deaktiviert oder gestoppt) |

Jeder Zustandswechsel steht im Log (englisch), zum Beispiel:

```
plugin instance wetter_garten (example_service): retrying [setup_timeout]
```

In eckigen Klammern steht der Code des Problems. Die Codes: `unknown_plugin`, `manifest_unreadable`, `manifest_invalid`, `duplicate_plugin`, `api_incompatible`, `python_incompatible`, `platform_unsupported`, `adapter_missing`, `dependency_missing`, `dependency_conflict`, `entry_failed`, `wrong_kind`, `setup_timeout`, `setup_failed`, `crashed` und `retries_exhausted`. Warnungen (das Plugin läuft trotzdem) sind `cpu_intensive` (auf dem Pi 2 beobachten) und `profile_invalid` (ein Profil wurde übersprungen). Das Log enthält nie den Text einer Ausnahme aus Plugin-Code, nur ihren Typ. Die Stapelrahmen (Datei, Zeile, Funktion, nie Quelltext) stehen nur bei der Protokollstufe `DEBUG` im Log, außer bei `entry_failed` (Import des Plugins), wo sie immer stehen. Einstellungswerte und Geheimnisse erscheinen nie. Abhilfe bei `dependency_missing` und `dependency_conflict`: das Paket in die Umgebung der Plattform installieren (`/opt/confluxius/venv/bin/pip install …`) und neu starten.

Den Zustand der Instanzen liefert die Status-API (`GET /api/v1/integrations`, siehe „Status-API“); die Einzelheiten stehen im Log.

### Testplugin `stall_test`

Das Plugin `stall_test` unter `examples/plugins/stall_test` blockiert die Ereignisschleife absichtlich, um den inneren Wächter und den Neustart durch systemd zu prüfen. **Es gehört in keine echte Installation.** So wird es für einen Test eingerichtet:

```yaml
plugins:
  search_paths: [/pfad/zum/quellverzeichnis/examples/plugins]
integrations:
  - id: stall_test
    plugin: stall_test
    settings:
      after_seconds: 10     # Wartezeit vor der Blockade
      block_seconds: 120    # Dauer der Blockade
```

Erwartet: Nach `after_seconds` blockiert die Schleife; nach `watchdog.stall_seconds` schreibt der Wächter die Aufrufstapel ins Log und beendet den Prozess mit dem Rückgabewert 70, systemd startet neu. Nach dem dritten Ereignis innerhalb von 15 Minuten startet die Plattform im Diagnosemodus ohne Plugins.

So wird der Test wieder entfernt:

1. Den Eintrag `stall_test` aus `integrations` und das Verzeichnis `examples/plugins` aus `plugins.search_paths` entfernen.
2. Die Datei `watchdog.json` im Datenverzeichnis löschen, damit die gezählten Blockaden vergessen sind.
3. Den Dienst neu starten; die Plattform startet im Normalmodus (`platform ready (mode=normal)`).

## Berechnete Werte

Mit dem mitgelieferten Plugin `computed` legen Sie eigene Werte an, die aus den Werten anderer Geräte berechnet werden: die Summe zweier Wechselrichter, eine Umrechnung von W in kW oder die Aufteilung eines Werts mit Vorzeichen in Bezug und Einspeisung. Jede Instanz erscheint als ein Gerät (Name: der Titel, sonst „Berechnete Werte“). Ihre Werte verhalten sich wie alle anderen: Geräteliste, Verlauf, Statistik, Status-API und Exporte. Eine Verbindung oder Ressource braucht die Instanz nicht.

### Anlegen und ändern in der Oberfläche

**Anlegen:** *Geräte* → *Gerät hinzufügen* → Karte **Berechnete Werte** (die letzte). Die Seite hat den Namen des Geräts und je Wert eine Karte: Name, Art, Einheit, Zählerart (nur wo ein Zählerstand möglich ist), die Eingänge mit Kurzname, Quelle (mit Suche) und Ersatzwert und die Formel. Knöpfe unter der Formel setzen Kurznamen und Funktionen an die Schreibmarke; „Hilfe zur Formel“ erklärt jede Funktion. Die Vorschau rechnet die Plattform, kurz nachdem Sie aufgehört haben zu tippen, mit den Werten dieses Augenblicks.

**Ändern:** In der Geräteliste führt *Bearbeiten* bei einem berechneten Gerät auf dieselbe Seite. Dort stehen nach dem ersten Speichern auch die Rollen in der Energiebilanz und die angezeigten Werte. Ein Gerät aus der YAML-Datei bleibt gesperrt.

- **Fest nach dem ersten Speichern** sind Art, Einheit und Zählerart eines Werts, damit Verlauf und Statistik zusammenpassen. Brauchen Sie etwas anderes, legen Sie mit *Als neuen Wert kopieren* einen neuen Wert an: Er übernimmt Eingänge und Formel und hat noch keinen Verlauf. Wer den alten Wert liest (ein anderer Wert, ein Export), liest nicht von selbst den neuen.
- **Speichern** ändert das ganze Gerät auf einmal; seine Werte setzen dabei kurz aus. Wird das Speichern abgelehnt oder zurückgenommen, bleiben Ihre Eingaben stehen. Lässt sich eine Änderung, die nicht startet, auch nicht zurücknehmen, ist sie gespeichert; die Seite sagt das und bietet den Neustart an. Hat inzwischen jemand anderes **dieses** Gerät geändert, überschreibt die Seite nichts: Laden Sie den gespeicherten Stand und tragen Sie Ihre Änderung noch einmal ein.
- **Ungespeichertes:** Beim Verlassen der Seite werden Sie gefragt. Läuft die Anmeldung ab, sind die Eingaben noch da, wenn Sie nach dem erneuten Anmelden dasselbe Gerät (bei einem neuen: wieder die Karte im Assistenten) öffnen, ohne den Browser-Tab neu zu laden. Beim Abmelden werden sie verworfen.
- **Gründe in der Geräteliste:** Hat ein Wert kein Ergebnis, steht der Grund unter dem Gerät. Ein Ergebnis mit Ersatzwert oder ohne einen Summanden trägt „unvollständig“.
- **Sprache:** Befunde, Gründe und die Namen der Quellen kommen von der Plattform und stehen in ihrer Sprache (Stammdaten), auch wenn Ihr Browser eine andere eingestellt hat.

### Konfiguration von Hand

Dieselben Werte lassen sich in der YAML-Datei oder mit `POST`/`PATCH /api/v1/integrations` anlegen:

```yaml
integrations:
  - id: summen
    plugin: computed
    title: Anlage gesamt
    settings:
      values:
        - key: pv_gesamt            # fester Kurzname, er bestimmt die Kennung des Werts
          name: PV gesamt
          measurement_class: power
          unit: kW
          formula: sum(wr1, wr2) / 1000
          inputs:
            - {name: wr1, source: "schueco_inverter:INSTANZ_1:ac_power"}
            - {name: wr2, source: "schueco_inverter:INSTANZ_2:ac_power"}
        - key: einspeisung
          name: Einspeisung
          measurement_class: power
          unit: W
          formula: max(-leistung, 0)
          inputs:
            - {name: leistung, source: "meter:ZAEHLERKENNUNG:obis_1_0_16_7_0_255"}
        - key: bezug
          name: Bezug
          measurement_class: power
          unit: W
          formula: max(leistung, 0)
          inputs:
            - {name: leistung, source: "meter:ZAEHLERKENNUNG:obis_1_0_16_7_0_255"}
```

Beim Plugin `meter` ist die Leistung beim **Bezug positiv** und beim Einspeisen negativ, so wie in den Beispielen. Zählt Ihr Gerät umgekehrt, vertauschen Sie die beiden Formeln. Prüfen Sie die Richtung an einem Moment, in dem Sie sie kennen (zum Beispiel nachts: Bezug).

**Die Kennung einer Quelle** (`source`) ist das Feld `uid` des Werts in der Status-API (siehe „Status-API“). Die Kennungen oben sind Platzhalter (bei den Schüco-Wechselrichtern steht in der Mitte die Kennung der Instanz, sie melden keine Seriennummer). Eine Kennung kann die Seriennummer oder Zählerkennung Ihres Geräts enthalten; geben Sie Ihre Konfiguration deshalb nicht ungeprüft weiter.

| Feld | Bedeutung |
|---|---|
| `key` | Kleinbuchstaben, Ziffern, Unterstrich; je Instanz eindeutig. Wer ihn ändert, legt einen neuen Wert an (neuer Verlauf). `name` darf man jederzeit ändern. |
| `name` | Anzeigename, 1 bis 100 Zeichen |
| `measurement_class`, `unit` | Art und Einheit wie bei allen Werten (`power`: W, kW; `energy`: Wh, kWh; `price`: EUR/kWh, ct/kWh; `other`: jede Einheit oder keine). Vorgabe `other` ohne Einheit (`unit: ""`). **Die Einheit rechnet nichts um**: Umrechnungen gehören in die Formel. |
| `value_behavior` | `measurement` (Vorgabe), `total_increasing` oder `total_resetting` (Zählerstände, nur `energy` und `other`) |
| `formula` | höchstens 200 Zeichen |
| `inputs` | `name` (Kurzname in der Formel), `source`, optional `replacement` (Zahl) |

**Formeln** kennen Dezimalzahlen, die Kurznamen der Eingänge, `+ - * /`, Klammern und die Funktionen `min`, `max`, `abs`, `round(x, Stellen)`, `sum(...)` (ein oder mehr Argumente) und `if(Vergleich, dann, sonst)`. Vergleiche (`< <= > >= == !=`) sind nur als erstes Argument von `if` erlaubt; `und`/`oder` gibt es nicht.

**Fehlende Eingänge.** Eine Quelle fehlt, wenn sie keinen gültigen Zahlenwert hat (nicht verfügbar, veraltet, unplausibel, nach einem Neustart noch nicht neu gemeldet) oder entfernt bzw. abgeschaltet ist.

1. Fehlt ein Eingang, gibt es kein Ergebnis („nicht verfügbar“).
2. Hat der Eingang einen `replacement`-Wert, wird mit diesem gerechnet. Fehlen aber **alle** Eingänge, gibt es auch mit Ersatzwerten kein Ergebnis.
3. In `sum()` zählt ein Argument mit fehlendem Eingang als 0. Fehlen alle Argumente einer Summe, hat sie kein Ergebnis.
4. Bei Zählerständen gibt es kein Ergebnis, sobald ein Eingang fehlt, auch in `sum()`; Ersatzwerte gelten nicht. Sonst sähe der Zählerstand wie ein Sprung aus.
5. Fehlt ein Eingang, der außerhalb von `sum()` steht, gibt es kein Ergebnis, auch wenn er nur in einem nicht gewählten Zweig von `if` vorkommt.
6. Eine Division durch null oder ein anderer Rechenfehler ergibt kein Ergebnis, ebenso ein Ergebnis ab 1e101 oder (außer genau 0) unter 1e-100. Der nicht gewählte Zweig von `if` wird nicht berechnet.

Ein Ergebnis, bei dem ein Ersatzwert eingesetzt oder ein Summand ausgelassen wurde, trägt in der Status-API das Kennzeichen `substituted`. Das Kennzeichen wandert mit: Ein Wert, der mit einem so gekennzeichneten Wert rechnet, trägt es auch, und ein Zählerstand behandelt einen solchen Eingang wie einen fehlenden. Der Zeitstempel ist der des jüngsten verwendeten Eingangs. Berechnete Werte bekommen von selbst keine Rolle in der Bilanz.

**Fehler** stehen mit Schlüssel und Code einmal im Protokoll (`computed value <key>: <code>`); tritt derselbe Fehler wieder auf, nachdem der Wert fehlerfrei war, steht er erneut dort; die übrigen Werte arbeiten weiter. Die Status-API nennt sie je Gerät in `GET /api/v1/integrations` (`value_problems`).

| Code | Bedeutung | Wirkung |
|---|---|---|
| `formula_invalid` | Formel nicht lesbar | Wert „nicht verfügbar“ |
| `unknown_name` | Die Formel nennt einen Namen, den kein Eingang hat | Wert „nicht verfügbar“ |
| `duplicate_input` | Zwei Eingänge mit demselben Kurznamen | Wert „nicht verfügbar“ |
| `no_inputs` | Die Formel verwendet keinen Eingang | Wert „nicht verfügbar“ |
| `source_missing` | Eine Quelle gibt es nicht (mehr) oder sie ist abgeschaltet. Eine Quelle, die nur gerade keinen Wert hat, zählt nicht dazu | Es gelten die Regeln für fehlende Eingänge: „nicht verfügbar“, oder ein Ergebnis mit Ersatzwert bzw. ohne den Summanden |
| `failed` | Unerwarteter Fehler beim Rechnen, zum Beispiel eine unbrauchbare Angabe einer Quelle | Wert „nicht verfügbar“, bis es wieder geht |
| `resetting_inputs` | Zählerstand aus mehreren Quellen, die sich zurücksetzen (siehe unten) | Wert „nicht verfügbar“ |
| `cycle` | Der Wert hängt (auch über andere Instanzen) von sich selbst ab | Wert „nicht verfügbar“ |
| `counter_replacement` | Ersatzwert an einem Zählerstand | Nur Hinweis, der Ersatzwert gilt nicht |
| `unit_not_allowed`, `unknown_entry`, `behavior_needs_counter` | Art, Einheit und Verlauf passen nicht zusammen | Der Wert wird nicht angelegt |

Eine leere Liste oder ein doppelter `key` bringt nur diese Instanz zum Scheitern (`invalid_settings`). Eine falsche `source` ist kein Fehler beim Start: Der Wert ist „nicht verfügbar“, bis es die Quelle gibt.

**Tageszähler lassen sich nicht als Zählerstand zusammenfassen.** Zähler, die sich zurücksetzen (`total_resetting`, zum Beispiel der Tagesertrag zweier Wechselrichter), tun das zu verschiedenen Zeiten, manche melden morgens zuerst noch den Wert von gestern. Ein daraus gebildeter Zählerstand zeigte Zwischenstände, die es nie gab, und Statistik und Home Assistant würden Energie von gestern ein zweites Mal zählen. Abgelehnt (`resetting_inputs`) wird deshalb ein Zählerstand aus **mehreren Quellen**, wenn er selbst `total_resetting` ist oder eine der Quellen es ist. Maßgeblich sind die ursprünglichen Quellen, auch über Zwischenwerte und andere `computed`-Instanzen hinweg. Erlaubt bleiben: ein einzelner Tageszähler (zum Beispiel in kWh umgerechnet), Summen fortlaufender Zählerstände (`total_increasing`) und die Summe von Tageszählern als **Messwert** (`measurement`). Dieser Messwert kann morgens kurz einen falschen Zwischenstand zeigen; er wird aber nicht als Zählerzuwachs gebucht.

**Speichern über die Status-API.** Was über `POST`/`PATCH /api/v1/integrations` kommt, wird vorher geprüft; `POST /api/v1/setup/check` zeigt dieselben Befunde mit einer Vorschau, ohne etwas zu ändern. Anders als in der YAML-Datei wird abgelehnt (422 `invalid`, nichts ändert sich):

- jeder Fehler aus der Tabelle oben, den schon der Entwurf zeigt (auch `resetting_inputs`, `cycle` und `counter_replacement`), dazu ein doppelter `key` und eine leere Liste. Fehler, die ein gespeichertes Gerät schon hat, müssen dabei behoben oder der Wert entfernt werden;
- eine geänderte Art, Einheit oder Zählerart eines gespeicherten Werts (`locked`; auch durch Weglassen des Felds, dann gälte die Vorgabe). Legen Sie dafür einen neuen Wert mit neuem `key` an. Ein Wert, den die Plattform nie angelegt hat (etwa wegen einer unpassenden Einheit), lässt sich berichtigen;
- ein neuer Wert mit einem `key`, den dieses Gerät schon einmal hatte (`key_used`), auch wenn Wert oder Gerät inzwischen entfernt sind. So übernimmt kein neuer Wert Verlauf und Statistik eines früheren, und wer den früheren gelesen hat, liest nicht unbemerkt den neuen. Das gilt auch nach einem Speichern, das erst beim Start scheiterte und zurückgenommen wurde.

In der YAML-Datei gelten diese Regeln nicht: Die Plattform startet immer, ein fehlerhafter Wert ist „nicht verfügbar“. Ändern Sie dort Art oder Einheit eines Werts, folgen Verlaufsspeicherung und Statistik der neuen Art.

**Bekannte Grenzen.** Liest die Plattform ein Gerät in mehreren Abfragen (zum Beispiel Modbus mit getrennten Registerblöcken), kann ein Ergebnis kurz einen neuen mit einem noch alten Wert dieses Geräts verbinden. Dasselbe gilt, wenn zwei `computed`-Instanzen aufeinander aufbauen und eine gemeinsame Quelle haben; innerhalb einer Instanz wird in der richtigen Reihenfolge gerechnet.

## Ressourcen und Verbindungen

Die Plattform spricht über **Ressourcen** mit Geräten. Eine Ressource ist ein Anschlussweg: eine serielle Schnittstelle (RS-485, USB-Adapter), ein TCP-Endpunkt (Modbus TCP, oder ein Netzwerkadapter vor einem seriellen Bus), ein HTTP- oder HTTPS-Endpunkt (`kind: http`) oder ein MQTT-Broker (`kind: mqtt`). Jede Verbindung einer Ressource bedient immer **ein** Telegramm bzw. **eine** Anfrage zugleich (bei `connections: 1` also die ganze Ressource); wer warten muss, wird nach Priorität und reihum über die Geräte bedient. Eine MQTT-Ressource ist anders: Sie hat keine Warteschlange, sondern eine dauerhafte Verbindung, über die mehrere Integrationen Themen abonnieren und Nachrichten veröffentlichen (siehe „MQTT-Ressourcen“). Welches Gerät an welcher Adresse hängt, steht bei der Integration unter `connection`. Mitgeliefert sind die Adapter `modbus_rtu` und `modbus_tcp` (Plugin `modbus`), der Adapter `http` (Plugin `http`) und der Adapter `mqtt` (Plugin `mqtt`).

Busverkehr erzeugen die Geräte-Plugins beim Lesen; zum Ausprobieren gibt es außerdem das Testplugin `bus_load` (siehe unten). Das Schalten von Geräten ist in „Befehlskern“ beschrieben.

### Abschnitt `resources`

```yaml
resources:
  - id: bus1
    kind: serial
    device: /dev/serial/by-id/usb-FTDI_FT232R_USB_UART_A50285BI-if00-port0
    baudrate: 9600
    parity: N
    adapter: modbus_rtu
  - id: gateway
    kind: tcp
    host: 192.168.1.50
    port: 502
    adapter: modbus_tcp
  - id: dev1
    kind: http
    host: shelly.local
    adapter: http
    response_timeout_seconds: 5
    username: admin
    password: !secret dev1_password
```

Allgemeine Felder:

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `id` | (Pflicht) | Kennung der Ressource wie bei Integrationen: Kleinbuchstaben, Ziffern und Unterstrich, beginnt mit einem Buchstaben; jede Kennung nur einmal |
| `kind` | (Pflicht) | `serial` (Anfrage und Antwort), `serial_stream` (ein Gerät sendet von sich aus), `tcp`, `http` oder `mqtt` |
| `adapter` | leer | Name des Protokolladapters, z. B. `modbus_rtu`, `modbus_tcp`, `http` oder `mqtt`; Pflicht bei `serial`, `tcp`, `http` und `mqtt`, bei `serial_stream` nicht nötig |
| `response_timeout_seconds` | 1,0 | Frist für die Antwort eines Geräts (0,01 bis 60). Bei seriellen Ressourcen kommt die Übertragungszeit der erwarteten Bytes dazu. Für `http` und `mqtt` empfehlen sich **5 Sekunden**, denn eingebaute Webserver antworten oft langsam, und ein Broker im WLAN braucht für eine Quittung gelegentlich länger |
| `max_requests` | 8 | Höchstzahl der Telegramme in **einer** Transaktion (1 bis 1000); darüber meldet die Plattform `transaction_limit` |
| `contiguous_max_requests` | 64 | dieselbe Grenze für Transaktionen, die ein Plugin als unterbrechungsfrei anfordert (1 bis 10000) |
| `queue_timeout_seconds` | 30 | Längste Wartezeit in der Warteschlange der Ressource (0,1 bis 3600) |
| `connections` | 1 | Zahl der gleichzeitigen Verbindungen (1 bis 16), nur für `tcp` und `http`; siehe „Mehrere Verbindungen“ |
| `serial_bus` | bei `adapter: modbus_rtu` `true`, sonst `false` | nur `tcp`: Ein serieller Bus hinter einem Netzwerkadapter; mit `baudrate`, `bytesize`, `parity` und `stopbits` bestimmt er Pause und Übertragungszeit (siehe unten) |

Nur für `serial` und `serial_stream`:

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `device` | (Pflicht) | Pfad der Schnittstelle, unter Windows der Anschlussname (`COM3`) |
| `hardware_id` | leer | Hardware-Kennung des Adapters, nur zur Prüfung auf doppelte Einträge (siehe unten); geöffnet wird immer über `device` |
| `baudrate` | 9600 | 50 bis 4000000 |
| `bytesize` | 8 | 7 oder 8 |
| `parity` | `N` | `N`, `E` oder `O` |
| `stopbits` | 1 | 1 oder 2 |
| `frame_gap_seconds` | aus der Baudrate | Pause zwischen zwei Telegrammen (0 bis 10). Ohne Angabe gilt bis 19200 Baud das 3,5-fache der Übertragungszeit eines Bytes, darüber fest 0,00175 s (Empfehlung der Modbus-Spezifikation für serielle Leitungen) |

Nur für `tcp`, `http` und `mqtt`:

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `host` | (Pflicht) | Name oder Adresse des Endpunkts. Eine IPv6-Adresse mit Zonenkennung (ein `%` im Namen, etwa `fe80::1%eth0`) ist nicht erlaubt (`unsupported_host`); dann einen Namen oder eine Adresse ohne Zone verwenden |
| `port` | bei `tcp` 502; bei `http` 80, mit `tls: true` 443; bei `mqtt` 1883, mit `tls: true` 8883 | 1 bis 65535 |

Bei `tcp` ohne seriellen Bus gibt es keine Pause zwischen Telegrammen und keine Übertragungszeit (beide 0). **Ein serieller Bus hinter einem Netzwerkadapter** (ein Konverter, der einen RS-485-Bus ins Netz bringt) wird mit `serial_bus: true` gekennzeichnet; bei `adapter: modbus_rtu` gilt das auch ohne Angabe, denn über die TCP-Verbindung laufen RTU-Rahmen. `serial_bus: false` ist mit `modbus_rtu` der Fehler `serial_bus_required`, `serial_bus` an einer anderen Art als `tcp` der Fehler `serial_bus_only_tcp`. Bei einem seriellen Bus hinter TCP rechnet die Plattform wie bei einer seriellen Schnittstelle aus `baudrate`, `bytesize`, `parity` und `stopbits` (Vorgabe 9600 8N1, bei `tcp` ebenfalls einzutragen, wenn der Bus davon abweicht) die Übertragungszeit eines Bytes. Daraus folgen die Pause zwischen zwei Telegrammen (bei 9600 Baud etwa 4 ms; ein ausdrückliches `frame_gap_seconds` hat Vorrang) und eine entsprechend längere Höchstdauer je Transaktion. **Das ist eine Änderung gegenüber früheren Ständen:** Modbus RTU über TCP lief bisher ohne Pause und ohne Übertragungszeit. `response_timeout_seconds` muss weiterhin die Reaktionszeit des Geräts abdecken; bei langsamen Bussen (2400 Baud) großzügig wählen.

Nur für `http` und `mqtt`:

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `tls` | `false` | `true` für HTTPS bzw. MQTT über TLS |
| `tls_ca_file` | leer | Pfad einer CA-Datei (PEM), gegen die das Zertifikat des Geräts geprüft wird, statt gegen die Systemzertifikate; nur mit `tls: true` |
| `tls_fingerprint` | leer | SHA-256-Fingerabdruck des Zertifikats für selbstsignierte Geräte: 64 Hexziffern, Doppelpunkte erlaubt, Groß-/Kleinschreibung egal; nur mit `tls: true` |
| `username` | leer | Benutzername für die Anmeldung am Gerät |
| `password` | leer | Passwort; gehört in `secrets.yaml` und wird mit `!secret name` eingebunden. Bei `http` und `mqtt` nur zusammen mit `username` (sonst `requires_username`) |

Bei `http` und `mqtt` gibt es wie bei `tcp` keine Pause zwischen Telegrammen und keine Übertragungszeit.

Nur für `mqtt`:

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `client_id` | leer | Client-Kennung beim Broker, bis 64 Zeichen aus Buchstaben, Ziffern, `_`, `.` und `-`. Leer bedeutet: Die Plattform erzeugt beim Start eine zufällige Kennung (`confluxius` und 13 Kleinbuchstaben oder Ziffern, zusammen 23 Zeichen) und behält sie bis zum Beenden, auch über Wiederverbindungen. Strenge Broker müssen nur Kennungen mit höchstens 23 Zeichen aus `0-9`, `a-z`, `A-Z` annehmen; eine eigene Kennung hält sich am besten daran |
| `keepalive_seconds` | 60 | Keepalive-Intervall (5 bis 3600), siehe „MQTT-Ressourcen“ |
| `status_topic` | leer | Status-Thema der Ressource (ohne `+` und `#`); leer heißt aus. Mit Thema meldet die Ressource `online` nach jedem Verbinden und `offline` beim Beenden und als Last Will, siehe „MQTT-Export“ |
| `status_online`, `status_offline` | `online`, `offline` | Texte für das Status-Thema (1 bis 64 Zeichen) |

Sperre und Wiederöffnen (je Ressource einstellbar):

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `failures_before_block` | 3 | Aufeinanderfolgende Fehler eines Geräts, bevor es gesperrt wird (1 bis 100) |
| `device_retry_initial_seconds` | 10 | Dauer der ersten Sperre (1 bis 3600) |
| `device_retry_max_seconds` | 600, bei `mqtt` 60, bei `http` 30 | Obergrenze der Sperre (1 bis 86400) |
| `reopen_initial_seconds` | 5 | Pause vor dem ersten erneuten Öffnen einer ausgefallenen Ressource (0,1 bis 3600) |
| `reopen_max_seconds` | 300, bei `http` 30 | Obergrenze dieser Pause (1 bis 86400) |
| `absence_seconds` | 30 | Nur `serial_stream`: so lange ohne Byte gilt das sendende Gerät als abwesend (1 bis 3600) |

### HTTP-Ressourcen

Eine Ressource `kind: http` verbindet die Plattform mit einem Gerät, das einen eigenen Webserver hat (Wechselrichter, Wallbox, Steckdose), über HTTP oder HTTPS. Den HTTP-Client bringt das mitgelieferte Plugin `http` mit (Adapter `http`, eigener Client auf h11). Angesprochen wird ausschließlich die lokale Schnittstelle des Geräts. Jede Anfrage eines Plugins ist eine Transaktion an der Ressource; Weiterleitungen (3xx) folgt der Client nicht. Eine Antwort darf höchstens 1 MiB Körper und 16 KiB Kopf haben, sonst scheitert die Anfrage mit `response_too_large`.

**Verbindung auf Abruf.** Die Verbindung wird beim Öffnen der Ressource aufgebaut. Schließt das Gerät sie später (viele Webserver beenden eine Keep-alive-Verbindung nach kurzer Zeit), ist das **kein Ausfall**: Die Plattform baut sie bei der nächsten Anfrage neu auf, die Ressource bleibt `open`, das Gerät wird nicht gesperrt, und es gibt kein Wiederöffnen mit 5 bis 300 Sekunden Pause. Eine Anfrage mit `GET`, `HEAD`, `OPTIONS`, `PUT` oder `DELETE`, die genau in dem Moment auf eine geschlossene Verbindung trifft, sendet der Client einmal neu; ein `POST` meldet `connection_closed` an das Plugin. Nur wenn der Neuaufbau selbst scheitert (Gerät nicht erreichbar), fällt die Ressource aus und wird wie jede andere mit wachsendem Abstand neu geöffnet.

**Zugangsdaten sind optional.** Viele Geräte brauchen keine, etwa ein Shelly ohne gesetztes Passwort. Ohne `username` sendet die Plattform nie eine Anmeldung. Das Passwort gehört in `secrets.yaml`:

```yaml
# secrets.yaml
dev1_password: "geheim"
```

Mit `username` und `password` beantwortet der Client eine Aufforderung des Geräts (HTTP 401 mit `WWW-Authenticate: Basic` oder `Digest`) **genau einmal** mit der Anmeldung und merkt sich das Verfahren für die folgenden Anfragen. Unterstützt sind Basic und Digest mit MD5 und SHA-256 (auch `-sess`), wie sie etwa Shelly Gen2/Gen3 verwenden; Cookies, die das Gerät setzt, sendet der Client mit. Verlangt ein Gerät eine Anmeldung, obwohl keine Zugangsdaten eingetragen sind, oder weist es die Zugangsdaten zurück, erhält das Plugin die Antwort 401. Anmeldeabläufe mit Formular oder Token sind herstellerspezifisch und gehören in die jeweilige Geräteintegration, nicht in die Ressource. Benutzername, Passwort, Hostname, Pfade und Kopfzeilen erscheinen nie im Log.

**Schreibende Anfragen werden nie wiederholt.** Bei einer lesenden Anfrage sendet der Client noch einmal, wenn die Verbindung vor dem ersten Antwortbyte abbrach. Ein Plugin kann das für eine schreibende Anfrage mit `once=True` ausschließen (das Shelly-Plugin tut es bei jedem Schreiben): Dann wird auch nach `connection_closed` nicht erneut gesendet, und der Befehl bleibt `unconfirmed`. Die Antwort auf eine 401-Aufforderung bleibt davon unberührt, wird aber auch nur einmal gesendet.

**Namensauflösung.** Hostnamen löst ein eigener Hintergrundthread der Plattform (`confluxius-resolver`) auf, damit ein hängender DNS-Server das Beenden nicht aufhält. IP-Adressen gehen daran vorbei. Der Thread löst nacheinander auf, und die Frist je Auflösung ist 5 Sekunden; die Verbindungen einer Ressource teilen sich eine Auflösung. Löst eine Auflösung langsam (etwa ein `.local`-Name über Avahi, einige Sekunden), verzögert das das Öffnen anderer Ressourcen **mit Namen**; dauert es länger als deren Frist von 5 Sekunden, fallen sie aus und werden nach 5 Sekunden neu geöffnet. Ressourcen mit IP-Adresse sind nicht betroffen. Das gilt auch für Modbus TCP mit Hostnamen. Wer langsame Auflösung beobachtet, trägt die IP-Adresse des Geräts ein (und reserviert sie im Router).

**TLS.** Mit `tls: true` spricht die Plattform HTTPS, und die Zertifikatsprüfung ist **immer** an; einen Schalter, der sie abschaltet, gibt es nicht. Es gibt drei Fälle:

- Das Zertifikat stammt von einer öffentlichen CA: nichts weiter eintragen, es gelten die Systemzertifikate. Der Hostname wird geprüft.
- Das Zertifikat stammt von einer eigenen CA: `tls_ca_file` nennt deren Datei. Kette und Hostname werden gegen sie geprüft.
- Das Gerät ist selbstsigniert: `tls_fingerprint` nennt den SHA-256-Fingerabdruck seines Zertifikats. Die Plattform prüft dann nicht Kette und Hostname, sondern vergleicht das Zertifikat mit diesem Fingerabdruck; bei Abweichung fällt die Ressource aus (im Log steht nur der Fehlertyp `TlsFingerprintMismatch`). Den Fingerabdruck liefert, mit dem Zertifikat des Geräts als `cert.pem`:

  ```
  openssl x509 -noout -fingerprint -sha256 -in cert.pem
  ```

  Die Ausgabe (`sha256 Fingerprint=AB:CD:…`) trägt man hinter dem Gleichheitszeichen ein. Holt man das Zertifikat selbst vom Gerät, muss man sich vorher auf anderem Weg vergewissern, dass es das richtige ist.

`tls_ca_file` und `tls_fingerprint` zugleich sind der Konfigurationsfehler `tls_conflict`; eines von beiden ohne `tls: true` ist `requires_tls`.

### MQTT-Ressourcen

Eine Ressource `kind: mqtt` verbindet die Plattform mit einem MQTT-Broker (etwa Mosquitto im Heimnetz oder der eingebaute Broker eines Gateways). Den Client bringt das mitgelieferte Plugin `mqtt` mit (Adapter `mqtt`, eigener Client für MQTT 3.1.1 ohne Fremdbibliothek). MQTT ist in confluxius eine Außenschnittstelle: Geräte, die ihre Werte per MQTT melden, und später Exporte nutzen sie; intern läuft nichts über MQTT.

```yaml
resources:
  - id: broker1
    kind: mqtt
    host: 192.168.1.10
    adapter: mqtt
    response_timeout_seconds: 5
    username: confluxius
    password: !secret broker1_password
```

**Eine Verbindung je Broker.** Die Plattform hält zu jedem Broker genau eine dauerhafte Verbindung (`connections` größer 1 ist `connections_not_allowed`). Darüber abonnieren beliebig viele Integrationen Themen und veröffentlichen Nachrichten; sie hängen alle mit `connection: {resource: broker1}` an derselben Ressource, eine `address` ist nicht nötig, und `duplicate_address` gilt hier nicht. Eine Ressource `mqtt` kennt keine Transaktionen (Plugins, die eine verlangen, erhalten `not_transactional`).

**Umfang.** Unterstützt sind QoS 0 und 1 in beide Richtungen, gehaltene Nachrichten (retain) und Platzhalter in Abonnements (`+`, `#`). Nicht unterstützt sind QoS 2 (Abonnements fordern höchstens QoS 1 an; der Broker stuft herab), der Letzte Wille (LWT) und dauerhafte Sitzungen beim Broker. Die Plattform meldet sich immer mit „clean session“ an.

**Zugangsdaten sind optional.** Ohne `username` meldet sich die Plattform ohne Anmeldedaten an. MQTT 3.1.1 erlaubt einen Benutzernamen ohne Passwort, aber kein Passwort ohne Benutzernamen. Lehnt der Broker die Anmeldung ab, steht im Log nur die Ressource und der Rückgabecode des Brokers, etwa `resource broker1 refused by broker: 4` (4 = Benutzer oder Passwort falsch, 5 = nicht berechtigt); die Plattform versucht es dann mit wachsendem Abstand bis `reopen_max_seconds` erneut, nie in enger Schleife. TLS funktioniert wie bei HTTP (`tls`, `tls_ca_file`, `tls_fingerprint`).

**Keepalive und stumme Broker.** Hat die Plattform `keepalive_seconds` lang nichts gesendet oder nichts empfangen, schickt sie ein PINGREQ. Kommt danach innerhalb von `response_timeout_seconds` kein einziges Byte vom Broker, gilt die Verbindung als tot (etwa WLAN weg oder ein abgelaufener NAT-Eintrag), die Ressource fällt aus und wird wie jede andere mit wachsendem Abstand neu geöffnet. Ein stummer Broker fällt damit spätestens nach `keepalive_seconds` plus `response_timeout_seconds` auf.

**Wiederverbinden.** Nach jedem Neuaufbau abonniert die Plattform alle Themen in einem Schritt neu; die Integrationen merken davon nichts außer einer Lücke. Gehaltene Nachrichten schickt der Broker dabei erneut, eine Integration sieht also den letzten Stand noch einmal. Eine QoS-1-Veröffentlichung, deren Quittung durch den Abbruch ausbleibt, wird nicht nachgesendet; die Integration erhält `connection_closed` und entscheidet selbst.

**Schutz vor Nachrichtenfluten.** Jede Integration hat eine Warteschlange für höchstens 256 Nachrichten; liest sie zu langsam, verwirft die Plattform die älteste und zählt sie (`dropped`). Andere Integrationen am selben Broker bekommen ihre Nachrichten trotzdem vollständig. Eine einzelne Nachricht über 1 MiB wird überlesen und ebenfalls gezählt, die Verbindung bleibt bestehen. Ein beschädigtes Paket führt zum Ausfall mit `frame_error` und zum Neuaufbau. Im Log stehen nie Themen, Nutzdaten, Client-Kennung, Host oder Zugangsdaten.

### MQTT empfangen

Das mitgelieferte Plugin `mqtt_device` macht aus Nachrichten eines Brokers normale Werte: Sie erscheinen in der Geräteliste, lassen sich exportieren und dienen Automationen als Auslöser und Bedingung. Am einfachsten richten Sie das Gerät in der Oberfläche ein („Gerät einrichten“ → „MQTT-Gerät“): Broker eintragen, Verbindung testen, zehn Sekunden mithören und ankreuzen, was Sie brauchen. Später ändern Sie die Werte in der Geräteliste über „Werte“. In der YAML-Datei sieht es so aus:

```yaml
resources:
  - id: broker1
    kind: mqtt
    adapter: mqtt
    host: 192.168.1.10
    response_timeout_seconds: 5
    username: confluxius
    password: !secret broker1_password

integrations:
  - id: waermepumpe
    plugin: mqtt_device
    title: Wärmepumpe
    connection: {resource: broker1}
    settings:
      values:
        - {key: leistung, name: Leistung, topic: keller/wp/leistung, unit: W}
        - {key: modus, name: Betriebsart, topic: keller/wp/status, path: modus, type: text}
        - {key: vorlauf, name: Vorlauf, topic: keller/wp/status, path: vorlauf, unit: "°C", timeout_minutes: 10}
```

| Feld | Bedeutung |
| --- | --- |
| `key` | Kennung des Werts (a–z, 0–9, `_`; höchstens 32 Zeichen). Daran hängen Verlauf, Exporte und Regeln. Vergeben Sie die Kennung eines entfernten Werts nicht neu. |
| `name` | Anzeigename, höchstens 80 Zeichen |
| `topic` | das genaue Thema, ohne `+` und `#` |
| `path` | Feld in einer JSON-Nachricht, verschachtelt mit Punkt (`ENERGY.Power`); leer: die ganze Nachricht |
| `type` | `number` (Vorgabe) oder `text`; `true`/`false` aus JSON werden Text |
| `unit` | nur bei Zahlen, aus der festen Einheitenliste der Plattform |
| `timeout_minutes` | ohne Nachricht so lange ist der Wert „nicht verfügbar“; 0 (Vorgabe): nie |

**Grenzen.** Höchstens 100 Werte je Gerät. Nachrichten über 64 KiB werden nicht ausgewertet, Texte nach 128 Zeichen abgeschnitten, Zahlen brauchen einen Punkt als Dezimalzeichen. Je Wert wird höchstens eine Änderung pro Sekunde weitergegeben; der letzte Stand geht dabei nicht verloren. Kann eine Nachricht nicht ausgewertet werden, ist der Wert „nicht verfügbar“, und die Geräteliste nennt den Grund. Das Mithören in der Oberfläche zeigt höchstens 200 Themen; dafür öffnet die Plattform für die zehn Sekunden eine eigene, zweite Verbindung zum Broker. Themen, Inhalte und Passwörter stehen nie im Log.

**Folge für Regeln.** Eine Regel mit Wert-Auslöser löst bei einem **Wechsel** aus. Der erste Wert nach dem Start oder nach einem Verbindungsausfall ist nur der Ausgangspunkt: Wechselt der Wert, während die Verbindung zum Broker fehlt, löst keine Regel aus. Nachrichten, die ein Ereignis melden und dabei immer gleich lauten (etwa ein Taster), eignen sich deshalb nicht als Auslöser.

**Wer senden darf, kann schalten.** Jeder, der an diese Themen veröffentlichen kann, bestimmt die Werte und damit, wann Ihre Regeln auslösen. Schützen Sie den Broker mit Anmeldung und, wo er es kann, mit Schreibrechten je Thema, bevor Sie solche Werte zum Schalten verwenden.

### MQTT-Export

Das mitgelieferte Plugin `mqtt_export` sendet jeden neuen Wert jeder aktiven Entität an einen MQTT-Broker, als gehaltene Nachricht (`retain`) unter `<base_topic>/<entity_id>`, zum Beispiel `confluxius/sensor.sgi_a_power`. Eine Instanz genügt für alle Geräte. Damit ein Empfänger erkennt, ob confluxius läuft, braucht die Broker-Ressource ein **Status-Thema**:

```yaml
resources:
  - id: broker
    kind: mqtt
    adapter: mqtt
    host: 192.168.1.10
    response_timeout_seconds: 5
    status_topic: confluxius/status

integrations:
  - id: mqtt_out
    plugin: mqtt_export
    connection: {resource: broker}
    settings:
      base_topic: confluxius
```

Nach jedem Verbinden sendet die Ressource `online` (gehalten, QoS 1) auf das Status-Thema, bevor der Exporter Werte sendet; beim geordneten Beenden sendet sie `offline`. Bricht die Verbindung unerwartet ab (Stromausfall, Netz weg), setzt der Broker über den Last Will `offline`. Die Texte lassen sich mit `status_online` und `status_offline` ändern. Fehlt das Status-Thema, startet die Instanz nicht: Sie scheitert sofort, ohne Wiederholungen, und meldet `status_topic_required` mit dem passenden Vorschlag (`<base_topic>/status`).

Einstellungen des Plugins:

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `base_topic` | `confluxius` | Anfang aller Themen, ohne `+`, `#` und ohne `/` am Ende |
| `payload` | `value` | `value`: nur der Wert als Text (Zahlen ohne Exponent und ohne Rundung; nur ein berechneter Wert mit mehr als 15 Stellen und mehr als 9 Nachkommastellen, etwa ein Mittelwert, wird auf 12 Stellen gekürzt; `true`/`false`, Text unverändert); gesendet werden nur gültige Werte. `json`: `{"value": …, "unit": …, "quality": …, "measured_at": "…Z"}` für jede Qualität; eine ganze Zahl steht als JSON-Ganzzahl (`42`), eine andere als JSON-Zahl, wenn sie dabei nichts verliert, sonst als Text; berechnete Werte werden wie bei `value` gekürzt |
| `retain` | `true` | Werte als gehaltene Nachrichten senden |
| `qos` | `0` | `0` oder `1`; bei `1` wartet der Exporter auf die Quittung des Brokers |
| `include` | leer | nur diese Integrationen, Geräte oder Entitäten senden; leer heißt alles |
| `exclude` | leer | diese nicht senden; wird nach `include` angewendet und gewinnt |

`include` und `exclude` haben dieselbe Gestalt:

```yaml
    settings:
      include:
        devices: [sgi/SN12345]           # <Instanz>/<Gerätekennung>
      exclude:
        integrations: [bus_load]         # alle Geräte dieser Instanz
        entities: ["sensor.*_temperature*", "sensor.sgi_?_status"]   # Muster mit * und ?
```

Ohne Angaben geht alles hinaus, auch Geräte, die später dazukommen. Ein Eintrag für ein entferntes Gerät schadet nicht. Nennt `include` oder `exclude` Integrationen oder Geräte, hält der Exporter Werte zurück, deren Gerät beim Start noch keiner laufenden Instanz zugeordnet ist (etwa wiederhergestellte Werte, während das Geräteplugin noch neu versucht); sobald die Instanz ihr Gerät angemeldet hat, sendet der Exporter die zurückgehaltenen Werte nach, soweit die Regeln sie zulassen, und danach laufen ihre Werte normal.

**Auswahl je Ziel (`export_selection`).** Neben `include` und `exclude` kann der Eintrag eines Exports festlegen, was jedes Gerät an dieses Ziel sendet. Der Block steht im Eintrag der Integration, nicht unter `settings`:

```yaml
integrations:
  - id: keller
    plugin: mqtt_export
    connection: {resource: broker}
    export_selection:
      new_devices: false             # wie ein Gerät ohne Eintrag anfängt
      devices:
        "computed:testwerte": all    # alle Werte, auch später hinzukommende
        "meter:0a0149534b00058b40e1": [obis_1_0_16_7_0_255]   # nur diese
        "awattar:prices": none       # nichts
```

Die Gerätekennung ist `device_uid` einer Entität in `GET /api/v1/entities` (`<Integration>:<Geräteschlüssel>`), die Kennung eines Messpunkts der Teil ihrer `uid` nach dem letzten Doppelpunkt. `new_devices` ist Pflicht, `devices` freiwillig; eine leere Liste sendet nichts. Ist der Block fehlerhaft, meldet die Konfigurationsprüfung `export_selection_invalid`; er gilt dann nie als „alles senden“. Das gilt auch für `export_selection:` ganz ohne Inhalt, etwa wenn alle Zeilen darunter auskommentiert sind, und für eine Gerätekennung, die nicht die Form `<Integration>:<Geräteschlüssel>` hat (Sonderzeichen prozentkodiert, wie in `device_uid`). **Vorsicht beim Abschreiben:** Eine Kennung mit richtiger Form, aber einem Tippfehler passt zu keinem Gerät; das gemeinte Gerät hat dann keinen Eintrag und folgt `new_devices`, bei `true` sendet es also alles. confluxius warnt dafür etwa zwei Minuten nach dem Start (später für neue Einträge ebenso) einmal je Kennung im Protokoll: `export_selection of <Ziel> names <Kennung>, but no device has this id`. Dieselbe Warnung erscheint für ein Gerät, das noch nie da war oder entfernt wurde. **Ohne** den Block filtert die Plattform nichts. Sie filtert für jedes Export-Plugin, auch für fremde. `include` und `exclude` wirken zusätzlich und schränken nur weiter ein.

Ziele, die in der YAML-Datei stehen, lassen sich nur dort ändern; für Ziele aus der Konfigurationsversion gibt es die API (`PUT /api/v1/exports/selection`). Eine Änderung über die API wirkt **ohne Neustart**: Neu Ausgewähltes geht sofort mit seinem aktuellen Stand hinaus, ein noch wartender Wert eines abgewählten Eintrags wird verworfen (eine schon laufende Übertragung darf enden). Mit `retain: true` leert der MQTT-Export das Thema eines abgewählten Werts (leere gehaltene Nachricht), damit beim Broker kein alter Wert liegen bleibt, der aktuell aussieht. Ebenso leert er beim Umbenennen einer Entität das Thema unter der alten Kennung. Das gilt nur für das Abwählen im laufenden Betrieb: Ist der Broker gerade weg und startet vor seiner Rückkehr confluxius oder die Export-Instanz neu, kann der Wert liegen bleiben; dasselbe gilt für eine Änderung der YAML-Datei, die ja erst beim Start wirkt. Entfernte Geräte und ein entferntes Ziel werden nicht geleert.

**Verhalten bei einem Ausfall des Brokers.** Der Exporter bremst weder die Plattform noch die Geräte. Solange der Broker fehlt, wartet je Entität höchstens ein Wert, nämlich der neueste; der Speicher wächst also nicht mit der Dauer des Ausfalls. Nach jedem Verbinden sendet der Exporter zuerst den aktuellen Stand aller gewählten Entitäten, dann neue Werte. Bleibt bei `qos: 1` die Quittung aus, versucht er es nach 1, 2, 4 … bis höchstens 60 Sekunden erneut. Fällt der Broker länger aus, sperrt die Gerätegesundheit die Ressource bei `mqtt` höchstens 60 s am Stück (Vorgabe von `device_retry_max_seconds` für Broker; bei `http` 30 s, andere Arten 600 s). Ein Wert, den der Broker gar nicht annehmen kann (zu groß), wird gezählt und verworfen. Nach einem Neustart wiederhergestellte Werte (`stale`) gehen mit `payload: json` als `"quality": "stale"` hinaus, mit `payload: value` nicht.

Die Zähler der Instanz stehen in der Status-API unter `/api/v1/integrations` (`counters`): `sent` (gesendet), `coalesced` (von einem neueren Wert ersetzt, bevor sie gesendet waren), `dropped` (beim Abonnement verworfen, weil der Exporter nicht nachkam), `send_errors` (Sendefehler) und `pending` (wartend).

**Ziele über die API anlegen.** Statt in der YAML-Datei lässt sich ein Exportziel auch im laufenden Betrieb anlegen und entfernen (`POST` und `DELETE /api/v1/integrations`, siehe die API-Beschreibung); die Seite „Exporte“ der Oberfläche tut dasselbe (siehe `oberflaeche.md`). Jedes so angelegte Ziel bekommt seine eigene Broker-Verbindung, das Status-Thema `<base_topic>/status` setzt confluxius selbst, das Passwort steht danach nur in `secrets.yaml`. Gesendet wird nur, was beim Anlegen ausgewählt wurde. `POST /api/v1/setup/test` prüft vorher die Anmeldung am Broker, ohne etwas zu veröffentlichen. Eine so angelegte Verbindung kennt kein TLS (der Broker-Zugang hat nur Adresse, Port und Zugangsdaten); für MQTT über TLS legen Sie die Verbindung als Ressource mit `tls: true` in der YAML-Datei an (siehe „Abschnitt `resources`“). Die Verbindung eines Ziels lässt sich nachträglich nicht ändern (entfernen und neu anlegen). Beim Entfernen bleibt beim Empfänger alles liegen: gehaltene Werte und die Beschreibungen in Home Assistant; nur das Status-Thema geht auf `offline`. Wer das nicht will, wählt vor dem Entfernen alles ab (`PUT /api/v1/exports/selection`) und löscht in Home Assistant die Geräte dort.

**Läuft der Broker (etwa Mosquitto) auf demselben Rechner,** trägt man seine Adresse im Heimnetz ein (zum Beispiel `192.168.1.5`); `localhost` und `127.0.0.1` lehnt die API ab, und Mosquitto muss auf dieser Adresse lauschen. Soll er nur auf `localhost` erreichbar sein, gehört das Ziel in die YAML-Datei.

**Grenze.** confluxius vergleicht zwei Broker an Host und Port, wie sie eingetragen sind. Derselbe Broker einmal als Name und einmal als IP-Adresse gilt als zwei verschiedene; dann gehen auch zwei gleiche Basisthemen durch, und die Status-Meldungen beider Ziele überschreiben sich. Je Broker also immer dieselbe Schreibweise benutzen.

**Mehrere Exporter.** Eine Broker-Ressource mit Status-Thema darf nur eine Integration nutzen (sonst `status_topic_shared`), weil ihr Last Will für genau diese spricht. Ein zweiter Exporter bekommt eine eigene Ressource; mehrere MQTT-Ressourcen dürfen auf denselben Broker zeigen, jede ist ein eigener Client. Am selben Broker braucht jede dieser Ressourcen eine eigene `client_id` (oder keine, dann wird eine erzeugt; sonst `duplicate_client_id`) und ein eigenes Status-Thema (sonst `duplicate_status_topic`). Mit `payload: value` behält jedes Thema den letzten gültigen Wert, auch wenn die Entität inzwischen nicht verfügbar ist; wer das sehen will, nimmt `payload: json`.

### Home Assistant (MQTT)

Das mitgelieferte Plugin `homeassistant_mqtt` meldet die Geräte und Entitäten von confluxius per **MQTT-Discovery** an Home Assistant und sendet ihre Werte. In Home Assistant erscheinen dann alle Geräte mit Namen, Hersteller, Modell und Firmware und darunter ihre Entitäten mit Name, Einheit, `device_class` und `state_class`; Zähler (`total_increasing`) lassen sich im Energie-Dashboard auswählen. Das Plugin braucht `mqtt_export` nicht; beide können nebeneinander laufen. Home Assistant muss mit demselben Broker verbunden sein (MQTT-Integration in Home Assistant).

```yaml
resources:
  - id: broker_ha
    kind: mqtt
    adapter: mqtt
    host: 192.168.1.10
    username: confluxius
    password: !secret mqtt_password
    response_timeout_seconds: 5
    status_topic: confluxius/ha/status

integrations:
  - id: ha
    plugin: homeassistant_mqtt
    connection: {resource: broker_ha}
```

Wie beim MQTT-Export braucht die Broker-Ressource ein Status-Thema (sonst `status_topic_required` mit dem Vorschlag `<base_topic>/status`), und läuft auch `mqtt_export`, bekommt jedes Plugin seine eigene Broker-Ressource mit eigenem Status-Thema.

Einstellungen des Plugins:

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `discovery_prefix` | `homeassistant` | Anfang der Discovery-Themen; so wie in der MQTT-Integration von Home Assistant eingestellt |
| `base_topic` | `confluxius/ha` | Anfang der Wertthemen |
| `birth_topic` | `homeassistant/status` | Thema, auf dem Home Assistant nach seinem Start `online` meldet |
| `node_id` | `confluxius_<Instanz>` | Kennung dieser Installation in den Themen; nur `a-z`, `A-Z`, `0-9`, `_`, `-`. Zwei confluxius-Installationen am selben Broker brauchen verschiedene Werte |
| `retain` | `true` | Werte als gehaltene Nachrichten senden (Beschreibungen sind immer gehalten) |
| `qos` | `0` | `0` oder `1` |
| `include`, `exclude` | leer | wie beim MQTT-Export |

**Was gesendet wird.** Je Entität eine gehaltene Beschreibung unter `<discovery_prefix>/sensor/<node_id>/<kennung>/config` und ihr Wert unter `<base_topic>/<node_id>/<kennung>` als `{"value": …, "available": "online"}`. Die Kennung hängt an der internen Kennung der Entität, nicht an ihrer Entity-ID: Eine Umbenennung in confluxius ändert in Home Assistant nur den Namen, die Entität und ihr Verlauf bleiben. Alle Entitäten erscheinen vorerst als Sensoren; Schalter zeigen `on`/`off`, Text wird auf 255 Zeichen gekürzt, Tasten (`button`) erscheinen nicht. Eine Energie-Entität mit dem Wertverhalten `measurement` bekommt kein `state_class` (Home Assistant lehnt diese Paarung ab). Ebenso bekommt eine Entität der Klasse `other` ohne Einheit kein `state_class`, weil ihr Wert auch ein Wahrheitswert oder Text sein kann (Eingänge, Zustände), den Home Assistant mit `state_class` als „nicht verfügbar“ zeigen würde; passt die Einheit nicht zur Klasse, entfällt die `device_class`. Der Leistungsfaktor (Klasse `power_factor`) erscheint mit der gleichnamigen `device_class` und Statistik; Messwerte der Klasse `other` in `VA` und `var` bekommen `apparent_power` und `reactive_power`.

**Verfügbarkeit.** Eine Entität ist in Home Assistant verfügbar, wenn confluxius läuft (Status-Thema `online`) und ihr Wert gültig ist. Fällt confluxius aus, setzt der Broker über den Last Will alle Entitäten auf „nicht verfügbar“; ist ein einzelner Wert ungültig (veraltet, unplausibel, Gerät weg), nur diese Entität. Home Assistant zeigt so nie einen ungültigen Wert als gültig.

**Neustart von Home Assistant.** Meldet Home Assistant auf dem Birth-Thema `online`, wartet das Plugin zufällig bis zu 15 s und sendet dann alle Beschreibungen und Werte neu. Verweigert der Broker das Abonnement des Birth-Themas (etwa wegen seiner Zugriffsregeln), versucht das Plugin es alle 30 s erneut und warnt nur beim ersten Mal (`subscription to <thema> ended: <code>`), bis wieder eine Nachricht kommt. Nach jedem Verbinden mit dem Broker ebenso, erst die Beschreibungen, dann die Werte.

**Neue, umbenannte und wegfallende Entitäten.** Neue Geräte und Entitäten erscheinen von selbst, geänderte Namen und Gerätedaten werden nachgesendet. Das Plugin **entfernt nie etwas in Home Assistant**: Eine Entität, die in confluxius deaktiviert, über `exclude` abgewählt oder mit ihrem Gerät entfernt wird, bleibt in Home Assistant stehen und wird „nicht verfügbar“, mit Verlauf und Dashboards. Nach jedem Verbinden liest das Plugin 30 Sekunden lang die gehaltenen Beschreibungen seiner `node_id` aus früheren Läufen und setzt Entitäten, die es nicht mehr liefert, auf „nicht verfügbar“; Entitäten, deren Gerät sich noch nicht gemeldet hat (bei einer Auswahl nach Integration oder Gerät), bleiben dabei unberührt, bis ihr Gerät bekannt ist, höchstens 5 Minuten nach dem Start; meldet es sich bis dahin nicht oder ist es nicht ausgewählt, werden sie „nicht verfügbar“. Eine Beschreibung geht nur dann erneut hinaus, wenn sich ihr Inhalt ändert. Wer eine solche Entität loswerden will, löscht sie in Home Assistant (beim MQTT-Gerät „Löschen“); das Plugin sendet sie danach nicht wieder, solange confluxius sie nicht mehr liefert.

Eine Auswahl je Ziel (`export_selection`, siehe „MQTT-Export“) gilt auch hier. Abgewähltes wird in Home Assistant „nicht verfügbar“ und bleibt dort angelegt; neu Ausgewähltes wird beschrieben und mit seinem Stand gesendet.

Eine Entität, die confluxius weiter liefert, erscheint nach dem Löschen in Home Assistant beim nächsten Verbinden oder Neustart von Home Assistant wieder; wer sie dauerhaft nicht will, nimmt sie mit `exclude` heraus.

**`node_id` stabil halten.** Die Entitäten in Home Assistant hängen an der `node_id`. Wird sie geändert oder die Instanz umbenannt (die Vorgabe leitet sich aus der Instanzkennung ab), legt das Plugin alle Geräte unter der neuen Kennung neu an; die alten bleiben in Home Assistant stehen und zeigen ihre letzten Werte weiter als gültig an, weil das Plugin nur seine eigene `node_id` abgleicht. Nach einer solchen Änderung die alten Geräte in Home Assistant löschen.

Die Zähler der Instanz stehen in der Status-API unter `counters`: die fünf des MQTT-Exports und dazu `descriptions` (gesendete Beschreibungen) und `unavailable` (als nicht verfügbar gemeldete Entitäten).

### OpenWeatherMap (Wettervorhersage)

Das mitgelieferte Plugin `openweathermap` holt die 5-Tage-Vorhersage (3-Stunden-Schritte) von [OpenWeatherMap](https://openweathermap.org) und legt sie als **Reihen** ab (siehe „Reihen“). Es liest nur; ein Konto mit dem kostenlosen Tarif und seinem API-Schlüssel genügt. Verwendet wird die klassische Schnittstelle 2.5 (`/data/2.5/forecast`), nicht „One Call 3.0“ (dafür braucht der Schlüssel ein eigenes Abonnement).

```yaml
# confluxius.yaml
resources:
  - id: owm
    kind: http
    host: api.openweathermap.org
    port: 443
    tls: true
    adapter: http
    response_timeout_seconds: 10
integrations:
  - id: wetter
    plugin: openweathermap
    connection: {resource: owm}
    settings:
      appid: !secret owm_key
      location_id: "2950159"   # oder latitude und longitude
      interval_hours: 6
      horizon_hours: 24
```

```yaml
# secrets.yaml
owm_key: "ihr-api-schluessel"
```

- **Ort**, in dieser Reihenfolge: `location_id` (die numerische Stadt-ID von openweathermap.org, in Anführungszeichen: `"2950159"`; ohne sie liest YAML eine Zahl, und die Prüfung lehnt sie ab), sonst `latitude` und `longitude` (beide zusammen), sonst der **Standort der Anlage** (Breite und Länge in der Konfiguration unter `location`). `location_id` zusammen mit `latitude` oder `longitude` ist ein Konfigurationsfehler (die Koordinaten sind dann nicht anwendbar, die Instanz startet nicht). Ist nur eine der beiden Koordinaten gesetzt, gilt der Ort als nicht angegeben, und die Anlage springt nicht ersatzweise ein. Ist keine der drei Angaben vorhanden, scheitert die Instanz sofort mit `location_required` (ein leerer Schlüssel mit `appid_required`), ohne Wiederholungen.
- `interval_hours` (Vorgabe 6, 1 bis 24): Die Vorhersage ändert sich langsam, einige Abrufe am Tag genügen und bleiben weit unter dem Anfragelimit des kostenlosen Tarifs. `horizon_hours` (Vorgabe 24, 3 bis 120): so weit voraus werden Werte gespeichert.
- **Als Gerät „Wetter“:** Die Instanz meldet zusätzlich ein Gerät „Wetter“ an, das in der Geräteliste steht. Die Zeile zeigt als Voreinstellung die Temperatur; Luftfeuchte, Bewölkung, Windgeschwindigkeit und Regenwahrscheinlichkeit lassen sich im Bearbeiten-Dialog unter „Angezeigte Werte“ dazuwählen. Der Wert ist der der laufenden oder, falls die Vorhersage erst mit dem nächsten Abschnitt beginnt (so liefert es OpenWeatherMap), der des nächsten 3-Stunden-Abschnitts (zu jeder vollen dritten Stunde UTC neu bestimmt); die Reihen bleiben die Quelle. Ist der letzte erfolgreiche Abruf doppelt so lange her wie das Abrufintervall, zeigt das Gerät keinen Wert mehr, statt eine veraltete Vorhersage als aktuell auszugeben.
- **Einrichten im Assistenten:** „Gerät hinzufügen“ → „OpenWeatherMap“ → API-Schlüssel (und, falls gewünscht, Orts-ID oder eigene Koordinaten; leer = Standort der Anlage) → Test → Name. Eine Verbindungsfrage gibt es nicht. Der Test macht eine echte Anfrage und meldet einen falschen Schlüssel, einen unbekannten Ort oder einen fehlenden Standort in verständlichen Worten, bevor etwas angelegt wird. Der Schlüssel landet in der Geheimnisdatei (`<Kennung>_appid`), nicht in der Konfiguration. Das YAML oben ist der Weg ohne Assistenten und bleibt gleichwertig.
- **Reihen** (Schlüssel `<Instanz>/<name>`, Auflösung 3 Stunden, Einheiten in Metrik): `temperature` (°C), `humidity` (%), `clouds` (Bewölkung, %), `wind_speed` (m/s) und `precipitation_probability` (%; die Schnittstelle liefert 0 bis 1, das Plugin rechnet mit 100 um). Der laufende 3-Stunden-Abschnitt gehört dazu, solange er nicht vorbei ist. Ändert sich die Vorhersage zwischen zwei Abrufen, entsteht eine neue Version; sonst wird nichts geschrieben.
- **Ablesen:** `GET /api/v1/series/wetter/temperature` (und die anderen vier). Strahlung liefert die Schnittstelle nicht; für eine PV-Schätzung ist die Bewölkung der nächstliegende Wert.
- **Fehler:** Das Plugin meldet je Art einmal im Log `openweathermap failed: <Code>` (`unauthorized` bei falschem Schlüssel, `location_not_found`, `status_<n>`, `invalid_response`, `no_forecast_points` oder ein Verbindungscode) und versucht es nach fünf Minuten erneut; scheitert es wieder, verdoppelt sich die Pause (10, 20, 40 Minuten …) bis zum eingestellten Takt. Bei `status_429` (Anfragelimit) und `status_503` wartet es mindestens so lange, wie der Server mit `Retry-After` verlangt (höchstens eine Stunde). Nach einem erfolgreichen Abruf gilt wieder der eingestellte Takt. Der Schlüssel steht nie im Log. Zähler `requests`, `published`, `unchanged`, `errors` stehen im Plugin-Status.
- **Verschlüsselung:** Die Ressource braucht `tls: true`. Ohne TLS geht der API-Schlüssel im Klartext über das Netz (Vorgabe der Ressource ist `tls: false`).
- Die Reihen brauchen `storage.series.enabled: true` (Vorgabe); ohne sie scheitert jedes Veröffentlichen mit `series_unavailable`.

### aWATTar (Strompreise)

Das mitgelieferte Plugin `awattar` holt die **Börsenstrompreise** der nächsten Stunden von [aWATTar](https://www.awattar.de) (Deutschland, `api.awattar.de`) oder [aWATTar Österreich](https://www.awattar.at) (`api.awattar.at`). Es braucht weder Konto noch Schlüssel und liest nur. Geholt wird `/v1/marketdata` mit Start und Ende des gewünschten Zeitraums.

```yaml
# confluxius.yaml
resources:
  - id: boerse
    kind: http
    host: api.awattar.de        # Österreich: api.awattar.at
    port: 443
    tls: true
    adapter: http
    response_timeout_seconds: 10
integrations:
  - id: strom
    plugin: awattar
    connection: {resource: boerse}
    settings:
      surcharge_ct: 12.5   # Aufschlag netto in ct/kWh, auch negativ
      vat_percent: 19      # Mehrwertsteuer in %, Vorgabe 0 (Österreich: 20)
      interval_hours: 6
      horizon_hours: 24
```

- **Preis, Aufschlag und Mehrwertsteuer:** Die Börse nennt den Preis in Eur/MWh, **netto** (ohne Mehrwertsteuer, Netzentgelte und Aufschläge des Anbieters). Das Plugin rechnet in **ct/kWh** um und bildet `(Eur/MWh ÷ 10 + surcharge_ct) × (1 + vat_percent ÷ 100)`. Der **Aufschlag** `surcharge_ct` (Vorgabe 0, von −100 bis 100; negative Werte sind erlaubt) ist ein **Nettobetrag**; einen Bruttobetrag teilen Sie vorher durch 1,19 (19 %) oder 1,20 (20 %). Die **Mehrwertsteuer** `vat_percent` (Vorgabe 0, von 0 bis 100; Deutschland 19, Österreich 20) gilt für Börsenpreis und Aufschlag zusammen. Mit Aufschlag 0 und Mehrwertsteuer 0 erhalten Sie den reinen Börsenpreis. Ist die Summe negativ, bleibt sie auch mit Steuer negativ; gerundet wird nicht.
- **Steuer bisher im Aufschlag eingerechnet?** Frühere Fassungen empfahlen, die Mehrwertsteuer näherungsweise in den Aufschlag einzurechnen. Nehmen Sie sie dort zuerst heraus, bevor Sie `vat_percent` setzen, sonst wird sie doppelt gerechnet.
- **Nach einer Änderung:** Neue Werte für Aufschlag oder Mehrwertsteuer gelten ab dem Abruf, mit dem die Instanz nach der Änderung wieder anläuft. Die geänderten Preise werden als neue Version der Reihe gespeichert; frühere Versionen und bereits aufgezeichnete Gerätewerte werden nicht umgerechnet. Die Einheit bleibt `ct/kWh`, am Wert selbst ist also nicht erkennbar, ob er mit Steuer gerechnet wurde.
- **Abruf:** Alle `interval_hours` (Vorgabe 6, 1 bis 24); `horizon_hours` (Vorgabe 24, 3 bis 48) legt fest, wie weit voraus gefragt wird. Die Preise des nächsten Tages erscheinen laut Anbieter gegen 14 Uhr (Ortszeit Deutschland und Österreich). Fehlen sie noch, fragt confluxius zwischen 13 und 16 Uhr zusätzlich alle 30 Minuten nach (höchstens sechsmal am Tag), bis sie da sind. Bei den Vorgaben sind das etwa 10 Abrufe am Tag; der Anbieter nennt keine feste Grenze, ein Beispiel der Fehlermeldung erwähnt 100 Abrufe am Tag (nicht belegt). Nach einem Fehler wartet das Plugin eine Viertelstunde, bei der Antwort 429 (zu viele Anfragen) mindestens so lange, wie der Anbieter mit `Retry-After` verlangt (höchstens eine Stunde).
- **Reihe:** `<Instanz>/price` (Auflösung 1 Stunde, Einheit `ct/kWh`) mit allen geholten Stunden. Fehlt eine Stunde in der Antwort, gibt es für sie keinen Wert (kein Ersatzwert). Ablesen: `GET /api/v1/series/strom/price`.
- **Als Gerät „Strompreis“:** Die Instanz meldet ein Gerät „Strompreis“ mit vier Werten an: *Strompreis jetzt*, *nächste Stunde*, *Niedrigster* und *Höchster Strompreis* (die beiden letzten über die noch kommenden Stunden des geholten Zeitraums). Die Zeile zeigt „jetzt“ und „nächste Stunde“; die anderen lassen sich im Bearbeiten-Dialog unter „Angezeigte Werte“ dazuwählen. Zu jeder vollen Stunde (UTC) werden die Werte ohne neuen Abruf nachgeführt. Ist der letzte erfolgreiche Abruf doppelt so lange her wie das Abrufintervall, zeigt das Gerät nichts mehr, statt einen veralteten Preis als aktuell auszugeben. Fehlt die laufende Stunde in der Liste, hat „jetzt“ keinen Wert.
- **Einrichten im Assistenten:** „Gerät hinzufügen“ → „aWATTar“ → Land (Deutschland oder Österreich) → Aufschlag, Mehrwertsteuer, Abrufintervall und Zeitraum → Test (eine echte Anfrage) → Name. Aufschlag und Mehrwertsteuer lassen sich später im Bearbeiten-Dialog unter „Einstellungen“ ändern.
- **Fehler:** Das Plugin meldet je Art einmal im Log `awattar failed: <Code>` (`rate_limited`, `status_<n>`, `invalid_response`, `no_prices` oder ein Verbindungscode). Zähler `requests`, `published`, `unchanged`, `errors` stehen im Plugin-Status.
- **Verschlüsselung:** Die Preise sind öffentlich; `tls: true` bleibt trotzdem richtig, damit niemand die Antwort verfälschen kann.
- Die Reihe braucht `storage.series.enabled: true` (Vorgabe).

### Mehrere Verbindungen

`connections` (Vorgabe 1, höchstens 16) legt fest, wie viele Anfragen die Plattform gleichzeitig an dieselbe Ressource schickt. Die Vorgabe 1 ist für die meisten Geräte richtig: Eingebaute Webserver und WLAN-Module vertragen oft nur eine Verbindung, und parallele Anfragen führen zu Fehlern. Mehr Verbindungen sind für `tcp` (Modbus TCP direkt am Gerät) und `http` erlaubt; für `serial`, `serial_stream`, `mqtt` und einen seriellen Bus hinter einem Netzwerkadapter (`tcp` mit `serial_bus: true` oder `adapter: modbus_rtu`) ist `connections` größer 1 der Konfigurationsfehler `connections_not_allowed`.

- Jede Verbindung hat ihren eigenen Zustand. Bei `http` meldet sich deshalb **jede Verbindung selbst an**: Ein Cookie oder eine Nonce der ersten Verbindung gilt nicht für die zweite.
- `min_pause_seconds` und die Sperre je Gerät gelten je Gerät über alle Verbindungen.
- **Fällt eine Verbindung aus**, fällt die ganze Ressource aus: Wartende und laufende Transaktionen erhalten `resource_unavailable`, alle Verbindungen werden geschlossen und gemeinsam neu geöffnet. Scheitert das Öffnen einer Verbindung, werden die schon geöffneten wieder geschlossen und der Versuch wiederholt.

### Abschnitt `connection` einer Integration

Eine Integration, die mit einem Gerät über eine Ressource spricht, bekommt zusätzlich das Objekt `connection`:

```yaml
integrations:
  - id: zaehler_haus
    plugin: bus_load
    connection:
      resource: bus1
      address: 3
      response_timeout_seconds: 2.0
      min_pause_seconds: 0.5
```

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `resource` | leer | Kennung einer Ressource unter `resources`. Ohne Angabe hat die Integration keine Verbindung; verlangt sie dennoch `context.connection()`, scheitert das mit `no_connection` |
| `address` | leer | Adresse des Geräts an dieser Ressource, Zahl oder Text. Beim Modbus-Adapter ist es die Einheitenkennung 1 bis 247; ohne Angabe lehnt er jede Transaktion mit `invalid_address` ab. Bei `http` ist keine Adresse nötig (`connection: {resource: dev1}`); mehrere Integrationen ohne `address` an derselben Ressource meldet die Prüfung als `duplicate_address`. Mehrere Integrationen an einem HTTP-Gerät bekommen je eine eigene Textadresse (etwa `address: pv` und `address: zaehler`); der Adapter `http` wertet sie nicht aus. Die Sperre nach wiederholten Fehlern und `min_pause_seconds` gelten dann für jede Integration einzeln. An einer `mqtt`-Ressource ist keine Adresse nötig, und mehrere Integrationen dürfen ohne Adresse daneben liegen |
| `response_timeout_seconds` | die der Ressource | Eigene Antwortfrist für dieses Gerät, wenn es langsamer ist als der Rest am Bus (0,01 bis 60) |
| `min_pause_seconds` | leer | Mindestabstand zwischen dem Ende einer Transaktion dieses Geräts und dem Beginn der nächsten (0 bis 60); für Geräte, die nach einer Anfrage Zeit brauchen. Leer heißt: die Pause aus dem Profil der Variante (zum Beispiel 0,85 s beim Growatt), sonst 0; eine Zahl im Eintrag, auch 0, gilt vor dem Profil |

Die Konfigurationsprüfung (`confluxius --check-config`) meldet:

- `required_for_kind`: `device` bei `serial` und `serial_stream`, `host` bei `tcp`, `http` und `mqtt`, `adapter` bei `serial`, `tcp`, `http` und `mqtt` fehlt;
- `duplicate_id`: eine Kennung kommt unter `resources` zweimal vor;
- `duplicate_endpoint`: zwei Einträge zeigen auf denselben Anschluss;
- `unknown_resource`: `connection.resource` nennt keine eingerichtete Ressource;
- `duplicate_address`: zwei Integrationen verwenden dieselbe Adresse an derselben Ressource;
- `connections_not_allowed`, `requires_tls`, `tls_conflict`, `requires_username` und `unsupported_host`: siehe die Abschnitte oben.

Der Adapter einer Ressource muss zu den Adaptern passen, die das Manifest des Plugins unter `adapters` nennt. Ist der Adapter nicht verfügbar oder passt er nicht, steht ein Eintrag im Log (`adapter_unavailable` oder `adapter_mismatch`), und die Integration hat keine Verbindung. Eine `mqtt`-Ressource, deren Adapter fehlt oder keinen Broker-Client anbietet, wird beim Start abgelehnt (`resource broker1 rejected: adapter_unavailable`).

### Stabile Namen und doppelte Anschlüsse

- **Linux:** Verwenden Sie Pfade unter `/dev/serial/by-id/…`. Sie bleiben gleich, wenn der Adapter an einem anderen USB-Anschluss steckt oder die Reihenfolge der Geräte beim Start wechselt. Bei `/dev/ttyUSB0`, `/dev/ttyACM0` und ähnlichen nummerierten Pfaden schreibt die Plattform beim Anlegen eine Warnung ins Log (`uses an unstable device path`), denn ein anderer Adapter kann morgen unter derselben Nummer erscheinen. Das Dienstkonto braucht Zugriffsrechte auf die Schnittstelle, auf Raspberry Pi OS meist die Mitgliedschaft in der Gruppe `dialout`.
- **Windows:** `device: COM3`. Auch `\\.\COM12` (nötig ab `COM10`) ist erlaubt. Zusätzlich kann `hardware_id` die Hardware-Kennung des Adapters nennen (den Wert nehmen Sie aus dem Geräte-Manager), damit zwei Einträge für denselben Adapter auch bei geändertem Anschlussnamen auffallen.
- **Sperre:** Die Plattform öffnet eine serielle Schnittstelle exklusiv (unter Linux mit `flock` und `TIOCEXCL`, unter Windows mit `dwShareMode = 0`). Ein zweites Programm auf derselben Schnittstelle fällt damit auf, statt den Bus zu stören.
- **Doppelte Endpunkte:** Die Konfigurationsprüfung (`duplicate_endpoint`) behandelt Gerätenamen wie unter Windows, auch unter Linux: ohne Unterschied der Schreibweise und ohne den Präfix `\\.\`. `/dev/ttyUSB0` und `/dev/ttyusb0` gelten daher als gleich, obwohl sie unter Linux verschiedene Dateien wären. Das ist beabsichtigt, weil die Konfigurationsdatei zwischen Systemen wandern kann. Ebenso gelten TCP-, HTTP- und MQTT-Einträge mit gleichem Host (ohne Beachtung der Schreibweise) und gleichem Port (bei `http` zählt der Vorgabeport 80 bzw. 443, bei `mqtt` 1883 bzw. 8883) als doppelt, und zwei Einträge mit derselben `hardware_id`. Ausgenommen sind mehrere MQTT-Einträge untereinander: Sie dürfen denselben Broker nennen, jeder ist ein eigener Client (etwa ein Exporter mit eigenem Status-Thema); ein MQTT-Eintrag und ein TCP- oder HTTP-Eintrag auf demselben Anschluss gelten weiter als doppelt. Beim Start löst die Plattform zusätzlich einen symbolischen Link auf sein Ziel auf; zeigen zwei Pfade auf dieselbe Schnittstelle, wird der zweite Eintrag mit `duplicate_resource` im Log abgelehnt und der erste läuft weiter.

### Verhalten im Betrieb

**Reihenfolge und Wartezeit.** Transaktionen haben vier Prioritäten: `CONTROL` vor `MANUAL` vor `SCHEDULED` (regelmäßiges Lesen) vor `MAINTENANCE`. Innerhalb einer Stufe kommen die Geräte reihum dran. Wer länger als `queue_timeout_seconds` wartet, bricht ab: bei `SCHEDULED` und `MAINTENANCE` mit `overdue` (die Plattform zählt es als `dropped_overdue`; der nächste Takt versucht es ohnehin neu), bei `CONTROL` und `MANUAL` mit `queue_timeout`.

**Sperre je Gerät.** Scheitern `failures_before_block` Transaktionen eines Geräts hintereinander (Zeitüberschreitung der Antwort oder fehlerhafter Rahmen), sperrt die Plattform das Gerät für `device_retry_initial_seconds`. Jeder weitere Fehler verdoppelt die Sperre bis `device_retry_max_seconds`; ein Erfolg hebt sie auf. Während der Sperre antworten `SCHEDULED` und `MAINTENANCE` sofort mit `device_blocked`, ohne den Bus zu belegen; `CONTROL` und `MANUAL` laufen weiter, damit ein Bediener ein Gerät gezielt erreichen kann. Mit dem Sperren wechselt die Erreichbarkeit des Geräts zu `offline`; das ist ein Fehlerereignis und eine Warnung im Log (`device … is offline`). Mit dem nächsten Erfolg ist das Gerät wieder `online`. Eine Abwesenheit zu erwarteten Zeiten (z. B. ein Wechselrichter nachts, Erreichbarkeit `expected_offline`) stellen Sie mit `availability` ein (siehe „Nachts erwartet offline“).

**Ausfall der Ressource.** Verschwindet die Schnittstelle (USB-Adapter gezogen) oder bricht die TCP-Verbindung ab, wird die Ressource `failed`: Wartende und neue Transaktionen erhalten `resource_unavailable`, im Log steht nur Ressource und Fehlertyp (`resource bus1 failed: OSError`), nie ein Pfad oder Betriebssystemtext. Die Plattform schließt den alten Zugang und öffnet neu, nach 5 s, dann 10, 20 … bis höchstens 300 s, bei `http` (Geräte im LAN) bis höchstens 30 s (`reopen_initial_seconds`, `reopen_max_seconds`); gelingt es, steht `resource bus1 reopened` im Log und die Transaktionen laufen wieder. Lässt sich eine Ressource schon beim Start nicht öffnen, startet die Plattform trotzdem und versucht es mit demselben wachsenden Abstand weiter.

**Verspätete Antworten.** Nach einer Zeitüberschreitung oder einem abgebrochenen Telegramm verwirft die Plattform alles, was noch auf der Leitung ankommt, bevor das nächste Telegramm gesendet wird. Die späte Antwort eines Geräts landet so nie als Wert beim nächsten.

**Datenstrom (`serial_stream`).** Eine Ressource dieser Art gehört einem Gerät, das ohne Anfrage sendet (etwa ein Zähler mit Schnittstelle nach IEC 62056). Es gibt keine Warteschlange und keine Transaktion; genau ein Plugin liest den Datenstrom, ein zweites erhält `stream_busy`. Liest das Plugin zu langsam, hält die Plattform bis zu 64 Blöcke vor und verwirft danach den ältesten. Kommt `absence_seconds` lang kein Byte, wechselt die Erreichbarkeit zu `offline` (mit Ereignis und Warnung im Log), mit dem nächsten Byte wieder zu `online`. Fällt die Ressource selbst aus (Öffnen scheitert, Schnittstelle verschwindet), meldet sie das Gerät sofort `offline`. Ob ein Telegramm *gültig* ist, prüft das Plugin des Zählers, nicht die Ressource.

**Stoppen.** Beim Stoppen der Plattform lehnt die Ressource neue Transaktionen ab (`closed`); ein laufendes Telegramm darf noch enden, dann schließt die Schnittstelle. Eine lange serielle Lesung wird abgebrochen, sodass die Plattform innerhalb der Stoppfrist endet. Der Ressourcenmanager bekommt dafür die Stoppfrist abzüglich der halben Reserve, damit die Datenbank auch bei einem hängenden Zugang noch sauber schließt.

### Messwerte der Kommunikation

Gibt es Ressourcen, enthält `metrics.json` zusätzlich `bus_transactions` (Zahl der abgeschlossenen Transaktionen aller Ressourcen seit dem Start) und `resources`, je Ressource `id`, `status` (`closed`, `open`, `failed`), `waiting` (Zahl der Wartenden), `dropped_overdue`, `transactions` (abgeschlossene Transaktionen dieser Ressource seit dem Start), `connections` (Zahl der Verbindungen), `messages` (bei `mqtt` die empfangenen Nachrichten seit dem Start, jede einmal gezählt, auch wenn mehrere Integrationen sie bekommen; bei `serial_stream` die an den Leser übergebenen Blöcke; sonst 0), `sent` (bei `mqtt` die gesendeten Veröffentlichungen: QoS 0 nach dem Schreiben, QoS 1 nach der Bestätigung; sonst 0) und `dropped` (bei `mqtt` die wegen voller Warteschlangen verworfenen und die überlesenen übergroßen Nachrichten; bei `serial_stream` die verworfenen Blöcke).

### Beispiel mit dem Simulator

Ohne Hardware lässt sich ein Modbus-Gerät mit dem Simulator nachbilden, der zur Plattform gehört (`confluxius.simulator`). Er ist ein Werkzeug für Tests und Messungen und kein Teil des Betriebs.

Modbus RTU über TCP, wie ein Netzwerkadapter vor einem Bus mit 2400 Baud, Einheit 1 mit 200 Halteregistern:

```
python -m confluxius.simulator tcp --port 1502 --rtu --units 1 --registers 200 --baud 2400
```

Er schreibt eine Zeile `{"host": "127.0.0.1", "port": 1502, "rtu": true}` und wartet, bis er mit Strg+C beendet wird. Ohne `--rtu` spricht er Modbus TCP, ohne `--baud` antwortet er ohne Verzögerung durch die Übertragung. Weitere Optionen: `--units 1,2,3` (mehrere Einheiten), `--delay SEKUNDEN` (Verzögerung jeder Antwort), `--host`. Jedes Register enthält seine eigene Nummer als Wert. Mit `--values DATEI` überschreibt man einzelne Werte (für `tcp` und `pty`); die Datei ist YAML mit den Tabellen `holding`, `input`, `coil` und `discrete`, jeweils Adresse zu Wert (Register 0 bis 65535, Bits `true`/`false`), und gilt für alle Einheiten:

```yaml
holding: {30775: 500, 30776: 1, 40100: 1000}
```

Eine ungültige oder fehlende Datei beendet den Simulator mit einer Fehlermeldung.

HTTP-Gerät mit Anmeldung (Vorgabe: Benutzer `admin`, Passwort `secret`):

```
python -m confluxius.simulator http --port 8081 --auth digest
```

Er schreibt eine Zeile `{"host": "127.0.0.1", "port": 8081, "tls": false}` und beantwortet `GET /status` mit einem JSON-Dokument (`counter`, `power_w`), `GET /big?bytes=N` mit N Bytes und `POST /login` mit einem Cookie. Optionen: `--host`, `--auth none|basic|digest` (Vorgabe `none`), `--user`, `--password`, `--close-after N` (schließt die Verbindung nach N Antworten), `--delay SEKUNDEN`, `--tls-cert DATEI` und `--tls-key DATEI` (HTTPS).

MQTT-Broker mit Anmeldung, der jede Sekunde eine laufende Zahl auf `load/tick` veröffentlicht:

```
python -m confluxius.simulator mqtt --port 1883 --user admin --password secret --tick load/tick:1
```

Er schreibt eine Zeile `{"host": "127.0.0.1", "port": 1883, "tls": false}`. Er beherrscht MQTT 3.1.1 mit QoS 0 und 1, Platzhaltern und gehaltenen Nachrichten und schickt jede Nachricht einmal je Client, auch wenn mehrere Abonnements des Clients passen. Optionen: `--host`, `--user` und `--password` (ohne beide nimmt er jede Anmeldung an), `--tick THEMA:SEKUNDEN` (mehrfach möglich), `--refuse N` (lehnt jede Anmeldung mit Rückgabecode N ab), `--silent` (antwortet nach der Anmeldung nicht mehr, für Tests des Keepalive), `--tls-cert DATEI` und `--tls-key DATEI`. Abonnements auf Themen unter `refuse/` lehnt er ab.

Unter Linux bildet der Modus `pty` eine serielle Schnittstelle als Pseudoterminal nach:

```
python -m confluxius.simulator pty --baud 2400 --units 1,2,3 --registers 200
```

Er schreibt `{"path": "/dev/pts/…"}`; dieser Pfad ist das `device` einer `serial`-Ressource mit derselben `baudrate`. Unter Windows meldet er, dass der Modus ein POSIX-System braucht.

Dazu die Konfiguration, die die Plattform an den TCP-Simulator hängt:

```yaml
plugins:
  search_paths: [/pfad/zum/quellverzeichnis/examples/plugins]
web:
  enabled: false
resources:
  - id: bus1
    kind: tcp
    host: 127.0.0.1
    port: 1502
    adapter: modbus_rtu
    response_timeout_seconds: 1.0
integrations:
  - id: last_1
    plugin: bus_load
    settings:
      count: 20
      blocks: 1
      interval_seconds: 5
    connection:
      resource: bus1
      address: 1
```

Dazu die Konfiguration für das HTTP-Gerät (Simulator auf Port 8081; in `secrets.yaml` steht `dev1_password: secret`):

```yaml
plugins:
  search_paths: [/pfad/zum/quellverzeichnis/examples/plugins]
web:
  enabled: false
resources:
  - id: dev1
    kind: http
    host: 127.0.0.1
    port: 8081
    adapter: http
    response_timeout_seconds: 5
    username: admin
    password: !secret dev1_password
integrations:
  - id: http_1
    plugin: http_load
    settings:
      path: /status
      field: power_w
      interval_seconds: 5
    connection:
      resource: dev1
```

Schließlich ein Profilgerät gegen den Simulator (Modbus TCP, Werte aus der Datei oben, gespeichert als `werte.yaml`). Der Simulator startet mit `python -m confluxius.simulator tcp --port 1502 --values werte.yaml`:

```yaml
plugins:
  search_paths: [/pfad/zum/quellverzeichnis/examples/plugins]
resources:
  - id: sim
    kind: tcp
    host: 127.0.0.1
    port: 1502
    adapter: modbus_tcp
    response_timeout_seconds: 1.0
integrations:
  - id: dev
    plugin: example_device
    profile: ex_1000
    variant: modbus
    settings: {serial: sn1, interval_seconds: 5}
    connection: {resource: sim, address: 1}
```

Nach etwa fünf Sekunden zeigt `GET /api/v1/states` für `ac_power` den Wert `5000` (Rohwert 500 mal 10 hoch 1), und `GET /api/v1/devices/{uid}/diagnostics` die Stufen.

### Testplugin `bus_load`

Das Plugin `bus_load` unter `examples/plugins/bus_load` liest in festem Takt Blöcke von Halteregistern (`start`, `count` je Block bis 125, `blocks`, `interval_seconds`) und veröffentlicht den ersten Wert jedes Blocks als Entität eines Geräts „Bus load“. Es erzeugt absichtlich Busverkehr, damit sich die Kommunikationsschicht unter Last messen lässt. **Es gehört in keine echte Installation:** Mit großem `count` und kleinem `interval_seconds` belegt es den Bus und das Gerät unnötig. Eingerichtet wird es wie `stall_test` über `plugins.search_paths`, dazu braucht es eine Ressource mit dem Adapter `modbus_rtu` oder `modbus_tcp` und eine `connection` (siehe das Beispiel oben).

### Testplugin `http_load`

Das Plugin `http_load` unter `examples/plugins/http_load` liest in festem Takt (`interval_seconds`, 1 bis 3600, Vorgabe 5) per `GET` das JSON-Feld `field` (Vorgabe `power_w`) vom Pfad `path` (Vorgabe `/status`) und veröffentlicht es als Entität eines Geräts „HTTP load“. Wie `bus_load` dient es nur dazu, die Kommunikationsschicht unter Last zu messen, und **gehört in keine echte Installation**. Eingerichtet wird es wie `bus_load` über `plugins.search_paths`; es braucht eine Ressource `kind: http` mit dem Adapter `http` und eine `connection` ohne `address` (siehe das Beispiel oben).

### Testplugin `mqtt_load`

Das Plugin `mqtt_load` unter `examples/plugins/mqtt_load` abonniert den Themenfilter `subscribe` (Pflicht, Platzhalter erlaubt), zählt alle Nachrichten und veröffentlicht den Zählerstand alle `interval_seconds` (Vorgabe 5) als Entität `received` eines Geräts. Ist `publish_topic` gesetzt, veröffentlicht es den Zählerstand zusätzlich mit QoS 1 auf dieses Thema. Passt das eigene `publish_topic` zum eigenen `subscribe`, zählt es seine Veröffentlichungen mit. Wie `bus_load` dient es nur dazu, die Kommunikationsschicht unter Last zu messen, und **gehört in keine echte Installation**. Es braucht eine Ressource `kind: mqtt` mit dem Adapter `mqtt`:

```yaml
resources:
  - id: broker1
    kind: mqtt
    host: 127.0.0.1
    adapter: mqtt
    response_timeout_seconds: 5
    username: admin
    password: !secret broker1_password
integrations:
  - id: mqtt1
    plugin: mqtt_load
    connection:
      resource: broker1
    settings:
      subscribe: load/tick
      publish_topic: load/out/mqtt1
  - id: mqtt2
    plugin: mqtt_load
    connection:
      resource: broker1
    settings:
      subscribe: "load/#"
```

## Neustart aus der Oberfläche

Wartet eine Änderung auf einen Neustart (zum Beispiel ein Wert in `confluxius.yaml`), steht auf jeder Seite der Weboberfläche oben eine Leiste mit dem Knopf „confluxius neu starten“, **wenn die Plattform als Dienst läuft** (`systemd`, Einheit `packaging/systemd/confluxius.service` mit `Restart=always`). Beim Start aus den Quellen oder aus einer Shell gibt es den Knopf nicht, die Leiste nennt dann nur, dass ein Neustart nötig ist: Ein Halt würde die Plattform nur beenden. Dann starten Sie sie wie gewohnt selbst neu (`python -m confluxius`). Geräte hinzufügen, ändern und entfernen braucht keinen Neustart, ebenso wenig das Speichern von Name, Sprache und Standort in den Stammdaten.

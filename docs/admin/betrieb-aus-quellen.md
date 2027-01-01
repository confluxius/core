# Betrieb aus den Quellen

Dieses Kapitel beschreibt, wie die Plattform aus den Quellen gestartet und betrieben wird, und dient danach als Nachschlagewerk für alle Einstellungen.

## Voraussetzungen

- Python 3.11 oder neuer
- Raspberry Pi 2: Raspberry Pi OS 32-Bit; Pakete kommen von piwheels
- Raspberry Pi 4: 64-Bit-System (geprüft mit Debian 13); Pakete kommen von PyPI
- Laufzeitabhängigkeiten: PyYAML, `packaging`, Starlette, uvicorn, h11 (HTTP-Client der Ressourcenart `http`) pyserial (diese reines Python), psutil (für die Systemwerte der Übersicht) und `cryptography` (für die verschlüsselte Sicherung); die beiden letzten sind kompilierte Erweiterungen, für die es unter Linux und beim Pi 2 über piwheels fertige Pakete gibt. `pip install` richtet alles ein. Starlette und uvicorn bringen ihrerseits `anyio`, `idna`, `typing_extensions` und `click` mit, ebenfalls reines Python und in derselben Umgebung wie die Plugins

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

**Wichtig für Automationen:** Eine Regel steht entweder in der Datei **oder** in `config.db`, nie in beiden. Steht der Abschnitt `automations` in `confluxius.yaml`, gehört er der Datei; die Oberfläche zeigt die Regeln dann nur an und ändert sie nicht. Die eingebaute Sicherung enthält beides, `config.db` und `confluxius.yaml`, dazu `secrets.yaml` (siehe [Sicherung: technische Einzelheiten](sicherung-technik.md)).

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

Zugangsdaten stehen nie in `confluxius.yaml`, sondern in `secrets.yaml` im selben Verzeichnis und werden mit `!secret name` eingebunden. Die Plattform beschränkt die Rechte dieser Datei beim Start auf das Dienstkonto.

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

Das Startskript `confluxius` entsteht bei der Installation im Verzeichnis `bin` der virtuellen Umgebung; `python -m confluxius` bewirkt dasselbe.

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

### Was der Dienst nicht darf

Die Unit schränkt den Dienst ein, damit eine Lücke in confluxius oder in einem Plugin möglichst wenig anrichten kann: keine zusätzlichen Rechte, Systemordner (`/usr`, `/boot`, `/etc`) nur lesend, ein eigenes `/tmp`. Schreiben darf er in `/etc/confluxius`, `/var/lib/confluxius` und überall sonst, wo das Dienstkonto Schreibrechte hat, zum Beispiel in den Ordner für die Sicherungen auf einem USB-Stick oder Netzlaufwerk. `/tmp` taugt nicht als Ziel für Sicherungen.

Die mitgelieferten [Bluetooth-Akkus](bluetooth.md) laufen damit. Braucht ein eigenes Plugin mehr, zum Beispiel direkten Zugriff auf Bluetooth oder CAN, ändern Sie nicht die Unit selbst, denn ein Update überschreibt sie. Legen Sie mit `sudo systemctl edit confluxius` eine Ergänzung an und starten Sie den Dienst neu:

```
[Service]
RestrictAddressFamilies=AF_BLUETOOTH AF_CAN
```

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

**Ersteinrichtung.** Wer mit dem Linux-Archiv installiert, legt den ersten Benutzer schon bei der Abfrage von `install.sh` an (siehe [Installation](installation.md)); das Folgende gilt, solange es noch keinen gibt. Statt den ersten Benutzer anzulegen, kann man dabei auch eine Sicherung einspielen (siehe „Wiederherstellen“ in [Sicherung: technische Einzelheiten](sicherung-technik.md)). Solange kein Benutzer existiert, legt jeder Start eine Datei `setup-code.txt` im Datenverzeichnis an (Rechte 600 unter Linux) mit einem Einmalcode wie `K7M2-PX9R-W4TD`; das Log nennt nur den Pfad. Damit richten Sie den ersten Benutzer ein, auf dem Rechner selbst:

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

**Netzbindung.** Mit einem Benutzer darf `web.host` eine Adresse im Heimnetz sein (`192.168.1.20`) oder `0.0.0.0`/`::`. Das gilt nur für **vertrauenswürdige Heimnetze**: Es gibt keine Sperre von Konten, nur eine Bremse pro Adresse (nach zehn falschen Passwörtern oder Einmalcodes ein Versuch alle 30 Sekunden, Antwort `429 too_many_attempts` mit `Retry-After`; gelungene Versuche zählen nicht). Ein Anfrage-Body darf höchstens 1 MiB groß sein (`413 body_too_large`), ausgenommen das Hochladen einer Sicherung zum Wiederherstellen. Bei IPv6 zählt für die Bremse das /64-Netz, nicht die einzelne Adresse. Gleichzeitig offen sind höchstens 256 Verbindungen, davon 64 von einer Adresse (bei IPv6 von einem /64-Netz); weitere schließt die Plattform sofort und meldet `web_too_many_connections` im Log. Kommt der Kopf einer Anfrage nicht innerhalb von 10 Sekunden vollständig an oder bleibt ihr Body 30 Sekunden lang aus, schließt sie die Verbindung. Wer den Port ins Internet legt, tut das auf eigene Gefahr und sorgt selbst für die Sicherheit; für den Zugriff von außen gehört ein VPN (etwa WireGuard) vor das Heimnetz, für ein Zertifikat einer öffentlichen Stelle ein Proxy (z. B. nginx) davor. Die Bindung wirkt ab dem nächsten Start; Log und `health.auth` nennen `network_binding`. Fehlt der Benutzer oder ist `auth.db` nicht lesbar, fällt die Bindung auf `127.0.0.1` zurück (`binding_fallback`), die Messung läuft weiter, außer die Ersteinrichtung aus dem Netz ist eingeschaltet (siehe unten). Hat der Rechner die eingetragene Adresse nicht (eine Sicherung von einem anderen Gerät, oder das Netz ist beim Start noch nicht da), lauscht die Plattform auf allen Adressen (`0.0.0.0` beziehungsweise `::`) und meldet `web_host_absent` im Log, statt ohne Oberfläche zu laufen.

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

Mit Kommunikationsressourcen kommen `bus_transactions` und `resources` hinzu (siehe [Ressourcen und Verbindungen](ressourcen-und-verbindungen.md)).

## Weitere Themen

Die Einzelheiten stehen in eigenen Dateien:

- [Daten, Historie und Auswertung](daten-und-auswertung.md)
- [Steuerung und Befehle](steuerung.md)
- [Sicherung: technische Einzelheiten](sicherung-technik.md)
- [Plugins, Geräte und berechnete Werte](plugins-und-integrationen.md)
- [Ressourcen und Verbindungen](ressourcen-und-verbindungen.md)
- [Exporte und Internetdienste](exporte-und-dienste.md)
- [Testen mit dem Simulator](testen-mit-simulator.md)

## Neustart aus der Oberfläche

Wartet eine Änderung auf einen Neustart (zum Beispiel ein Wert in `confluxius.yaml`), steht auf jeder Seite der Weboberfläche oben eine Leiste mit dem Knopf „confluxius neu starten“, **wenn die Plattform als Dienst läuft** (`systemd`, Einheit `packaging/systemd/confluxius.service` mit `Restart=always`). Beim Start aus den Quellen oder aus einer Shell gibt es den Knopf nicht, die Leiste nennt dann nur, dass ein Neustart nötig ist: Ein Halt würde die Plattform nur beenden. Dann starten Sie sie wie gewohnt selbst neu (`python -m confluxius`). Geräte hinzufügen, ändern und entfernen braucht keinen Neustart, ebenso wenig das Speichern von Name, Sprache und Standort in den Stammdaten.

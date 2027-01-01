# Daten, Historie und Auswertung

Teil der Anleitung [Betrieb aus den Quellen](betrieb-aus-quellen.md), die Grundbetrieb, Konfiguration und Start beschreibt.

## Inhalt

- [Datenbank](#datenbank)
  - [Sicherung](#sicherung)
  - [Prüfung beim Start und beschädigte Datei](#prüfung-beim-start-und-beschädigte-datei)
  - [Zu neues Schema](#zu-neues-schema)
  - [Letzte Zustände](#letzte-zustände)
  - [Einstellungen](#einstellungen)
- [Historie (Rohwerte)](#historie-rohwerte)
  - [Einstellungen](#einstellungen-1)
  - [Speicherstrategien](#speicherstrategien)
  - [Überschlagsrechnung](#überschlagsrechnung)
  - [Welche Stufe?](#welche-stufe)
  - [Senden aus der Historie](#senden-aus-der-historie)
  - [Verhalten bei Störungen](#verhalten-bei-störungen)
  - [Export nach InfluxDB](#export-nach-influxdb)
- [Statistik (Stunden)](#statistik-stunden)
  - [Einstellungen](#einstellungen-2)
  - [Was gezählt wird](#was-gezählt-wird)
  - [Stundenraster und Ortszeit](#stundenraster-und-ortszeit)
  - [Verhalten bei Störungen](#verhalten-bei-störungen-1)
- [Bilanz (Energiefluss)](#bilanz-energiefluss)
  - [Rollen zuordnen](#rollen-zuordnen)
  - [Summe und Doppelmessung](#summe-und-doppelmessung)
  - [Rechnung](#rechnung)
  - [Lücken und Abdeckung](#lücken-und-abdeckung)
  - [Prüfung beim Start](#prüfung-beim-start)
  - [Grenzen](#grenzen)
- [Tagesabschlüsse](#tagesabschlüsse)
  - [Einstellungen](#einstellungen-3)
  - [Wann ein Tag festgeschrieben wird](#wann-ein-tag-festgeschrieben-wird)
  - [Rollen, Zeitzone und Wartezeit](#rollen-zeitzone-und-wartezeit)
  - [Wenn `closings.db` nicht geöffnet werden kann oder beschädigt ist](#wenn-closingsdb-nicht-geöffnet-werden-kann-oder-beschädigt-ist)
- [Reihen (Preise und Prognosen)](#reihen-preise-und-prognosen)
  - [Einstellungen](#einstellungen-4)
  - [Wenn `series.db` nicht geöffnet werden kann oder beschädigt ist](#wenn-seriesdb-nicht-geöffnet-werden-kann-oder-beschädigt-ist)

## Datenbank

Die Plattform speichert Registry, zuletzt bekannte Zustände und die Rohhistorie in einer SQLite-Datenbank. Sie heißt `confluxius.db` und liegt im Datenverzeichnis. Zu ihr gehören die WAL-Dateien `confluxius.db-wal` und `confluxius.db-shm`; alle drei Dateien bilden zusammen den Datenbestand. Die Datenbank läuft im Modus WAL mit `synchronous=NORMAL`: Bei Stromausfall gehen höchstens die letzten Transaktionen verloren, die Datei bleibt konsistent.

### Sicherung

Von Hand kopieren Sie die Dateien nur bei gestoppter Plattform, und dann alle drei (`confluxius.db`, `confluxius.db-wal`, `confluxius.db-shm`); eine solche Kopie im laufenden Betrieb kann inkonsistent sein. Im laufenden Betrieb sichert die eingebaute Sicherung (siehe [Sicherung: technische Einzelheiten](sicherung-technik.md)).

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

- Ist die Datenbank beschädigt, startet die Plattform mit leerer Historie (siehe „Prüfung beim Start“). Die Historie ist dann verloren; legen Sie deshalb regelmäßig eine Sicherung an (siehe [Sicherung: technische Einzelheiten](sicherung-technik.md)).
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

- **Verbindung.** `address` ist ein frei gewählter Name. `localhost` ist als `host` in der YAML-Datei erlaubt. HTTPS wird an der Ressource eingeschaltet (`tls`, siehe „HTTP-Ressourcen“ in [Ressourcen und Verbindungen](ressourcen-und-verbindungen.md)). Benutzer, Passwort und Token gehören **in die Einstellungen des Ziels**: Hat die Ressource ein `username`, sendet das Ziel nichts und meldet `resource_credentials`.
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

Aus der Stundenstatistik rechnet die Plattform eine **Energiebilanz**: Erzeugung, Netzbezug, Einspeisung, Batterieladung und -entladung und Hausverbrauch je Stunde, Tag, Monat und Jahr, in kWh, dazu Eigenverbrauch, Eigenverbrauchsquote und Autarkiegrad. Die **Momentanbilanz** zeigt dieselben Größen aus den aktuellen Zuständen in W. In der Oberfläche zeigt sie die Seite „Auswertung“ (siehe [Oberfläche](oberflaeche.md#auswertung)); sie nennt auch, welches Gerät was beiträgt und was unplausibel ist. Fertig gerechnete Ansichten dieser Seite merkt sich die Plattform im Arbeitsspeicher (höchstens 24), nie auf dem Datenträger. Abruf über `GET /api/v1/balance`, `/api/v1/balance/now` und `/api/v1/balance/assignment` (siehe Status-API). Gespeichert wird nichts; die Bilanz rechnet beim Abruf. Ohne Statistik (Diagnosemodus, `enabled: false`) gibt es keine Bilanz.

### Rollen zuordnen

Welche Entität welche Größe liefert, sagt ihre **Rolle**. Ein Profil kann eine Rolle vorgeben (der Schüco SGI gibt `ac_power` die Rolle `pv_production`). Der Zähler (`meter`), Shelly, die Eastron-Zähler (`eastron`) und die Carlo-Gavazzi-Zähler (`carlo_gavazzi`) vergeben keine Rollen: Ob ein Zähler Netz-, PV- oder Unterzähler ist, weiß nur der Anwender. Die SMA-Profile (`sma`) geben PV- und Akku-Rollen vor, den Netzwerten aber keine, weil jedes SMA-Gerät denselben Energiezähler meldet (siehe [Gerät einrichten](geraet-einrichten.md#sma-wechselrichter)). Das Fronius-Plugin (`fronius`) vergibt PV-, Netz- und Akku-Rollen; misst ein weiteres Gerät dasselbe, nehmen Sie einem der beiden die Rolle (siehe [Gerät einrichten](geraet-einrichten.md#fronius-anlagen)). Die Kostal-Profile (`kostal`) geben den Wechselrichtern PV- und Akku-Rollen und dem Smart Energy Meter die Netzrollen (siehe [Gerät einrichten](geraet-einrichten.md#kostal-geräte)). Der SMA Energy Meter (`sma_energy_meter`) gibt selbst keine Rollen vor; der Assistent schlägt Netzbezug und Netzeinspeisung vor (siehe [Gerät einrichten](geraet-einrichten.md#sma-energy-meter-und-sunny-home-manager)). Die Rolle steht in der Konfiguration je Punkt unter `entities:` einer Integration oder unter `devices.<gerät>.entities:`:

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
- Die Rolle `battery_level` (Ladezustand des Speichers, nur für Ladezustände in Prozent) gehört nicht zur Bilanz. Sie sagt der Seite „Auswertung“, welcher Ladezustand der Ihres Speichers ist (siehe [Oberfläche](oberflaeche.md#auswertung)). Bilanz und Tagesabschlüsse ändert sie nicht. `role: none` an einem Ladezustand nimmt ihn aus der automatischen Auswahl.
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
- **Neue und entfernte Geräte:** Ein Gerät zählt ab der ersten Stunde, in der es die Größe gemessen hat; davor ist es keine Lücke. Ein entferntes Gerät zählt weiter für die Zeit, in der es gemessen hat. Vergangene Tage ändern sich deshalb nicht, wenn Sie ein Gerät ergänzen oder entfernen. Wollen Sie ein falsch zugeordnetes Gerät auch rückwirkend aus der Bilanz nehmen, setzen Sie seine Rolle auf `none`, **bevor** Sie es entfernen. Hatte eine Größe in einer Periode gar keine Quelle, ist sie dort `not_assigned`.
- **Kennzahlen:** Eigenverbrauch = Erzeugung − Einspeisung; Eigenverbrauchsquote = Eigenverbrauch / Erzeugung; Autarkiegrad = 1 − Bezug / Hausverbrauch. Ist der Nenner 0, ist die Kennzahl `null` (`no_production`, `no_consumption`); das gilt auch, wenn der berechnete Hausverbrauch negativ ist, etwa durch grob auflösende Zähler. Keine Kennzahl fällt unter 0: Übersteigt die Einspeisung die Erzeugung (eine Batterie speist ein), sind Eigenverbrauch und Quote 0; übersteigt der Bezug den Hausverbrauch (eine Batterie lädt aus dem Netz), ist der Autarkiegrad 0. Fehlen in einer Periode Stunden, rechnen die Kennzahlen über die Stunden, in denen ihre Größen vollständig sind, und tragen `partial`. Lädt eine Batterie aus dem Netz, stimmt die Eigenverbrauchsquote nicht mehr: Die Ladung aus dem Netz zählt dann als Eigenverbrauch.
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
- Nicht festgeschrieben wird ein Tag, für den keine zugeordnete Entität eine Statistikzeile hat (vor der Inbetriebnahme, Anlage aus), und kein Tag, an dem für eine der drei Pflichtrollen (Erzeugung, Bezug, Einspeisung) kein Gerät da war. Wird die Rolle innerhalb des Rückblickfensters nachgeholt, entsteht der Abschluss dann.
- Ein Tag mit Lücken wird festgeschrieben (`complete: false`, die Größen nennen ihre fehlenden Stunden) und später korrigiert, wenn die Werte nachkommen.
- **Korrekturen:** einmal pro Stunde (und beim Start) rechnet der Dienst alle Tage im Rückblickfenster neu. Weicht das Ergebnis oder die Rollenzuordnung von der neuesten Version ab, hängt er die nächste Version an, mit dem Grund `late_data` oder `roles_changed`. Die alten Versionen bleiben lesbar, gleiche Ergebnisse erzeugen nichts.
- Tage außerhalb des Rückblickfensters bleiben endgültig; eine spätere Korrektur ist (noch) nicht vorgesehen.
- Abruf: `GET /api/v1/balance/closings` und `/closings/{day}`, als JSON oder CSV (Status-API).

### Rollen, Zeitzone und Wartezeit

- Ändert sich die Rollenzuordnung (auch nur der Name einer Entität), entsteht für die Tage im Rückblickfenster eine neue Version mit dem Grund `roles_changed`; `roles` zeigt je Version, welche Entitäten eingingen. So lässt sich eine falsch zugeordnete Rolle nachträglich korrigieren. Eine Rolle ohne Vorgeschichte (etwa eine neue Batterie) und ein entferntes Gerät ändern die Tage davor nicht.
- Ein festgeschriebener Tag behält seine Zeitzone: Wird `location` erst später gesetzt, schreibt die Plattform die alten Tage nicht mehr neu. Neue Tage zählen in der neuen Zone.
- `wait_minutes` sollte größer sein als `storage.statistics.flush_seconds` (in Minuten): Sonst fehlt die letzte Stunde des Tages bei der ersten Version oft noch, und es folgt gleich eine Korrektur.
- Die Tage werden mit einem Tag Vorlauf gerechnet, damit der Nachholwert eines Zählers nach einer Lücke (`catch_up_hours`) in der ersten Version schon steht.

### Wenn `closings.db` nicht geöffnet werden kann oder beschädigt ist

Die Aufzeichnung läuft weiter, die Abschlüsse sind dann nicht verfügbar (Warnung im Log, die API antwortet 503 `closings_unavailable`). Anders als die Hauptdatenbank ersetzt die Plattform eine beschädigte `closings.db` **nicht** durch eine leere und verschiebt sie auch nicht: Die Datei bleibt, wie sie ist, bis der Administrator handelt (aus einer Sicherung zurückspielen oder die Datei beiseite legen; dann beginnt eine neue). Die Datei wird mit gesichert (siehe [Sicherung: technische Einzelheiten](sicherung-technik.md)). Fehler beim Schreiben (`closings failed: <Fehlerart>`) werden je Art einmal gemeldet und beim nächsten Lauf erneut versucht.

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

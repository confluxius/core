# Ressourcen und Verbindungen

Teil der Anleitung [Betrieb aus den Quellen](betrieb-aus-quellen.md), die Grundbetrieb, Konfiguration und Start beschreibt.

Die Plattform spricht über **Ressourcen** mit Geräten. Eine Ressource ist ein Anschlussweg: eine serielle Schnittstelle (RS-485, USB-Adapter), ein TCP-Endpunkt (Modbus TCP, oder ein Netzwerkadapter vor einem seriellen Bus), ein HTTP- oder HTTPS-Endpunkt (`kind: http`) oder ein MQTT-Broker (`kind: mqtt`). Jede Verbindung einer Ressource bedient immer **ein** Telegramm bzw. **eine** Anfrage zugleich (bei `connections: 1` also die ganze Ressource); wer warten muss, wird nach Priorität und reihum über die Geräte bedient. Eine MQTT-Ressource ist anders: Sie hat keine Warteschlange, sondern eine dauerhafte Verbindung, über die mehrere Integrationen Themen abonnieren und Nachrichten veröffentlichen (siehe „MQTT-Ressourcen“). Welches Gerät an welcher Adresse hängt, steht bei der Integration unter `connection`. Mitgeliefert sind die Adapter `modbus_rtu` und `modbus_tcp` (Plugin `modbus`), der Adapter `http` (Plugin `http`) und der Adapter `mqtt` (Plugin `mqtt`).

Busverkehr erzeugen die Geräte-Plugins beim Lesen; zum Ausprobieren gibt es außerdem das Testplugin `bus_load` (siehe unten). Das Schalten von Geräten ist in „Befehlskern“ beschrieben.

## Abschnitt `resources`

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

## HTTP-Ressourcen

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

## MQTT-Ressourcen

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

## MQTT empfangen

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

## MQTT-Export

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

**Läuft der Broker (etwa Mosquitto) auf demselben Rechner,** trägt man `127.0.0.1` oder `localhost` ein; beim Broker (Empfangen wie Export) nimmt die API diese Adressen an, bei Geräten nicht. Nur der Webport der Plattform selbst wird abgelehnt.

**Grenze.** confluxius vergleicht zwei Broker an Host und Port, wie sie eingetragen sind. Derselbe Broker einmal als Name und einmal als IP-Adresse gilt als zwei verschiedene; dann gehen auch zwei gleiche Basisthemen durch, und die Status-Meldungen beider Ziele überschreiben sich. Je Broker also immer dieselbe Schreibweise benutzen.

**Mehrere Exporter.** Eine Broker-Ressource mit Status-Thema darf nur eine Integration nutzen (sonst `status_topic_shared`), weil ihr Last Will für genau diese spricht. Ein zweiter Exporter bekommt eine eigene Ressource; mehrere MQTT-Ressourcen dürfen auf denselben Broker zeigen, jede ist ein eigener Client. Am selben Broker braucht jede dieser Ressourcen eine eigene `client_id` (oder keine, dann wird eine erzeugt; sonst `duplicate_client_id`) und ein eigenes Status-Thema (sonst `duplicate_status_topic`). Mit `payload: value` behält jedes Thema den letzten gültigen Wert, auch wenn die Entität inzwischen nicht verfügbar ist; wer das sehen will, nimmt `payload: json`.

## Home Assistant (MQTT)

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

## OpenWeatherMap (Wettervorhersage)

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

## aWATTar (Strompreise)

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

## Mehrere Verbindungen

`connections` (Vorgabe 1, höchstens 16) legt fest, wie viele Anfragen die Plattform gleichzeitig an dieselbe Ressource schickt. Die Vorgabe 1 ist für die meisten Geräte richtig: Eingebaute Webserver und WLAN-Module vertragen oft nur eine Verbindung, und parallele Anfragen führen zu Fehlern. Mehr Verbindungen sind für `tcp` (Modbus TCP direkt am Gerät) und `http` erlaubt; für `serial`, `serial_stream`, `mqtt` und einen seriellen Bus hinter einem Netzwerkadapter (`tcp` mit `serial_bus: true` oder `adapter: modbus_rtu`) ist `connections` größer 1 der Konfigurationsfehler `connections_not_allowed`.

- Jede Verbindung hat ihren eigenen Zustand. Bei `http` meldet sich deshalb **jede Verbindung selbst an**: Ein Cookie oder eine Nonce der ersten Verbindung gilt nicht für die zweite.
- `min_pause_seconds` und die Sperre je Gerät gelten je Gerät über alle Verbindungen.
- **Fällt eine Verbindung aus**, fällt die ganze Ressource aus: Wartende und laufende Transaktionen erhalten `resource_unavailable`, alle Verbindungen werden geschlossen und gemeinsam neu geöffnet. Scheitert das Öffnen einer Verbindung, werden die schon geöffneten wieder geschlossen und der Versuch wiederholt.

## Abschnitt `connection` einer Integration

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

## Stabile Namen und doppelte Anschlüsse

- **Linux:** Verwenden Sie Pfade unter `/dev/serial/by-id/…` oder einen eigenen Namen aus einer udev-Regel (siehe [Serielle Anschlüsse benennen](geraet-einrichten.md#serielle-anschlüsse-benennen-linux)). Sie bleiben gleich, wenn der Adapter an einem anderen USB-Anschluss steckt oder die Reihenfolge der Geräte beim Start wechselt. Bei `/dev/ttyUSB0`, `/dev/ttyACM0` und ähnlichen nummerierten Pfaden schreibt die Plattform beim Anlegen eine Warnung ins Log (`uses an unstable device path`), denn ein anderer Adapter kann morgen unter derselben Nummer erscheinen. Das Dienstkonto braucht Zugriffsrechte auf die Schnittstelle, auf Raspberry Pi OS meist die Mitgliedschaft in der Gruppe `dialout`.
- **Windows:** `device: COM3`. Auch `\\.\COM12` (nötig ab `COM10`) ist erlaubt. Zusätzlich kann `hardware_id` die Hardware-Kennung des Adapters nennen (den Wert nehmen Sie aus dem Geräte-Manager), damit zwei Einträge für denselben Adapter auch bei geändertem Anschlussnamen auffallen.
- **Sperre:** Die Plattform öffnet eine serielle Schnittstelle exklusiv (unter Linux mit `flock` und `TIOCEXCL`, unter Windows mit `dwShareMode = 0`). Ein zweites Programm auf derselben Schnittstelle fällt damit auf, statt den Bus zu stören.
- **Doppelte Endpunkte:** Die Konfigurationsprüfung (`duplicate_endpoint`) behandelt Gerätenamen wie unter Windows, auch unter Linux: ohne Unterschied der Schreibweise und ohne den Präfix `\\.\`. `/dev/ttyUSB0` und `/dev/ttyusb0` gelten daher als gleich, obwohl sie unter Linux verschiedene Dateien wären. Das ist beabsichtigt, weil die Konfigurationsdatei zwischen Systemen wandern kann. Ebenso gelten TCP-, HTTP- und MQTT-Einträge mit gleichem Host (ohne Beachtung der Schreibweise) und gleichem Port (bei `http` zählt der Vorgabeport 80 bzw. 443, bei `mqtt` 1883 bzw. 8883) als doppelt, und zwei Einträge mit derselben `hardware_id`. Ausgenommen sind mehrere MQTT-Einträge untereinander: Sie dürfen denselben Broker nennen, jeder ist ein eigener Client (etwa ein Exporter mit eigenem Status-Thema); ein MQTT-Eintrag und ein TCP- oder HTTP-Eintrag auf demselben Anschluss gelten weiter als doppelt. Beim Start löst die Plattform zusätzlich einen symbolischen Link auf sein Ziel auf; zeigen zwei Pfade auf dieselbe Schnittstelle, wird der zweite Eintrag mit `duplicate_resource` im Log abgelehnt und der erste läuft weiter.

## Verhalten im Betrieb

**Reihenfolge und Wartezeit.** Transaktionen haben vier Prioritäten: `CONTROL` vor `MANUAL` vor `SCHEDULED` (regelmäßiges Lesen) vor `MAINTENANCE`. Innerhalb einer Stufe kommen die Geräte reihum dran. Wer länger als `queue_timeout_seconds` wartet, bricht ab: bei `SCHEDULED` und `MAINTENANCE` mit `overdue` (die Plattform zählt es als `dropped_overdue`; der nächste Takt versucht es ohnehin neu), bei `CONTROL` und `MANUAL` mit `queue_timeout`.

**Sperre je Gerät.** Scheitern `failures_before_block` Transaktionen eines Geräts hintereinander (Zeitüberschreitung der Antwort oder fehlerhafter Rahmen), sperrt die Plattform das Gerät für `device_retry_initial_seconds`. Jeder weitere Fehler verdoppelt die Sperre bis `device_retry_max_seconds`; ein Erfolg hebt sie auf. Während der Sperre antworten `SCHEDULED` und `MAINTENANCE` sofort mit `device_blocked`, ohne den Bus zu belegen; `CONTROL` und `MANUAL` laufen weiter, damit ein Bediener ein Gerät gezielt erreichen kann. Mit dem Sperren wechselt die Erreichbarkeit des Geräts zu `offline`; das ist ein Fehlerereignis und eine Warnung im Log (`device … is offline`). Mit dem nächsten Erfolg ist das Gerät wieder `online`. Eine Abwesenheit zu erwarteten Zeiten (z. B. ein Wechselrichter nachts, Erreichbarkeit `expected_offline`) stellen Sie mit `availability` ein (siehe „Nachts erwartet offline“).

**Ausfall der Ressource.** Verschwindet die Schnittstelle (USB-Adapter gezogen) oder bricht die TCP-Verbindung ab, wird die Ressource `failed`: Wartende und neue Transaktionen erhalten `resource_unavailable`, im Log steht nur Ressource und Fehlertyp (`resource bus1 failed: OSError`), nie ein Pfad oder Betriebssystemtext. Die Plattform schließt den alten Zugang und öffnet neu, nach 5 s, dann 10, 20 … bis höchstens 300 s, bei `http` (Geräte im LAN) bis höchstens 30 s (`reopen_initial_seconds`, `reopen_max_seconds`); gelingt es, steht `resource bus1 reopened` im Log und die Transaktionen laufen wieder. Lässt sich eine Ressource schon beim Start nicht öffnen, startet die Plattform trotzdem und versucht es mit demselben wachsenden Abstand weiter.

**Verspätete Antworten.** Nach einer Zeitüberschreitung oder einem abgebrochenen Telegramm verwirft die Plattform alles, was noch auf der Leitung ankommt, bevor das nächste Telegramm gesendet wird. Die späte Antwort eines Geräts landet so nie als Wert beim nächsten.

**Datenstrom (`serial_stream`).** Eine Ressource dieser Art gehört einem Gerät, das ohne Anfrage sendet (etwa ein Zähler mit Schnittstelle nach IEC 62056). Es gibt keine Warteschlange und keine Transaktion; genau ein Plugin liest den Datenstrom, ein zweites erhält `stream_busy`. Liest das Plugin zu langsam, hält die Plattform bis zu 64 Blöcke vor und verwirft danach den ältesten. Kommt `absence_seconds` lang kein Byte, wechselt die Erreichbarkeit zu `offline` (mit Ereignis und Warnung im Log), mit dem nächsten Byte wieder zu `online`. Fällt die Ressource selbst aus (Öffnen scheitert, Schnittstelle verschwindet), meldet sie das Gerät sofort `offline`. Ob ein Telegramm *gültig* ist, prüft das Plugin des Zählers, nicht die Ressource.

**Stoppen.** Beim Stoppen der Plattform lehnt die Ressource neue Transaktionen ab (`closed`); ein laufendes Telegramm darf noch enden, dann schließt die Schnittstelle. Eine lange serielle Lesung wird abgebrochen, sodass die Plattform innerhalb der Stoppfrist endet. Der Ressourcenmanager bekommt dafür die Stoppfrist abzüglich der halben Reserve, damit die Datenbank auch bei einem hängenden Zugang noch sauber schließt.

## Messwerte der Kommunikation

Gibt es Ressourcen, enthält `metrics.json` zusätzlich `bus_transactions` (Zahl der abgeschlossenen Transaktionen aller Ressourcen seit dem Start) und `resources`, je Ressource `id`, `status` (`closed`, `open`, `failed`), `waiting` (Zahl der Wartenden), `dropped_overdue`, `transactions` (abgeschlossene Transaktionen dieser Ressource seit dem Start), `connections` (Zahl der Verbindungen), `messages` (bei `mqtt` die empfangenen Nachrichten seit dem Start, jede einmal gezählt, auch wenn mehrere Integrationen sie bekommen; bei `serial_stream` die an den Leser übergebenen Blöcke; sonst 0), `sent` (bei `mqtt` die gesendeten Veröffentlichungen: QoS 0 nach dem Schreiben, QoS 1 nach der Bestätigung; sonst 0) und `dropped` (bei `mqtt` die wegen voller Warteschlangen verworfenen und die überlesenen übergroßen Nachrichten; bei `serial_stream` die verworfenen Blöcke).

## Beispiel mit dem Simulator

Ohne Hardware lässt sich ein Modbus-Gerät mit dem Simulator nachbilden, der zur Plattform gehört (`confluxius.simulator`). Er ist ein Werkzeug für Tests und Messungen und kein Teil des Betriebs.

Modbus RTU über TCP, wie ein Netzwerkadapter vor einem Bus mit 2400 Baud, Einheit 1 mit 200 Halteregistern:

```
python -m confluxius.simulator tcp --port 1502 --rtu --units 1 --registers 200 --baud 2400
```

Er schreibt eine Zeile `{"host": "127.0.0.1", "port": 1502, "rtu": true}` und wartet, bis er mit Strg+C beendet wird. Ohne `--rtu` spricht er Modbus TCP, ohne `--baud` antwortet er ohne Verzögerung durch die Übertragung. Weitere Optionen: `--units 1,2,3` (mehrere Einheiten), `--delay SEKUNDEN` (Verzögerung jeder Antwort), `--host`. Jedes Register enthält seine eigene Nummer als Wert. Mit `--values DATEI` überschreibt man einzelne Werte (für `tcp` und `pty`); die Datei ist YAML mit den Tabellen `holding`, `input`, `coil` und `discrete`, jeweils Adresse zu Wert (Register 0 bis 65535, Bits `true`/`false`), und gilt für alle Einheiten:

```yaml
holding: {30775: 500, 30776: 1, 40100: 1000}
```

Sollen die Einheiten verschiedene Werte haben, steht alles unter `units`, je Einheit (1 bis 247) mit ihren eigenen Tabellen. Dann bestimmt die Datei die Einheiten, `--units` gilt nicht. Eine Datei mit `units` enthält sonst nichts:

```yaml
units:
  1: {holding: {0: 230}}
  2: {holding: {0: 231}, input: {5: 1}}
```

Eine ungültige oder fehlende Datei beendet den Simulator mit einer Fehlermeldung.

### Victron GX nachbilden

`examples/simulator/victron_gx.yaml` bildet einen Cerbo GX mit drei Diensten nach: Gesamtsystem unter Unit-ID 100, MPPT-Laderegler unter 226 und SmartShunt unter 225. Die Datei enthält nur die Register, die die Victron-Profile lesen; wie ein echter GX lehnt der Simulator jede Anfrage ab, die ein anderes Register berührt. `--registers 0` sorgt dafür, dass keine weiteren Register dazukommen:

```
python -m confluxius.simulator tcp --host 0.0.0.0 --port 5020 --registers 0 --values examples/simulator/victron_gx.yaml
```

Im Assistenten wählen Sie „Victron (GX)“, das Profil, als Verbindung die Netzadresse des Rechners mit dem Simulator und Port 5020 (nicht 502), und die Unit-ID des Dienstes. Die Werte bleiben fest, bis Sie die Datei ändern und den Simulator neu starten.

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

## Testplugin `bus_load`

Das Plugin `bus_load` unter `examples/plugins/bus_load` liest in festem Takt Blöcke von Halteregistern (`start`, `count` je Block bis 125, `blocks`, `interval_seconds`) und veröffentlicht den ersten Wert jedes Blocks als Entität eines Geräts „Bus load“. Es erzeugt absichtlich Busverkehr, damit sich die Kommunikationsschicht unter Last messen lässt. **Es gehört in keine echte Installation:** Mit großem `count` und kleinem `interval_seconds` belegt es den Bus und das Gerät unnötig. Eingerichtet wird es wie `stall_test` über `plugins.search_paths`, dazu braucht es eine Ressource mit dem Adapter `modbus_rtu` oder `modbus_tcp` und eine `connection` (siehe das Beispiel oben).

## Testplugin `http_load`

Das Plugin `http_load` unter `examples/plugins/http_load` liest in festem Takt (`interval_seconds`, 1 bis 3600, Vorgabe 5) per `GET` das JSON-Feld `field` (Vorgabe `power_w`) vom Pfad `path` (Vorgabe `/status`) und veröffentlicht es als Entität eines Geräts „HTTP load“. Wie `bus_load` dient es nur dazu, die Kommunikationsschicht unter Last zu messen, und **gehört in keine echte Installation**. Eingerichtet wird es wie `bus_load` über `plugins.search_paths`; es braucht eine Ressource `kind: http` mit dem Adapter `http` und eine `connection` ohne `address` (siehe das Beispiel oben).

## Testplugin `mqtt_load`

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

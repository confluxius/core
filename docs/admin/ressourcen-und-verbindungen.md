# Ressourcen und Verbindungen

Teil der Anleitung [Betrieb aus den Quellen](betrieb-aus-quellen.md), die Grundbetrieb, Konfiguration und Start beschreibt.

Die Plattform spricht über **Ressourcen** mit Geräten. Eine Ressource ist ein Anschlussweg: eine serielle Schnittstelle (RS-485, USB-Adapter), ein TCP-Endpunkt (Modbus TCP, oder ein Netzwerkadapter vor einem seriellen Bus), ein HTTP- oder HTTPS-Endpunkt (`kind: http`), ein MQTT-Broker (`kind: mqtt`) oder eine Multicast-Gruppe im Heimnetz (`kind: multicast`). Jede Verbindung einer Ressource bedient immer **ein** Telegramm bzw. **eine** Anfrage zugleich (bei `connections: 1` also die ganze Ressource); wer warten muss, wird nach Priorität und reihum über die Geräte bedient. Eine MQTT-Ressource ist anders: Sie hat keine Warteschlange, sondern eine dauerhafte Verbindung, über die mehrere Integrationen Themen abonnieren und Nachrichten veröffentlichen (siehe „MQTT-Ressourcen“). Welches Gerät an welcher Adresse hängt, steht bei der Integration unter `connection`. Mitgeliefert sind die Adapter `modbus_rtu` und `modbus_tcp` (Plugin `modbus`), der Adapter `http` (Plugin `http`) und der Adapter `mqtt` (Plugin `mqtt`).

Busverkehr erzeugen die Geräte-Plugins beim Lesen; zum Ausprobieren gibt es außerdem das Testplugin `bus_load` (siehe unten). Das Schalten von Geräten ist in „Befehlskern“ beschrieben.

## Inhalt

- [Abschnitt `resources`](#abschnitt-resources)
- [HTTP-Ressourcen](#http-ressourcen)
- [MQTT-Ressourcen](#mqtt-ressourcen)
- [MQTT empfangen](#mqtt-empfangen)
- [Multicast-Ressourcen](#multicast-ressourcen)
- [Mehrere Verbindungen](#mehrere-verbindungen)
- [Abschnitt `connection` einer Integration](#abschnitt-connection-einer-integration)
- [Stabile Namen und doppelte Anschlüsse](#stabile-namen-und-doppelte-anschlüsse)
- [Verhalten im Betrieb](#verhalten-im-betrieb)
- [Messwerte der Kommunikation](#messwerte-der-kommunikation)
- [Weiter](#weiter)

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
| `kind` | (Pflicht) | `serial` (Anfrage und Antwort), `serial_stream` (ein Gerät sendet von sich aus), `tcp`, `http`, `mqtt` oder `multicast` (siehe „Multicast-Ressourcen“) |
| `adapter` | leer | Name des Protokolladapters, z. B. `modbus_rtu`, `modbus_tcp`, `http` oder `mqtt`; Pflicht bei `serial`, `tcp`, `http` und `mqtt`, bei `serial_stream` nicht nötig |
| `response_timeout_seconds` | 1,0, bei `http` und `mqtt` 5 | Frist für die Antwort eines Geräts (0,01 bis 60). Bei seriellen Ressourcen kommt die Übertragungszeit der erwarteten Bytes dazu. Bei `http` und `mqtt` sind es ohne Angabe **5 Sekunden**, denn Dienste im Internet und eingebaute Webserver antworten oft langsam, und ein Broker im WLAN braucht für eine Quittung gelegentlich länger |
| `max_requests` | 8 | Höchstzahl der Telegramme in **einer** Transaktion (1 bis 1000); darüber meldet die Plattform `transaction_limit` |
| `contiguous_max_requests` | 64 | dieselbe Grenze für Transaktionen, die ein Plugin als unterbrechungsfrei anfordert (1 bis 10000) |
| `queue_timeout_seconds` | 30 | Längste Wartezeit in der Warteschlange der Ressource (0,1 bis 3600) |
| `connections` | 1 | Zahl der gleichzeitigen Verbindungen (1 bis 16), nur für `tcp` und `http`; siehe „Mehrere Verbindungen“ |
| `serial_bus` | bei `adapter: modbus_rtu` `true`, sonst `false` | nur `tcp`: Ein serieller Bus hinter einem Netzwerkadapter; mit `baudrate`, `bytesize`, `parity` und `stopbits` bestimmt er Pause und Übertragungszeit (siehe unten) |

Nur für `serial` und `serial_stream`:

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `device` | (Pflicht) | Pfad der Schnittstelle |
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
| `status_topic` | leer | Status-Thema der Ressource (ohne `+` und `#`); leer heißt aus. Mit Thema meldet die Ressource `online` nach jedem Verbinden und `offline` beim Beenden und als Last Will, siehe „MQTT-Export“ in [Exporte und Internetdienste](exporte-und-dienste.md) |
| `status_online`, `status_offline` | `online`, `offline` | Texte für das Status-Thema (1 bis 64 Zeichen) |

Sperre und Wiederöffnen (je Ressource einstellbar):

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `failures_before_block` | 3 | Aufeinanderfolgende Fehler eines Geräts, bevor es gesperrt wird (1 bis 100) |
| `device_retry_initial_seconds` | 10 | Dauer der ersten Sperre (1 bis 3600) |
| `device_retry_max_seconds` | 600, bei `mqtt` 60, bei `http` 30 | Obergrenze der Sperre (1 bis 86400) |
| `reopen_initial_seconds` | 5 | Pause vor dem ersten erneuten Öffnen einer ausgefallenen Ressource (0,1 bis 3600) |
| `reopen_max_seconds` | 300, bei `http` 30 | Obergrenze dieser Pause (1 bis 86400) |
| `absence_seconds` | 30 | Nur `serial_stream` und `multicast`: so lange ohne Byte bzw. Paket gilt das sendende Gerät als abwesend (1 bis 3600) |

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

Das mitgelieferte Plugin `mqtt_device` macht aus Nachrichten eines Brokers normale Werte: Sie erscheinen in der Geräteliste, lassen sich exportieren und dienen Automationen als Auslöser und Bedingung. Am einfachsten richten Sie das Gerät in der Oberfläche ein („Gerät einrichten“ → „MQTT-Gerät“): Broker eintragen, Verbindung testen, zehn Sekunden mithören und ankreuzen, was Sie brauchen. Später ändern Sie die Werte in der Geräteliste über „MQTT-Themen“. In der YAML-Datei sieht es so aus:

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

## Multicast-Ressourcen

Eine Ressource `kind: multicast` empfängt die Pakete einer Multicast-Gruppe im Heimnetz, die ein Gerät ungefragt sendet (zum Beispiel der SMA Energy Meter). Die Plattform **sendet nie** etwas; sie tritt der Gruppe nur bei. Den Anschluss legt der Einrichtungsassistent mit an; ein eigener Adapter ist nicht nötig.

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `group` | (Pflicht) | IPv4-Adresse der Gruppe aus 224.0.0.0/4, beim SMA Energy Meter `239.12.255.254` |
| `port` | (Pflicht) | UDP-Port, beim SMA Energy Meter `9522`; hier gibt es keinen Vorgabeport |
| `interface` | leer | IPv4-Adresse der lokalen Netzwerkschnittstelle, auf der der Gruppe beigetreten wird; leer: das System wählt |

`host`, `device` und `connections` größer 1 sind bei dieser Art nicht erlaubt.

```yaml
resources:
  - id: multicast_9522
    kind: multicast
    group: 239.12.255.254
    port: 9522
    interface: 192.168.1.20   # nur bei mehreren Netzwerkanschlüssen nötig
integrations:
  - id: netz
    plugin: sma_energy_meter
    connection: {resource: multicast_9522, address: "1900000001"}
```

**Mehrere Netzwerkanschlüsse.** Hat der Rechner LAN und WLAN zugleich, wählt das System ohne `interface` eine davon, und die Pakete kommen womöglich nicht an. Tragen Sie dann die Adresse der Schnittstelle ein, die im Netz des Geräts liegt (im Beispiel das LAN mit `192.168.1.20`).

**Geteilter Anschluss.** Mehrere Geräte können dieselbe Ressource benutzen und bekommen jedes Paket; jedes Gerät wählt seine Pakete selbst aus (beim SMA Energy Meter nach der Seriennummer). Andere Programme auf demselben Rechner (etwa evcc) empfangen dieselbe Gruppe weiter, die Plattform stört sie nicht. Zwei Einträge mit gleicher Gruppe, gleichem Port und gleicher Schnittstelle sind ein Fehler (`duplicate_endpoint`). Der Anschluss bindet an die Gruppenadresse; andere Gruppen und Unicast erreichen ihn nicht.

**Ausfall.** Kommt `absence_seconds` lang kein Paket, gilt die Ressource als ausgefallen: Geräte darauf sind nicht verfügbar, eine Meldung bei Ausfall kann sie nennen, und Geräte darauf melden sich wieder, sobald Pakete eintreffen. Schweigt nur eines von mehreren Geräten, bleibt die Ressource in Betrieb; die Meldung bei Ausfall nennt dann dieses Gerät. Eine VM ohne Netzwerkbrücke, eine andere Schnittstelle oder ein ausgeschalteter Multicast am Gerät zeigen sich so.

## Bluetooth-Ressourcen

Eine Ressource `kind: bluetooth` ist ein Bluetooth-Funkmodul des Rechners. Mehrere Geräte teilen es sich: Die Plattform verbindet sich für jede Abfrage mit einem Gerät, liest es und trennt die Verbindung wieder, immer nur mit einem zur gleichen Zeit. Wie Sie einen Akku im Assistenten einrichten, steht unter [Akkus über Bluetooth](bluetooth.md).

| Feld | Vorgabe | Bedeutung |
| --- | --- | --- |
| `adapter` | (Pflicht) | Protokoll der Geräte, zum Beispiel `ble_bms` |
| `device` | leer | Name des Funkmoduls, zum Beispiel `hci0`; leer: das erste eingeschaltete |

`host` und `connections` größer 1 sind bei dieser Art nicht erlaubt. Ein Eintrag ohne `device` kann jedes Funkmodul meinen und steht deshalb allein; bei zwei Funkmodulen nennen beide Einträge ihr `device`, sonst meldet die Prüfung `duplicate_endpoint`. Die Adresse eines Geräts unter `connection` ist seine Bluetooth-Adresse.

```yaml
resources:
  - id: bluetooth
    kind: bluetooth
    adapter: ble_bms
integrations:
  - id: akku_1
    plugin: bluetooth_battery
    profile: power_queen_p24100bnn160
    variant: bluetooth
    connection: {resource: bluetooth, address: "AA:BB:CC:DD:EE:01"}
```

**Zeiten.** Suchen, Verbinden und Antwort dauern zusammen höchstens 30 Sekunden, die Antwort allein höchstens 6 Sekunden. Weil ein Gerät außer Reichweite die übrigen so lange aufhält, wartet eine Anfrage mindestens 180 Sekunden auf ihre Reihe, auch wenn `queue_timeout_seconds` kleiner ist.

**Ausfall.** Ein Gerät, das nicht zu finden ist (`device_not_found`) oder die Verbindung ablehnt (`connect_failed`), gilt nach mehreren Versuchen für sich allein als nicht erreichbar; die anderen laufen weiter. Ist das Funkmodul selbst nicht benutzbar, fällt die ganze Ressource aus. Im Log steht dann der Grund: `bluetooth_missing` (kein Funkmodul), `bluetooth_service` (der Dienst BlueZ läuft nicht), `bluetooth_off` (ausgeschaltet) oder `bluetooth_denied` (keine Berechtigung).

## Mehrere Verbindungen

`connections` (Vorgabe 1, höchstens 16) legt fest, wie viele Anfragen die Plattform gleichzeitig an dieselbe Ressource schickt. Die Vorgabe 1 ist für die meisten Geräte richtig: Eingebaute Webserver und WLAN-Module vertragen oft nur eine Verbindung, und parallele Anfragen führen zu Fehlern. Mehr Verbindungen sind für `tcp` (Modbus TCP direkt am Gerät) und `http` erlaubt; für `serial`, `serial_stream`, `multicast`, `bluetooth`, `mqtt` und einen seriellen Bus hinter einem Netzwerkadapter (`tcp` mit `serial_bus: true` oder `adapter: modbus_rtu`) ist `connections` größer 1 der Konfigurationsfehler `connections_not_allowed`.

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
| `address` | leer | Adresse des Geräts an dieser Ressource, Zahl oder Text. Beim Modbus-Adapter ist es die Einheitenkennung 1 bis 247; ohne Angabe lehnt er jede Transaktion mit `invalid_address` ab. Bei `http` ist keine Adresse nötig (`connection: {resource: dev1}`); mehrere Integrationen ohne `address` an derselben Ressource meldet die Prüfung als `duplicate_address`. Mehrere Integrationen an einem HTTP-Gerät bekommen je eine eigene Textadresse (etwa `address: pv` und `address: zaehler`); der Adapter `http` wertet sie nicht aus. Die Sperre nach wiederholten Fehlern und `min_pause_seconds` gelten dann für jede Integration einzeln. An einer `multicast`-Ressource ist es die Kennung, an der das Plugin seine Pakete erkennt (beim SMA Energy Meter die Seriennummer, als Text in Anführungszeichen). An einer `mqtt`-Ressource ist keine Adresse nötig, und mehrere Integrationen dürfen ohne Adresse daneben liegen |
| `response_timeout_seconds` | die der Ressource | Eigene Antwortfrist für dieses Gerät, wenn es langsamer ist als der Rest am Bus (0,01 bis 60) |
| `min_pause_seconds` | leer | Mindestabstand zwischen dem Ende einer Transaktion dieses Geräts und dem Beginn der nächsten (0 bis 60); für Geräte, die nach einer Anfrage Zeit brauchen. Während der Pause können andere Geräte derselben Ressource gelesen und gesteuert werden. Leer heißt: die Pause aus dem Profil der Variante (zum Beispiel 0,85 s beim Growatt), sonst 0; eine Zahl im Eintrag, auch 0, gilt vor dem Profil |

Die Konfigurationsprüfung (`confluxius --check-config`) meldet:

- `required_for_kind`: `device` bei `serial` und `serial_stream`, `host` bei `tcp`, `http` und `mqtt`, `adapter` bei `serial`, `tcp`, `http`, `mqtt` und `bluetooth`, `group` und `port` bei `multicast` fehlt;
- `not_multicast_group`: `group` ist keine IPv4-Adresse aus 224.0.0.0/4; `not_ipv4_address`: `interface` ist keine IPv4-Adresse einer Schnittstelle; `not_applicable`: `host` oder `device` steht an einer `multicast`-Ressource;
- `not_bluetooth_radio`: `device` einer `bluetooth`-Ressource ist kein Name eines Funkmoduls wie `hci0`; `not_bluetooth_address`: `connection.address` ist keine Bluetooth-Adresse;
- `duplicate_id`: eine Kennung kommt unter `resources` zweimal vor;
- `duplicate_endpoint`: zwei Einträge zeigen auf denselben Anschluss;
- `unknown_resource`: `connection.resource` nennt keine eingerichtete Ressource;
- `duplicate_address`: zwei Integrationen verwenden dieselbe Adresse an derselben Ressource;
- `connections_not_allowed`, `requires_tls`, `tls_conflict`, `requires_username` und `unsupported_host`: siehe die Abschnitte oben.

Der Adapter einer Ressource muss zu den Adaptern passen, die das Manifest des Plugins unter `adapters` nennt. Ist der Adapter nicht verfügbar oder passt er nicht, steht ein Eintrag im Log (`adapter_unavailable` oder `adapter_mismatch`), und die Integration hat keine Verbindung. Eine `mqtt`-Ressource, deren Adapter fehlt oder keinen Broker-Client anbietet, wird beim Start abgelehnt (`resource broker1 rejected: adapter_unavailable`).

## Stabile Namen und doppelte Anschlüsse

- **Stabile Pfade:** Verwenden Sie Pfade unter `/dev/serial/by-id/…` oder einen eigenen Namen aus einer udev-Regel (siehe [Serielle Anschlüsse benennen](geraet-einrichten.md#serielle-anschlüsse-benennen-linux)). Sie bleiben gleich, wenn der Adapter an einem anderen USB-Anschluss steckt oder die Reihenfolge der Geräte beim Start wechselt. Bei `/dev/ttyUSB0`, `/dev/ttyACM0` und ähnlichen nummerierten Pfaden schreibt die Plattform beim Anlegen eine Warnung ins Log (`uses an unstable device path`), denn ein anderer Adapter kann morgen unter derselben Nummer erscheinen. Das Dienstkonto braucht Zugriffsrechte auf die Schnittstelle, auf Raspberry Pi OS meist die Mitgliedschaft in der Gruppe `dialout`.
- **Hardware-Kennung:** Zusätzlich kann `hardware_id` eine Kennung des Adapters nennen (etwa seine Seriennummer), damit zwei Einträge für denselben Adapter auch bei geändertem Pfad auffallen.
- **Sperre:** Die Plattform öffnet eine serielle Schnittstelle exklusiv (mit `flock` und `TIOCEXCL`). Ein zweites Programm auf derselben Schnittstelle fällt damit auf, statt den Bus zu stören.
- **Doppelte Endpunkte:** Die Konfigurationsprüfung (`duplicate_endpoint`) vergleicht Pfade genau: `/dev/ttyUSB0` und `/dev/ttyusb0` sind verschiedene Dateien. Ebenso gelten TCP-, HTTP- und MQTT-Einträge mit gleichem Host (ohne Beachtung der Schreibweise) und gleichem Port (bei `http` zählt der Vorgabeport 80 bzw. 443, bei `mqtt` 1883 bzw. 8883) als doppelt, und zwei Einträge mit derselben `hardware_id`. Ausgenommen sind mehrere MQTT-Einträge untereinander: Sie dürfen denselben Broker nennen, jeder ist ein eigener Client (etwa ein Exporter mit eigenem Status-Thema); ein MQTT-Eintrag und ein TCP- oder HTTP-Eintrag auf demselben Anschluss gelten weiter als doppelt. Beim Start löst die Plattform zusätzlich einen symbolischen Link auf sein Ziel auf; zeigen zwei Pfade auf dieselbe Schnittstelle, wird der zweite Eintrag mit `duplicate_resource` im Log abgelehnt und der erste läuft weiter.

## Verhalten im Betrieb

**Reihenfolge und Wartezeit.** Transaktionen haben vier Prioritäten: `CONTROL` vor `MANUAL` vor `SCHEDULED` (regelmäßiges Lesen) vor `MAINTENANCE`. Innerhalb einer Stufe kommen die Geräte reihum dran. Wer länger als `queue_timeout_seconds` wartet, bricht ab: bei `SCHEDULED` und `MAINTENANCE` mit `overdue` (die Plattform zählt es als `dropped_overdue`; der nächste Takt versucht es ohnehin neu), bei `CONTROL` und `MANUAL` mit `queue_timeout`.

**Einzelne fehlende Antworten.** Bleibt eine Antwort aus, endet der Lesedurchgang des Geräts; was bis dahin gelesen wurde, gilt. Der nächste Durchgang macht hinter der ausgefallenen Anfrage weiter. An einer schlechten Leitung kommen so alle Werte an, nur seltener. Fehlt ein Wert in drei fehlgeschlagenen Durchgängen hintereinander, wird er „nicht verfügbar“, bis er wieder gelesen wird. Prüfen Sie dann Kabel, Abschlusswiderstand oder WLAN-Empfang.

**Sperre je Gerät.** Scheitern `failures_before_block` Transaktionen eines Geräts hintereinander (Zeitüberschreitung der Antwort oder fehlerhafter Rahmen), sperrt die Plattform das Gerät für `device_retry_initial_seconds`. Jeder weitere Fehler verdoppelt die Sperre bis `device_retry_max_seconds`; ein Erfolg hebt sie auf. Während der Sperre antworten `SCHEDULED` und `MAINTENANCE` sofort mit `device_blocked`, ohne den Bus zu belegen; `CONTROL` und `MANUAL` laufen weiter, damit ein Bediener ein Gerät gezielt erreichen kann. Mit dem Sperren wechselt die Erreichbarkeit des Geräts zu `offline`; das ist ein Fehlerereignis und eine Warnung im Log (`device … is offline`). Mit dem nächsten Erfolg ist das Gerät wieder `online`. Eine Abwesenheit zu erwarteten Zeiten (z. B. ein Wechselrichter nachts, Erreichbarkeit `expected_offline`) stellen Sie mit `availability` ein (siehe „Nachts erwartet offline“).

**Ausfall der Ressource.** Verschwindet die Schnittstelle (USB-Adapter gezogen) oder bricht die TCP-Verbindung ab, wird die Ressource `failed`: Wartende und neue Transaktionen erhalten `resource_unavailable`, im Log steht nur Ressource und Fehlertyp (`resource bus1 failed: OSError`), nie ein Pfad oder Betriebssystemtext. Die Plattform schließt den alten Zugang und öffnet neu, nach 5 s, dann 10, 20 … bis höchstens 300 s, bei `http` (Geräte im LAN) bis höchstens 30 s (`reopen_initial_seconds`, `reopen_max_seconds`); gelingt es, steht `resource bus1 reopened` im Log und die Transaktionen laufen wieder. Lässt sich eine Ressource schon beim Start nicht öffnen, startet die Plattform trotzdem und versucht es mit demselben wachsenden Abstand weiter.

**Verspätete Antworten.** Nach einer Zeitüberschreitung oder einem abgebrochenen Telegramm verwirft die Plattform alles, was noch auf der Leitung ankommt, bevor das nächste Telegramm gesendet wird. Die späte Antwort eines Geräts landet so nie als Wert beim nächsten.

**Datenstrom (`serial_stream`).** Eine Ressource dieser Art gehört einem Gerät, das ohne Anfrage sendet (etwa ein Zähler mit Schnittstelle nach IEC 62056). Es gibt keine Warteschlange und keine Transaktion; genau ein Plugin liest den Datenstrom, ein zweites erhält `stream_busy`. Liest das Plugin zu langsam, hält die Plattform bis zu 64 Blöcke vor und verwirft danach den ältesten. Kommt `absence_seconds` lang kein Byte, wechselt die Erreichbarkeit zu `offline` (mit Ereignis und Warnung im Log), mit dem nächsten Byte wieder zu `online`. Fällt die Ressource selbst aus (Öffnen scheitert, Schnittstelle verschwindet), meldet sie das Gerät sofort `offline`. Ob ein Telegramm *gültig* ist, prüft das Plugin des Zählers, nicht die Ressource. Eine `multicast`-Ressource verhält sich ebenso, nur dürfen mehrere Plugins zugleich lesen: Jedes bekommt jedes Paket und hat eine eigene Warteschlange von 64 Paketen.

**Stoppen.** Beim Stoppen der Plattform lehnt die Ressource neue Transaktionen ab (`closed`); ein laufendes Telegramm darf noch enden, dann schließt die Schnittstelle. Eine lange serielle Lesung wird abgebrochen, sodass die Plattform innerhalb der Stoppfrist endet. Der Ressourcenmanager bekommt dafür die Stoppfrist abzüglich der halben Reserve, damit die Datenbank auch bei einem hängenden Zugang noch sauber schließt.

## Messwerte der Kommunikation

Gibt es Ressourcen, enthält `metrics.json` zusätzlich `bus_transactions` (Zahl der abgeschlossenen Transaktionen aller Ressourcen seit dem Start) und `resources`, je Ressource `id`, `status` (`closed`, `open`, `failed`), `waiting` (Zahl der Wartenden), `dropped_overdue`, `transactions` (abgeschlossene Transaktionen dieser Ressource seit dem Start), `connections` (Zahl der Verbindungen), `messages` (bei `mqtt` die empfangenen Nachrichten seit dem Start, jede einmal gezählt, auch wenn mehrere Integrationen sie bekommen; bei `serial_stream` die an den Leser übergebenen Blöcke; bei `multicast` die empfangenen Pakete, jedes einmal gezählt; sonst 0), `sent` (bei `mqtt` die gesendeten Veröffentlichungen: QoS 0 nach dem Schreiben, QoS 1 nach der Bestätigung; sonst 0) und `dropped` (bei `mqtt` die wegen voller Warteschlangen verworfenen und die überlesenen übergroßen Nachrichten; bei `serial_stream` die verworfenen Blöcke; bei `multicast` die Pakete, die ein zu langsamer Empfänger verloren hat).

## Weiter

- [Exporte und Internetdienste](exporte-und-dienste.md): MQTT-Export, Home Assistant, OpenWeatherMap, Forecast.Solar, aWATTar
- [Testen mit dem Simulator](testen-mit-simulator.md): Modbus-Simulator und Testplugins für Last

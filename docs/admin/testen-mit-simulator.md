# Testen mit dem Simulator

Teil der Anleitung [Betrieb aus den Quellen](betrieb-aus-quellen.md). Wie Ressourcen und Verbindungen eingetragen werden, steht in [Ressourcen und Verbindungen](ressourcen-und-verbindungen.md).

## Inhalt

- [Beispiel mit dem Simulator](#beispiel-mit-dem-simulator)
- [Testplugin `bus_load`](#testplugin-bus_load)
- [Testplugin `http_load`](#testplugin-http_load)
- [Testplugin `mqtt_load`](#testplugin-mqtt_load)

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

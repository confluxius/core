# Beispiele

Unter `examples/simulator/` liegen Werte-Dateien für den Modbus-Simulator, etwa `victron_gx.yaml` für einen Victron GX (Aufruf unter [Victron GX nachbilden](../docs/admin/testen-mit-simulator.md#victron-gx-nachbilden)).

Die Beispielplugins unter `examples/plugins/` gehören nicht zum ausgelieferten Programm, sie zeigen Plugin-Autoren je eine Plugin-Art. Um sie zu nutzen, tragen Sie den Ordner `examples/plugins` in `plugins.search_paths` der Datei `confluxius.yaml` ein. Danach lassen sie sich wie jedes andere Plugin unter `integrations` als Instanz anlegen.

**Warnung:** `stall_test` blockiert absichtlich die Ereignisschleife und ist nur für den Test der Schleifenüberwachung gedacht. Niemals in einer echten Installation aktivieren.

**Warnung:** `bus_load` erzeugt absichtlich Busverkehr (Blöcke von Halteregistern in festem Takt) und ist nur als Last für Messungen der Kommunikationsschicht gedacht, kein Vorbild für echte Plugins. Er braucht eine Ressource mit dem Adapter `modbus_rtu` oder `modbus_tcp` und eine `connection` unter `integrations`; ohne Gegenstelle oder mit kleinem `interval_seconds` belastet er den Bus und das Gerät unnötig.

**Warnung:** `http_load` liest in festem Takt (Vorgabe 5 Sekunden) einen Wert aus einem JSON-Dokument per HTTP und ist wie `bus_load` nur als Last für Messungen gedacht. Er braucht eine Ressource `kind: http` mit dem Adapter `http` und eine `connection` unter `integrations` (ohne `address`); Einstellungen `path` (Vorgabe `/status`), `field` (Vorgabe `power_w`) und `interval_seconds` (1 bis 3600). Als Gegenstelle dient `python -m confluxius.simulator http --port 8080 --auth digest`; Benutzer `admin`, Passwort `secret`.

**Warnung:** `mqtt_load` zählt die Nachrichten eines Themenfilters und veröffentlicht den Zählerstand in festem Takt (Vorgabe 5 Sekunden); er ist wie `http_load` nur als Last für Messungen gedacht. Er braucht eine Ressource `kind: mqtt` mit dem Adapter `mqtt` und eine `connection` unter `integrations`; Einstellungen `subscribe` (Pflicht, Themenfilter), `publish_topic` (Vorgabe leer: nicht veröffentlichen) und `interval_seconds` (0,1 bis 3600). Der Zählerstand steht als Messpunkt `received`; auf `publish_topic` geht er mit QoS 1 hinaus. Als Gegenstelle dient `python -m confluxius.simulator mqtt --port 1883 --user admin --password secret --tick load/tick:1`.

## `bus_load` mit dem Simulator ausprobieren

Ohne Hardware dient der Modbus-Simulator der Plattform als Gegenstelle. In einem Terminal:

```
python -m confluxius.simulator tcp --port 1502 --rtu --units 1 --registers 200 --baud 2400
```

Dazu in `confluxius.yaml` (Pfad zum Quellverzeichnis anpassen):

```yaml
plugins:
  search_paths: [/pfad/zum/quellverzeichnis/examples/plugins]
resources:
  - id: bus1
    kind: tcp
    host: 127.0.0.1
    port: 1502
    adapter: modbus_rtu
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

Die Plattform liest dann alle 5 Sekunden 20 Halteregister der Einheit 1; `bus_transactions` in `metrics.json` zählt mit. Unter Linux bildet `python -m confluxius.simulator pty --baud 2400 --units 1` eine serielle Schnittstelle nach (Ressource `kind: serial` mit dem ausgegebenen Pfad). Einzelheiten stehen unter [Testen mit dem Simulator](../docs/admin/testen-mit-simulator.md).

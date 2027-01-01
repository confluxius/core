# Plugin-Entwicklerhandbuch (API 0.33.4)

Dieses Handbuch beschreibt, wie ein Plugin für die Plattform confluxius aufgebaut ist und was die Plattform von ihm verlangt. Es beschreibt den Stand der Plugin-API **0.33.4**. Solange die API-Version unter 1.0.0 liegt, kann sie noch brechen (siehe „API-Version und Stabilität“).

Vier Beispielplugins liegen unter `examples/plugins/`, je eines pro Art: `example_protocol`, `example_device`, `example_service` und `example_export`. Die Verzeichnisse `stall_test`, `bus_load` und `http_load` sind Testplugins (Schleifenüberwachung bzw. Last auf Bus und HTTP) und kein Vorbild. Wie man die Beispiele einbindet, steht in `examples/README.md`.

Plugin-Code importiert nur die Standardbibliothek, das Paket `confluxius.plugin_api`, das eigene Paket `confluxius_plugins.<id>` und die im Manifest unter `requires` genannten Pakete. Alles andere aus `confluxius` ist nicht Teil der API; das Vertragstest-Kit meldet es als Fehler. Eine Ausnahme gilt nur für mitgelieferte Plugins unter `src/confluxius/integrations/<id>/` (siehe „Erlaubte Importe“).

## Inhalt

- [Aufbau eines Plugin-Verzeichnisses](#aufbau-eines-plugin-verzeichnisses)
- [Manifest](#manifest)
- [Die vier Arten](#die-vier-arten)
- [Der Kontext](#der-kontext)
- [Lebenszyklus](#lebenszyklus)
- [Verbindungen und Transaktionen](#verbindungen-und-transaktionen)
- [Formularvertrag](#formularvertrag)
- [Profilformat](#profilformat)
- [Lesen durch die Plattform](#lesen-durch-die-plattform)
- [Prüfsummen und Rahmung](#prüfsummen-und-rahmung)
- [Übersetzungen und Namensräume](#übersetzungen-und-namensräume)
- [Vertragstest-Kit](#vertragstest-kit)
- [API-Version und Stabilität](#api-version-und-stabilität)
- [Binäre Abhängigkeiten](#binäre-abhängigkeiten)
- [Einrichtung im Assistenten (neu in 0.15.0)](#einrichtung-im-assistenten-neu-in-0150)
- [Anzeige in der Geräteliste (neu in 0.16.0)](#anzeige-in-der-geräteliste-neu-in-0160)
- [Dienst mit Gerät (neu in 0.17.0)](#dienst-mit-gerät-neu-in-0170)
- [Werte beobachten (neu in 0.18.0)](#werte-beobachten-neu-in-0180)
- [Aus der Historie senden (neu in 0.22.0)](#aus-der-historie-senden-neu-in-0220)
- [Kompatibilitätsliste](#kompatibilitätsliste)

## Aufbau eines Plugin-Verzeichnisses

Ein Plugin ist ein Verzeichnis; sein Name entspricht üblicherweise der Plugin-Kennung (maßgeblich ist die Kennung im Manifest):

```
example_device/
  manifest.yaml        Pflicht: was das Plugin über sich aussagt
  __init__.py          Pflicht (darf leer sein)
  plugin.py            Einstiegsmodul; der Name steht im Manifest unter entry
  locales/
    en.json            Pflicht: alle Texte des Plugins auf Englisch
    de.json            empfohlen; weitere Sprachen sind weitere Dateien
  profiles/            nur Geräteintegrationen
    ex_1000.yaml       ein Geräteprofil je Datei, Dateiname = Profilschlüssel
  tests/               optional: die Tests des Plugins (pytest); der Vertragstest prüft den Ordner nicht
```

Die Tests eines Plugins liegen im Unterordner `tests` des Plugins (bei den mitgelieferten Plugins `src/confluxius/integrations/<id>/tests/`). Der Ordner darf pytest und die Plattform frei importieren; die Prüfung der erlaubten Importe und des Beendens des Prozesses überspringt ihn, und die Plattform lädt ihn nie. Tests, die die ganze Anwendung starten oder mehrere Plugins zusammen prüfen, liegen zentral in `tests/`.

Die Plattform findet ein Plugin, indem sie in den Suchverzeichnissen jedes direkte Unterverzeichnis mit einer `manifest.yaml` aufnimmt. Gesucht wird im Verzeichnis der mitgelieferten Plugins und danach in den Verzeichnissen von `plugins.search_paths`. Eine Plugin-Kennung, die zum zweiten Mal vorkommt, wird abgelehnt (`duplicate_plugin`).

Geladen wird ein angenommenes Plugin per Pfad als Paket `confluxius_plugins.<id>`. Das Plugin-Verzeichnis muss deshalb nicht auf `sys.path` stehen, und innerhalb des Plugins gelten relative Importe oder der volle Name `confluxius_plugins.<id>.<modul>`. Abgelehnte Plugins werden nie importiert: Das Manifest wird gelesen und geprüft, ohne dass Code des Plugins läuft.

## Manifest

Die Datei `manifest.yaml` ist eine Gruppe von Feldern. Unbekannte Felder und falsche Typen führen zur Ablehnung mit `manifest_invalid`; die Meldung nennt das Feld und den Grund.

```yaml
id: example_device
version: 0.1.0
kind: device
entry: plugin:ExampleDevice
api: ">=0.33,<0.34"
platforms: [linux-armv7, linux-aarch64, linux-x86_64]
adapters: [loopback]
entity_types: [sensor, number]
controls: [charge_power_settable]
```

| Feld | Pflicht | Bedeutung |
| --- | --- | --- |
| `id` | ja | Plugin-Kennung. Kleinbuchstaben, Ziffern und Unterstrich, beginnt mit einem Buchstaben, höchstens 64 Zeichen (`[a-z][a-z0-9_]{0,63}`). Sie ist der Namensraum der Texte und Teil der internen Kennungen von Geräten und Entitäten; sie darf sich nie ändern, sonst verliert ein Gerät seine Historie |
| `version` | ja | Version des Plugins (Text) |
| `kind` | ja | `protocol`, `device`, `service` oder `export` |
| `entry` | ja | `<modul>:<Klasse>`, das Modul relativ zum Plugin-Paket, zum Beispiel `plugin:ExampleDevice` |
| `api` | ja | Bereich der benötigten Plugin-API als Versionsbereich nach PEP 440, zum Beispiel `">=0.33,<0.34"` |
| `platforms` | ja | Nicht leere Liste der unterstützten Plattformen, siehe unten |
| `name_key` | nein | Übersetzungsschlüssel des Anzeigenamens (Vorgabe `name`) |
| `description_key` | nein | Übersetzungsschlüssel der Beschreibung (Vorgabe `description`) |
| `category` | nein | Abschnitt im ersten Schritt von „Gerät einrichten“: `inverter` (Wechselrichter und Speicher), `meter` (Stromzähler und Messmodule), `switch` (Schalter und Netzwerkgeräte) oder `service` (Dienste und Berechnungen). Ohne Angabe steht das Plugin unter „Weitere“ (neu in 0.31.0) |
| `python` | nein | Versionsbereich für Python (Vorgabe `">=3.11"`) |
| `requires` | nein | Python-Abhängigkeiten als Anforderungen nach PEP 508, zum Beispiel `pymodbus>=3.6` |
| `adapters` | nein | Protokolladapter, die das Plugin braucht (von Protokoll-Plugins unter `provides_adapters` bereitgestellt) |
| `provides_adapters` | nein | nur Protokoll-Plugins: die Adapter, die sie anbieten |
| `cpu_intensive` | nein | `true`, wenn das Plugin viel Rechenzeit braucht, etwa in der Nachbearbeitung (Vorgabe `false`) |
| `entity_types` | nein | Entitätstypen, die das Plugin liefert: `sensor`, `number`, `switch`, `select`, `button`, `text` |
| `controls` | nein | Schlüssel der Steuerfunktionen, die das Plugin anbietet |
| `reads_history` | nein | nur Exportplugins: `true`, wenn das Plugin aus der Historie sendet (siehe „Aus der Historie senden“); bei anderen Arten wird das Manifest abgelehnt (`only_for_export`) (neu in 0.22.0) |

### Die fünf Plattformkennungen

`platforms` enthält mindestens eine, im Normalfall alle fünf Kennungen:

| Kennung | System |
| --- | --- |
| `linux-armv7` | Raspberry Pi 2 (32-Bit-Userland) |
| `linux-aarch64` | Raspberry Pi 4 (64-Bit-System) |
| `linux-x86_64` | Linux auf PC |

Die Plattform bestimmt ihre Kennung aus dem laufenden Interpreter, nicht aus dem Kernel: Ein 32-Bit-Userland auf einem 64-Bit-Pi-Kernel ist `linux-armv7`. Windows wird seit 0.33.1 nicht mehr unterstützt: Nennt ein Manifest noch `windows-x86` oder `windows-x86_64`, übergeht die Plattform diese Einträge mit einer Warnung im Log, das Plugin lädt weiter; das Vertragstest-Kit nennt sie als Hinweis (`platforms_retired`). Gibt ein Plugin nicht alle drei Kennungen an, nennt das Vertragstest-Kit die fehlenden als Hinweis; ob die Beschränkung gewollt ist, entscheidet der Autor.

### Was beim Prüfen abgelehnt wird

Die Plattform prüft das Manifest gegen die laufende Umgebung und nennt jeden Grund einzeln:

| Code | Bedeutung |
| --- | --- |
| `manifest_unreadable` | `manifest.yaml` ist nicht lesbar oder keine Gruppe von Feldern |
| `manifest_invalid` | ein Feld fehlt, hat den falschen Typ oder einen ungültigen Wert (auch ungültige Versionsbereiche und Anforderungen) |
| `duplicate_plugin` | die Kennung kommt ein zweites Mal vor |
| `api_incompatible` | der Bereich unter `api` enthält die Version der Plattform nicht |
| `python_incompatible` | der Bereich unter `python` enthält die laufende Python-Version nicht |
| `platform_unsupported` | die Kennung dieses Systems steht nicht unter `platforms` |
| `adapter_missing` | ein unter `adapters` genannter Adapter wird von keinem angenommenen Protokoll-Plugin angeboten |
| `dependency_missing` | ein Paket aus `requires` ist nicht installiert |
| `dependency_conflict` | ein Paket ist installiert, aber in einer unpassenden Version |
| `entry_failed` | der Import des Einstiegsmoduls ist gescheitert; im Log stehen Ausnahmetyp und Stapelrahmen (Datei, Zeile, Funktion), nie der Text der Ausnahme; in allen anderen Fällen stehen die Stapelrahmen nur bei der Protokollstufe `DEBUG` im Log |
| `wrong_kind` | die Einstiegsklasse passt nicht zur Art im Manifest |

Anforderungen mit einer Umgebungsmarkierung (`; sys_platform == "win32"`), die auf diesem System nicht zutrifft, werden übersprungen. Vorabversionen zählen als passend. `cpu_intensive` ist kein Ablehnungsgrund, sondern auf dem Pi 2 (`linux-armv7`) eine Warnung im Log.

Protokoll-Plugins werden zuerst geprüft; die Adapter, die angenommene Protokoll-Plugins anbieten, zählen für alle anderen Plugins.

## Die vier Arten

Jede Art hat eine Basisklasse in `confluxius.plugin_api`. Der Einstieg muss eine Unterklasse der Basisklasse der im Manifest angegebenen Art sein.

| Art | Basisklasse | Bekommt | Liefert | Darf nicht |
| --- | --- | --- | --- | --- |
| Protokolladapter | `ProtocolAdapter` | eine geöffnete Ressource | generische Lese- und Schreiboperationen oder dekodierte Telegramme | Herstellerwissen enthalten |
| Geräteintegration | `DeviceIntegration` | Communication Session oder Datenstrom, Geräteprofile, Konfiguration | Entitätsbeschreibungen, Lesegruppen oder Zuordnung gemeldeter Werte, Dekodierung, Schreibpunkte | Schnittstellen selbst öffnen, eigene Timer starten |
| Serviceintegration | `ServiceIntegration` | HTTP- oder MQTT-Session, Konfiguration | Entitäten und Zustände, auch Prognosereihen | Geräte direkt ansprechen |
| Exportintegration | `ExportIntegration` | abonnierte Zustände, Historienabfragen | Zustellstatus | Geräteplugins kennen |

Ressourcen und Verbindungen gibt es für serielle Anschlüsse, TCP und HTTP (siehe „Verbindungen und Transaktionen“); der Protokolladapter liefert über `client(adapter, link)` den Client einer Transaktion. Der Scheduler liest die Lesegruppen einer Geräteintegration mit Profil (siehe „Lesen durch die Plattform“).

Zwei Regeln setzt die Plattform bereits durch:

- Eine Geräteintegration, die gelesen wird, überschreibt `run()` nicht (keine eigenen Timer). Wann gelesen wird, entscheidet der Scheduler; die Integration beschreibt nur, was gelesen werden soll. Die Basisklasse wartet in `run()` nur. Nur eine Geräteintegration, deren Gerät selbst sendet (Datenstrom, `connection().stream()`), überschreibt `run()` und nimmt dort die Werte entgegen. Sie setzt dafür das Klassenattribut `learns_devices = True`: Die Plattform ruft dann `discover()` nicht auf und registriert und plant beim Start nichts; die Integration registriert ihre Geräte in `run()` aus den empfangenen Daten (`register_device`). Ohne `learns_devices` meldet das Vertragstest-Kit ein überschriebenes `run()` als Fehler `device_runs_own_task`.
- Eine Geräteintegration kann dem Einrichtungsassistenten Rollen für ihre Messpunkte vorschlagen: das optionale Klassenattribut `suggested_roles: ClassVar[Mapping[str, str]]` (Punktname → Rolle, zum Beispiel `{"obis_1_0_1_8_0_255": "grid_import"}`). Es gehört nicht zur Plugin-API und ändert ihre Version nicht; die Plattform liest es mit `getattr(klasse, "suggested_roles", {})`. Bei einer Integration mit Geräteprofil kommt die Vorgabe aus der Rolle des Profils.
- Nur Exportintegrationen und Geräteintegrationen mit `learns_devices` dürfen `subscribe_states()` aufrufen; für andere wirft es `PluginError("not_allowed")`. Geräteintegrationen sehen nur Zustände der Geräte, die ihre Instanz selbst registriert hat.

Dienst-, Export- und Protokoll-Plugins dürfen `run()` überschreiben und darin ihren eigenen Takt über `context.sleep()` führen.

Gemeinsame Methoden der Basisklasse `Plugin`:

| Methode | Aufgabe |
| --- | --- |
| `async setup(context)` | Pflicht. Richtet die Instanz ein. Dauer ist durch `plugins.setup_timeout_seconds` begrenzt |
| `async run()` | läuft, solange die Instanz läuft; Vorgabe wartet bis zum Abbruch |
| `async stop()` | gibt Betriebsmittel frei; Dauer begrenzt durch `plugins.stop_timeout_seconds` |
| `async options(source, values)` | liefert die ermittelte Auswahlliste für ein Feld mit `options_from` |
| `async check(step, values)` | prüft die Angaben eines Formularschritts gegen das Gegenüber und liefert feldgenaue `FieldError` |

Klassenattribute: `settings_schema` (ein `Field` vom Typ `object`, Vorgabe: keine Einstellungen) und `form` (optional, siehe „Formularvertrag“).

`DeviceIntegration` hat zusätzlich `async discover() -> Discovery` (Pflicht) und `postprocess(point, values)` für Punkte mit `postprocess: true` (siehe „Stufen der Wertaufbereitung“).

### Das Erkennungsergebnis

`discover()` liefert ein `Discovery`:

- `device_key`: stabile Kennung des Geräts, etwa die Seriennummer oder Hardware-Adresse, **nie die Netzwerkadresse**;
- `name`, `manufacturer`, `model`, `firmware`;
- `entities`: Tupel von `EntityDescription` (`point`, `name`, `entity_type`, `measurement_class`, `unit` und weitere Angaben wie `value_behavior`, `sign_convention`, `role`, `source_rank`);
- `read_groups`: `ReadGroup` mit `name`, `points`, `interval_seconds` und `contiguous` (das Gerät braucht einen unterbrechungsfreien Lesevorgang); Hilfspunkte, die keine Entität sind, dürfen in Lesegruppen stehen;
- `write_points`: `WritePoint` mit Grenzen (`minimum`, `maximum`, `step`), `confirm_seconds`, `tolerance` und `min_interval_seconds`, seit 0.24.0 auch `output`, `kind` und `action` (siehe „Neu in 0.24.0“); jeder Schreibpunkt muss auf einen Entitätspunkt zeigen. Die Liste sagt, welche Punkte das Gerät hat; Grenzen und Ausgangsangaben nimmt die Plattform nur aus dem verwendeten Profil;
- `capabilities`: `Capability` mit `key`, `point` und optionalen Grenzen;
- `push_interval_seconds`: erwarteter Abstand gemeldeter Werte bei Geräten, die von sich aus senden.

Die Leseintervalle gehören nicht in die gespeicherte Entitätsbeschreibung; sie kommen bei jedem Einrichten aus dem Erkennungsergebnis, und aus ihnen berechnet die Plattform, wann ein Wert als veraltet gilt. Messwerte sind `Decimal`, nie `float`; NaN und unendlich werden abgelehnt. Schreibpunkte und Fähigkeiten beschreibt das Plugin; geschrieben wird über `DeviceIntegration.write`. Der Befehlskern (Zustände, Prüfung gegen `minimum`, `maximum` und `step`, Deduplizierung, Mindestabstand `min_interval_seconds`, Bestätigungsfrist `confirm_seconds` und `tolerance`) liest diese Angaben aus dem `WritePoint`.

## Der Kontext

`setup()` bekommt einen `PluginContext`; das ist der einzige Weg, auf dem ein Plugin die Plattform erreicht.

| Mitglied | Bedeutung |
| --- | --- |
| `instance_id`, `plugin_id` | Kennung der Instanz (aus `integrations`) und des Plugins |
| `settings` | die geprüften Einstellungen, Vorgaben des Schemas eingesetzt; geheime Felder sind `Secret`-Objekte (`.reveal()`), die beim Ausgeben nichts zeigen |
| `log` | Logger `confluxius.plugin.<instance_id>` |
| `profiles` | die geladenen Geräteprofile; leer bei anderen Arten |
| `profile`, `variant` | Profil und Variante, die der Administrator für diese Instanz gewählt hat (`DeviceProfile`, `ProfileVariant`); `None`, wenn nicht angegeben (neu in 0.6.0) |
| `utc_now()`, `monotonic()`, `sleep(seconds)` | Uhr der Plattform; für Fristen und Abstände immer diese Methoden verwenden, nicht `time` oder `asyncio.sleep` |
| `register_device(discovery)` | meldet das Gerät und seine Entitäten an und liefert die Gerätekennung; erneutes Anmelden aktualisiert |
| `publish(device_key, point, value, *, measured_at=None, quality=Quality.VALID)` | meldet einen Wert; `True`, wenn angenommen |
| `connection()` | die `Connection` zur konfigurierten Ressource und Adresse (siehe „Verbindungen und Transaktionen“); `PluginError("no_connection")`, wenn die Instanz keine hat |
| `evaluate(device_key, profile, raws, *, group="telegram")` | für Plugins, die Werte selbst empfangen (ein Zähler, der Telegramme sendet): schickt die Rohwerte durch die Wertaufbereitung der Variante `stream` des Profils und liefert je Punkt ein `PointResult` (neu in 0.7.0); siehe unten |
| `subscribe_states(maxsize=100)` | nur Exportintegrationen und Geräteintegrationen mit `learns_devices`: Strom der Zustände als `StateView` mit der Zahl verworfener Meldungen in `.dropped` |
| `snapshot_states()` | nur Exportintegrationen: der aktuelle Zustand jeder aktiven Entität, die einen hat, als Liste von `StateView`, sortiert nach `entity_id` (neu in 0.10.0) |
| `describe_entities()` | nur Exportintegrationen: die Beschreibung jeder aktiven Entität als Liste von `EntityInfo`, sortiert nach `entity_id` (neu in 0.11.0) |
| `wait_registry_change(after=0)` | nur Exportintegrationen: wartet, bis die Änderungsnummer größer als `after` ist, und liefert sie (neu in 0.11.0; seit 0.19.0 zählt auch eine geänderte Auswahl des Ziels) |
| `is_exported(entity_uid)` | nur Exportintegrationen: ob die Auswahl des Ziels diese Entität gerade hinauslässt; `False` nur für abgewählte und (seit 0.24.0) für Knöpfe, die nie exportiert werden, `True` auch für unbekannte (neu in 0.19.0) |
| `history_feed(selection=None)` | nur Exportintegrationen mit `reads_history`: die aufgezeichneten Werte ab dem Stand des Ziels (siehe „Aus der Historie senden“); `None`, wenn die Plattform keine Historie führt (neu in 0.22.0) |

`publish()` nimmt nur Werte für Punkte an, die dieses Plugin selbst angemeldet hat und die aktiv sind. Alles andere (unbekannt, fremd, inaktiv) liefert `False` und wird nur gezählt. Die Qualität eines Wertes ist `valid`, `stale`, `implausible` oder `unavailable`.

**Eigene Werte auswerten (`evaluate`).** Ein Gerät, das von sich aus sendet, wird nicht von der Plattform gelesen; das Plugin empfängt die Werte in seinem `run()`. Damit sie dieselbe Aufbereitung durchlaufen wie gelesene Werte (Dekodieren, Umrechnen, Plausibilität), ruft das Plugin `context.evaluate(device_key, profile, raws)` auf. `raws` bildet Punktnamen auf Rohwerte ab (`Raw`); verwendet wird die Variante `stream` des Profils. Das Ergebnis ist je Punkt ein `PointResult(value, quality, reason)`. `evaluate()` **veröffentlicht nichts**: ob und wie oft ein Wert mit `publish()` gemeldet wird, entscheidet das Plugin selbst, etwa nach einer eigenen Drosselung. Die Plattform merkt sich je Gerät und Punkt den letzten gültigen ausgewerteten Wert für die Plausibilitätsprüfung (unabhängig davon, ob das Plugin ihn veröffentlicht hat) und zeigt den letzten Lauf je `group` in der Diagnose des Geräts. Fehler: `PluginError("unknown_device")` für ein nicht angemeldetes Gerät, `"no_stream_variant"` ohne Variante `stream`, `"processing_failed"` bei einem Fehler in der Aufbereitung (ohne Fehlertext), `"group_conflict"`, wenn `group` so heißt wie eine Lesegruppe desselben Geräts, und `"closed"` nach dem Stoppen. Gruppennamen müssen feste Zeichenketten sein (wenige je Gerät), da je Gruppe ein Lauf und Zähler gehalten wird. `evaluate()` führt keine `postprocess`-Stufen aus.

**Rohwerte in der Rückmeldung.** Was ein Leser liefert oder über `evaluate()` kommt, und die Schlüssel der `ReadRequest` können in einem Rückmeldebericht stehen, den der Anwender verschickt. Kennungen (Seriennummer, Adressen, Zugangsdaten) gehören deshalb nicht in Schlüssel. Die Seriennummer gehört in `identify.serial`, dann hält die Plattform sie zurück; den Inhalt von Textpunkten (`decode.type: string`) legt sie nie bei. Einen Bericht gibt es für jedes Gerät, das mit einem Profil gelesen wird, geprüft oder nicht, auch wenn das Plugin das Profil erst mit `use_profile` übergibt.

**Neu in 0.8.0: das Profil aus der Laufzeiterkennung (`use_profile`).** Ein Plugin mit `learns_devices` kennt sein Gerät erst, wenn es es erkannt hat (zum Beispiel nach einer Abfrage der Geräteart), und wählt dann selbst das Profil. `use_profile(discovery, profile, variant) -> str` meldet das Gerät an wie `register_device` und gibt die `device_uid` zurück. Danach liest die Plattform es über die Lesegruppen in `discovery.read_groups`, gemäß der Variante `variant` (ihr Name) von `profile`; den Leser liefert die Verbindung der Instanz. Ein zweiter Aufruf (das Gerät wurde neu erkannt) ersetzt alle Lesejobs der Instanz. Ohne `learns_devices` gibt es `PluginError("not_learning")`, bei einem unbekannten Variantennamen `PluginError("unknown_variant")`. Der Verbindungstest (`probe`) wartet bei solchen Plugins bis zu `probe_seconds` auf die Jobs, bevor er den Strompfad wählt.

**Neu in 0.8.0: Anmeldecodes.** `CommunicationError` kennt `auth_required` (das Gerät verlangt eine Anmeldung, es sind keine Zugangsdaten konfiguriert) und `auth_failed` (das Gerät hat die Zugangsdaten abgelehnt).

**Neu in 0.8.0: `name_params` an der Entitätsbeschreibung.** `EntityDescription` hat das optionale Feld `name_params` (Vorgabe leer): Werte für Platzhalter im Namenstext, etwa `name_params={"channel": "2"}` für den Text `"Relais {channel}"`. So unterscheiden sich gleichartige Kanäle eines Geräts in der Oberfläche. Man kann eine Abbildung angeben; sie wird als sortierte Paare gespeichert (`name_params_map` liefert sie als Wörterbuch). Die Status-API gibt sie als `name_params` aus und setzt sie in `name_en` ein.

**Neu in 0.8.0: `subscribe_states()` für lernende Geräteplugins.** Auch Geräteintegrationen mit `learns_devices` dürfen den Zustandsstrom abonnieren. Sie sehen darin nur die Zustände der Geräte, die ihre Instanz selbst angemeldet hat (der Strom ist darauf gefiltert). Das Shelly-Plugin nutzt das, um zu merken, dass ein Gerät ausgefallen ist oder zurückkehrt, und es dann neu zu befragen.

**Neu in 0.8.0: Adressierung `path` mit `request`.** Ein HTTP-Profil adressiert seine Punkte mit `addressing: path`. Die Abfrage steht je Punkt unter `request` oder für die Variante in der Option `request`; die Punkte einer Abfrage liest die Plattform zusammen mit einem einzigen GET (Einzelheiten in der Tabelle unter „Adressierungsarten“). Die Anmeldecodes `auth_required` und `auth_failed` (siehe oben) meldet der HTTP-Leser, wenn das Gerät mit 401 antwortet.

**Neu in 0.8.0: Verhalten der Plattform bei Ausfall und Neustart.** Schlagen 3 Leseläufe einer Lesegruppe nacheinander mit einem Kommunikationsfehler fehl, setzt die Plattform die Entitäten dieser Gruppe einmalig auf `unavailable` (der letzte Wert bleibt erhalten); der nächste gültige Lauf macht sie wieder gültig. Gezählt wird je Punkt: Beantwortet das Gerät nur einen Teil der Anfragen, bleiben die gelesenen Punkte gültig, und nur die in 3 Läufen nacheinander fehlenden werden `unavailable`. Fehler, die nichts über das Gerät sagen (zum Beispiel ein Fehler der Aufbereitung oder `transaction_limit`), zählen nicht mit. Nach einem Neustart sind wiederhergestellte Zustände zunächst `stale`; bestätigt sie nicht innerhalb von `scheduler.restore_grace_seconds` (Vorgabe 60 Sekunden) ein neuer Wert, werden sie `unavailable`. Bekannte Grenze: Wird ein Gerät getauscht, während die Plattform angehalten ist, erkennt sie das nicht als Gerätewechsel; die alten Entitäten werden nach der Karenzzeit `unavailable`, aber nicht verwaist.

**Neu in 0.10.0: für Exportplugins.**
- `StateView` hat drei weitere Felder: `unit` (Einheit der Entität oder `None`), `integration` (Kennung der Instanz, die das Gerät angemeldet hat; leer, solange keine laufende Instanz es angemeldet hat, etwa beim Start) und `device_key`.
- `snapshot_states()` liefert den Stand aller aktiven Entitäten, etwa um ihn nach dem Wiederverbinden mit einem Ziel erneut zu senden.
- Eine Plugin-Klasse kann `counters(self) -> Mapping[str, int]` überschreiben; die Status-API zeigt die Werte der laufenden Instanz unter `counters` (Vorgabe `{}`).
- Das Modul `confluxius.plugin_api.export` enthält den Unterbau, den `mqtt_export` nutzt: `SELECTION_SCHEMA` (Gestalt von `include` und `exclude`), `Selection.from_settings(include, exclude).selects(view)`, `LatestPending` (höchstens ein wartender Wert je Entität: `put`, `take`, `put_back`) und `Backoff` (1, 2, 4 … höchstens 60 Sekunden).
- Wirft `setup()` einen `PluginError` mit einem Code für einen Konfigurationsfehler (bisher `status_topic_required`, `location_required` und `appid_required`; neue Codes gehören in `CONFIGURATION_CODES` in `plugins/problems.py` samt Texten `plugin.error.*` und `plugin.hint.*`), scheitert die Instanz sofort, ohne Wiederholungen, und zeigt diesen Code mit seinen `params` als Problem. Jeder andere Fehler in `setup()`, auch ein anderer `PluginError`, bleibt `setup_failed` und wird wiederholt.
- `context.location` (neu in 0.17.0) ist der Standort der Anlage als `SiteLocation(latitude, longitude)` (beide `float`) oder `None`, wenn der Anwender keinen vollständigen Standort (Breite und Länge) eingetragen hat. Ein Plugin, das einen Ort braucht (Wetter, Sonnenstand), nimmt ihn als letzte Rückfalleinstellung und meldet bei `None` selbst einen Konfigurationsfehler; es erfindet keinen Ort.

**Neu in 0.14.0: Reihen für Zukunftswerte.** Dienste (Strompreise, Wetterprognose) liefern Werte mit Gültigkeitszeitraum statt eines einzelnen Zustands. Die Plattform speichert sie versioniert in `series.db`.
- `await context.publish_series(name, points, *, resolution=DEFAULT_RESOLUTION, unit="")` legt `points` (eine Folge von `SeriesPoint(start, value)`; `start` in UTC und an `resolution` ausgerichtet, aufsteigend; `value` ein endlicher `Decimal`) als nächste Version der Reihe `<Instanzkennung>/<name>` ab und liefert `SeriesResult(key, version, created)`. Gleichen die Punkte, die Auflösung und die Einheit der jüngsten Version, wird **nichts** geschrieben (`created` ist `False`, `version` die bestehende); eine Wiederholung jede Minute kostet also nur einen Zähler. `name` passt auf `[a-z][a-z0-9_]{0,63}`, `unit` ist freier Text bis 16 Zeichen (die Plattform rechnet nichts um; schreiben Sie die Einheit hinein, zum Beispiel `ct/kWh`), höchstens 10 000 Punkte.
- Ein Plugin schreibt **nur unter seinem eigenen Präfix**: der Schlüssel entsteht aus der Instanzkennung. Zwei baugleiche Geräte (`sgi_1`, `sgi_2`) behalten so getrennte Reihen gleichen Namens. Es gibt keine Möglichkeit zu löschen; alte Versionen räumt die Plattform nach `storage.series.keep_days` (Vorgabe 90 Tage) auf, die jüngste Version bleibt immer.
- `await context.read_series(key, *, version=None, as_of=None)` liest **jede** Reihe (auch die einer anderen Instanz, etwa den Preis eines Dienstes): ohne Angabe die jüngste Version, mit `version` eine bestimmte, mit `as_of` (UTC) die Version, die zu diesem Zeitpunkt die neueste war; `None`, wenn es keine gibt. So lässt sich nachvollziehen, welche Prognose zum Entscheidungszeitpunkt galt.
- Fehler als `PluginError` mit festem Code: `invalid_series` (Parameter `field`: `name`, `unit`, `resolution` oder `points`), `invalid_parameter` (Parameter `name`: `version` keine ganze Zahl oder kleiner 1, `as_of` kein `datetime` oder ohne UTC, `version` und `as_of` zugleich), `series_unavailable` (Speicher abgeschaltet oder gestört; beim nächsten Abruf erneut versuchen), `series_not_allowed` (Protokolladapter dürfen keine Reihen nutzen), `closed`.
- Lesen kann auch die Status-API (`GET /api/v1/series`); die Plattform kennt keine Schreibroute.
- `Series` hat das neue Feld `unit` (Vorgabe leer); `SeriesResult` liegt in `confluxius.plugin_api`.
- Beispiel (Dienst, der einmal am Tag Preise abruft):

  ```python
  async def run(self):
      while True:
          prices = await self._fetch()  # list of (start_utc, Decimal) in ct/kWh
          points = [SeriesPoint(start, value) for start, value in prices]
          result = await self.context.publish_series(
              "price", points, resolution=timedelta(hours=1), unit="ct/kWh"
          )
          self.context.log.info("price series version %d", result.version)
          await self.context.sleep(6 * 3600)
  ```

- Migration von 0.13: nur die Version im Manifest ändert sich (`api: ">=0.14,<0.15"`); alles andere kam nur hinzu.

**Neu in 0.32.0: Schreiben über Profile (`PointWriter`).** Ein Plugin, das nur aus einem Profil besteht, kann seit dieser Version schreiben, ohne `write` zu überschreiben: Der Protokolladapter liefert den Schreiber, die Plattform den Rest. Für Plugin-Code kam alles nur hinzu; ein Plugin aus 0.31 braucht den neuen Versionsbereich im Manifest (`api: ">=0.32,<0.33"`). Profile mit einem `write:`-Block müssen angepasst werden: `min_interval_seconds` ist jetzt Pflicht und `tolerance` muss kleiner als `step` sein (siehe „Migration 0.31 nach 0.32“).
- `PointWriter` (`confluxius.plugin_api`, neben `PointReader`): `addressing` und `await write(client, address, data)`. Der Schreiber bekommt **fertige Rohdaten** (Registerwörter oder ein Bit) und eine Adresse, nie einen Anwenderwert. Er wirft `ValueError`, bevor etwas gesendet ist, wenn die Adresse diese Daten nicht aufnehmen kann, und `WriteRefused(code)`, wenn das Gerät sicher nicht danach gehandelt hat; jeder andere Fehler lässt den Ausgang unbekannt.
- `ProtocolAdapter.writer(adapter)` liefert den `PointWriter` einer Adressierung; Vorgabe `None` (der Adapter kann nichts nach Profil schreiben). Ein Plugin, das `write` selbst überschreibt (Shelly, Tasmota), hat Vorrang.
- `WriteResult(readback, unchanged=False)`: `unchanged=True` sagt, dass der Sollwert schon im Gerät stand und **nichts gesendet** wurde; der Befehl gilt als bestätigt (Grund `unchanged` im Befehlsprotokoll) und zählt trotzdem für `min_interval_seconds`.
- `Connection.transaction(..., respect_health=False)`: Mit `respect_health=True` wird auch eine Steuertransaktion mit `device_blocked` abgelehnt, solange die Gesundheitsprüfung das Gerät sperrt. Der Profilschreiber macht daraus `WriteRefused("device_unhealthy")`.
- `WritePoint.values`: die erlaubten Rohwerte eines Umschalters, wenn sie Lücken haben (zum Beispiel 0, 1, 3); leer heißt „nur Grenzen und Schritt“.
- Die Plattform schreibt für ein Profil-Plugin nur, wenn das verwendete Profil `field_tested`, `verified_document` oder `device_reported` ist, unverändert vom Plugin stammt (nie ein lokal geändertes, nie ein nur bestätigtes) und der Adapter einen `writer` hat. Sie rechnet den Wert über die Umkehrung der Lesestufen in Rohdaten um: **exakt oder gar nicht**, nie gerundet (`value_not_representable`); `normalize`, `combine`, `formula`, `map` und `postprocess` am Punkt verbieten das Schreiben schon beim Laden. Vor dem Schreiben liest sie den Rücklesepunkt frisch; stimmt er innerhalb von `tolerance` überein, wird nicht geschrieben (`unchanged`). Feste Ablehnungscodes: `value_not_representable`, `device_rejected_function`, `device_rejected_address`, `device_rejected_value` (Modbus-Ausnahmen 01, 02, 03), `device_unhealthy`, `write_target_mismatch`; dazu die Codes der Befehlsprüfung `bad_value`, `out_of_range`, `bad_step` und `too_soon`.
- Der `write:`-Block eines Punkts im Profil kennt dafür zusätzlich `address` (eigene Schreibadresse, `table` `holding` oder `coil`; fehlt sie, gilt die Leseadresse), `values`, `readback` (Punkt, der den geschriebenen Wert in derselben Größe liefert; er muss dieselbe Einheit haben, sonst `readback_unit_mismatch`), `persistent` und das Pflichtfeld `min_interval_seconds` (`write_interval_missing`). `persistent: true` kennzeichnet ein Register im EEPROM des Geräts und verlangt mindestens 300 s Abstand (`write_interval_too_short`). Weitere Prüffehler: `write_address_missing`, `write_not_representable`, `write_values_outside`. Für jeden erlaubten Zustand eines Umschalters verlangt das Vertragstest-Kit einen deutschen und englischen Text `value.<punkt>.<code>` (`write_state_text_missing`).

**Neu in 0.29.0: die Messgrößenklasse `power_factor`.** Der Leistungsfaktor hat eine eigene Klasse. Sie ist kein Zähler (nur das Wertverhalten `measurement`), nimmt keine Rolle und schränkt die Einheit nicht ein; üblich ist keine. Der Home-Assistant-Export gibt ihr die Geräteklasse `power_factor`.

**Neu in 0.28.0: die Einheiten `VA` und `var`.** Der Katalog kennt Scheinleistung (`VA`) und Blindleistung (`var`). Eine eigene Messgrößenklasse gibt es dafür nicht: eine Entität nimmt `measurement_class: other`. Die Klasse `power` bleibt der Wirkleistung (`W`, `kW`) vorbehalten, eine Rolle in der Energiebilanz gibt es für die neuen Einheiten nicht.

**Neu in 0.27.0: die Pause einer Variante.** Ein Gerät, das zwischen zwei Anfragen eine Pause braucht (der Growatt-Wechselrichter mindestens 850 ms), nennt sie im Profil: `setup: {min_pause_seconds: 0.85}` in der Variante (Zahl von 0 bis 60, `VariantSetup.min_pause_seconds`, sonst `None`). Sie ist **keine** Angabe der Ressource und steht deshalb nicht unter `setup.defaults`, das der Assistent in die Ressource übernimmt. Die Verbindung eines Eintrags nimmt sie als Vorgabe, wenn der Eintrag unter `connection` kein `min_pause_seconds` nennt (die Vorgabe dort ist seit 0.27.0 `None`: aus dem Profil, sonst 0); eine ausdrückliche Zahl im Eintrag, auch 0, gilt vor dem Profil. Der Test des Assistenten nimmt denselben Weg. Mit der Option `max_gap` der Variante (siehe die Beschreibung des Modbus-Lesers vor „Prüfsummen und Rahmung“) lassen sich die Punkte eines Geräts mit langer Pause in wenigen Anfragen lesen: ein großer Wert fasst Register mit Lücken zu einem Block zusammen, bis zu 125 Register je Anfrage.

**Neu in 0.26.0: die Anschlussart `tcp`.** Ein Gerät, das Modbus über das Netzwerk spricht, richtet der Assistent mit der Anschlussart `tcp` ein. Das Plugin nennt in `Attachment.tcp_modes` die Betriebsarten, die es versteht: `TcpMode(key, adapter, serial_bus, label_key, default_port=None)` mit dem Adapter der Ressource, der Angabe, ob es ein serieller Bus hinter einem Netzwerkadapter ist (RTU-Telegramme über die Verbindung, ein Auftrag zur Zeit), dem Übersetzungsschlüssel des Namens und dem üblichen Port. Beispiel Wechselrichter mit Dongle oder RS485-Adapter: `Attachment(kinds=("serial", "tcp"), adapter="modbus_rtu", tcp_modes=(TcpMode("modbus_tcp", "modbus_tcp", False, "mode.modbus_tcp", 502), TcpMode("rtu_over_tcp", "modbus_rtu", True, "mode.rtu_over_tcp", 502)))`. Bei `tcp` verlangt `check_setup` mindestens eine Betriebsart mit eindeutigem Schlüssel, einem Adapter (`modbus_rtu` nur mit `serial_bus=True`, sonst lehnt die Engine die Ressource ab) und einem Port von 1 bis 65535; Betriebsarten ohne `tcp` unter `kinds` sind ein Fehler. Mit mehr als einer Betriebsart fragt der Assistent danach. Der Schritt `address` gilt nun für `serial` und `tcp` (bei `tcp` ist es die Unit-ID, die Busabfrage des Assistenten entfällt). Der Assistent schickt `{kind: tcp, host, port, mode}` und legt die Ressource `{kind: tcp, adapter, host, port}` an, bei `serial_bus=True` mit `serial_bus: true`. Die getippte Adresse muss im Heimnetz liegen und darf nicht der eigene Port sein. Ein zweites Gerät hinter demselben Host und Port verwendet die vorhandene Ressource (`GET /api/v1/setup/resources` liefert dafür die TCP-Ressourcen mit `id`, `host`, `port`, `adapter` und `serial_bus`, ohne Zugangsdaten); arbeitet die vorhandene Ressource anders, meldet der Assistent einen Konflikt. Zwei Ressourcen auf demselben Endpunkt sind sonst `duplicate_endpoint`. Der Datenstrom über TCP (Zähler mit WLAN-Lesekopf) ist nicht Teil davon.

**Mehrere Geräte an einer HTTP-Adresse.** Ein Netzwerk-Plugin mit `Attachment.shared=True` (zum Beispiel mehrere Zähler eines Datenloggers) verwendet die HTTP-Ressource einer vorhandenen Adresse weiter: `GET /api/v1/setup/resources?kind=http` liefert `id`, `host`, `port`, `adapter` und `tls`, ohne Zugangsdaten (Zugangsdaten gelten vom ersten Gerät). Die Geräte unterscheiden sich durch `connection.address`, die das Profil als `setup.defaults.address` vorgibt; ohne eigene Adresse bleibt es bei `duplicate_address`. Plugins ohne `shared` legen wie bisher eine eigene Ressource an.

**Neu in 0.25.0: der Einrichtungsschritt `profile`.** Ein Plugin mit mehreren Profilen nennt `profile` unter den Schritten seiner `Setup`-Deklaration; der Assistent fragt dann, welche Geräteklasse (welches Profil) das Gerät hat, bevor er den Anschluss einrichtet. Der Schritt steht vor `connection`, höchstens einmal, und gehört nur zu einem Plugin mit mindestens zwei Profilen (der Vertragstest und die Plugin-Liste des Assistenten melden sonst `step 'profile' needs a plugin with at least two profiles`). Hat ein Plugin zur Laufzeit weniger als zwei Profile (etwa weil eine Profildatei ungültig ist), bietet der Assistent es nicht an, und die Plattform schreibt eine Warnung ins Log; ein Plugin mit genau einem Profil braucht den Schritt nicht. Die Liste zeigt je Profil einen Namen, einen Hinweis und eine Gruppe aus den Sprachdateien des Plugins: `profile.<profil>.name`, `profile.<profil>.hint` und `profile.<profil>.group` (`<profil>` ist der Dateiname ohne `.yaml`). Fehlt der Name, steht dort Hersteller und Modell, fehlen Hinweis oder Gruppe, bleiben sie leer. Die Gruppen erscheinen in der Reihenfolge, in der ihr erstes Profil im Plugin steht. Ungeprüfte Profile trägt die Liste mit der Marke „ungeprüft“. Die Variante des gewählten Profils heißt wie die Anschlussart (`serial`), sonst nimmt der Assistent die einzige oder die erste.

**Neu in 0.24.0: Ausgänge, Aufgaben, Knöpfe und Stopp.**

- **Ausgang.** Ein Ausgang ist das, was der Anwender als eine Sache bedient und als Ganzes freigibt. `WritePoint.output` (Text) nennt seinen Schlüssel: Punkte mit demselben `output` gehören zusammen. Leer heißt: Der Punkt ist unter seinem Punktnamen ein Ausgang. Auch ein Punkt ohne `output` gehört dazu, wenn andere seinen Punktnamen als `output` nennen.
- **Art** (`WritePoint.kind`, Typ `OutputKind`): `SWITCH`, `LIGHT`, `ROLLER`, `VALUE` (ein beschreibbarer Wert, der nichts davon ist). Ohne Angabe gilt die Art, die andere Punkte des Ausgangs nennen, sonst `SWITCH`, wenn der Ausgang einen Wert vom Typ `SWITCH` hat, sonst `VALUE`. Die Art bestimmt, was der Anwender als angeschlossen wählen kann (bei `VALUE` nur „Sonstiges“).
- **Aufgabe** (`WritePoint.action`, Typ `OutputAction`): `STATE`, `LEVEL`, `POSITION`, `UP`, `DOWN`, `STOP`, `PULSE`. Die Status-API gibt sie weiter. Eigene Wirkung in der Plattform hat nur `STOP`. Verwenden Sie für `kind` und `action` die Aufzählungen; ihre Typen werden nicht geprüft.
- **Wo die Angaben gelten.** Sie stehen nur auf der Schreibseite, nie in `EntityDescription`, und die Plattform liest sie aus dem **Profil**, nach dem das Gerät gelesen wird, beschränkt auf die Punkte in `Discovery.write_points`; was die Erkennung selbst über Ausgänge sagt, zählt nicht. Angeben lassen sie sich **nur in Profilen, die in Python gebaut werden. Eine Profildatei (YAML) kennt `output`, `kind` und `action` nicht** und wird mit ihnen abgelehnt (`unknown_key`); jeder ihrer Schreibpunkte ist ein eigener Ausgang.
- **Prüfung.** Fehlerhafte Angaben lehnen kein Plugin ab; die Plattform meldet jeden Code je Instanz einmal im Log (`outputs: <code>`): `button_limits` (ein Knopf, dessen Grenzen nicht 1 bis 1 sind; der Schreibpunkt entfällt), `output_kind_mixed` (die Punkte eines Ausgangs nennen verschiedene Arten; jeder wird ein eigener Ausgang; ein Punkt, dessen Name der Schlüssel eines anderen Ausgangs ist, entfällt als Schreibpunkt), `stop_not_button` (nur ein Knopf kann Stopp sein; die Aufgabe entfällt), `stop_twice` (je Ausgang gilt ein Stopp, der erste nach Punktname).
- **Stabile Schlüssel.** Die Freigabe des Anwenders hängt an Geräteschlüssel und Ausgangsschlüssel. Nach jeder erfolgreichen Erkennung und bei jedem `use_profile` vergleicht die Plattform: **Fehlt ein freigegebener Ausgang, wird die Freigabe dauerhaft zurückgenommen.** Benennen Sie Ausgänge nicht um, und melden Sie in `write_points` alle Punkte, die das Gerät hat (auch solche, die gerade keinen Wert liefern). Bekommt ein freigegebener Ausgang einen neuen Wert, ist dieser sofort bedienbar.
- **Knöpfe.** Ein Wert vom Typ `BUTTON` löst etwas aus. Sein Schreibpunkt hat `minimum` und `maximum` 1; geschrieben wird immer 1. Kehrt `write` ohne Fehler zurück, gilt der Befehl als `confirmed`; ein Rücklesen wird nicht ausgewertet (`WriteResult()` genügt). Das bedeutet nur, dass das Gerät den Befehl angenommen hat: Kehren Sie also erst zurück, wenn es das getan hat. `WriteRefused` und andere Fehler gelten wie bei jedem Schreiben.
- **Ein Knopf ist kein Messwert.** Er hat keinen Zustand: `publish()` liefert für ihn `False`, `discovery_from_profile` nimmt ihn in keine Lesegruppe (nehmen Sie ihn auch in eine selbst gebaute nicht auf), er bekommt keine Rolle (`role_rejected`, `not_a_value`), ist in der Anzeige weder wählbar noch voreingestellt, ist keine Quelle berechneter Werte (`source_missing`), wird nicht aufgezeichnet oder exportiert, und Exportplugins sehen ihn nicht (`is_exported` ist `False`). Registriert ist er wie jede Entität.
- **Stopp.** Ein Knopf mit `action=OutputAction.STOP` ist der Stopp seines Ausgangs. Die Plattform zieht ihn vor: ohne Mindestabstand (`min_interval_seconds` des Stopps verlangt nichts, und er setzt keinen), trotz voller Warteschlange, an den Anfang der Warteschlange seines Geräts. Ein laufendes `write` bricht sie dafür nicht ab; `write` wird je Gerät weiterhin nie gleichzeitig aufgerufen. Führen Sie Schreibvorgänge mit `Priority.CONTROL` aus, damit sie wartenden Abfragen vorgehen. Der Stopp ist kein Not-Halt.
- **Mindestabstände** gelten jetzt je Ausgang: Verlangt wird `min_interval_seconds` des neuen Befehls seit dem letzten gesendeten Befehl an irgendeinen Wert des Ausgangs außer dem Stopp. Ebenso beendet ein neuer Befehl die auf Bestätigung wartenden Befehle desselben Ausgangs (`superseded`).
- **Freigabe.** Statt der Geräteliste `control.devices` gibt der Anwender jeden Ausgang einzeln frei. Eine Freigabe in einer Konfigurationsversion trägt `layout: 2` (die API setzt es); ohne die Kennung gibt sie nichts frei. Die Kennung gilt für die ganze Plattform und stammt nicht vom Plugin; sie hält fest, dass Freigaben je Ausgang und nicht je einzelnem Wert gelten (`OUTPUT_LAYOUT` in `core/outputs.py`). Ändern Sie die Schlüssel eines Ausgangs nicht nachträglich: Die Freigabe hängt an ihnen.
- **Schreibanfragen ohne Wiederholung (`once`).** `HttpClient.get(..., once=True)` und `request(..., once=True)` senden nach `connection_closed` nie erneut, welche Methode es auch ist; die Antwort auf eine 401-Aufforderung bleibt erlaubt. Ein Plugin, dessen Anfrage etwas am Gerät auslöst (auch ein `GET`), setzt `once=True` bei **jeder** Schreibanfrage: Das Gerät kann sie schon ausgeführt haben, und eine zweite Ausführung wäre ein zweiter Impuls. Bricht die Verbindung ab, wirft der Client `CommunicationError`; geben Sie dann keine Bestätigung zurück (der Befehl bleibt `unconfirmed`).
- **Knöpfe ohne Adresse.** Der Knopf braucht in der Variante des Profils keine Adresse und gehört in keine Lesegruppe; sein Schreibpunkt nennt `minimum` und `maximum` 1. Das Plugin baut sein Ziel allein aus Punktname und Aufgabe (`action`).
- **Frist im Plugin.** Das Plugin sieht `execute_timeout_seconds` des Kerns nicht, doch der Kern bricht `write` zu dieser Zeit ab: Der Befehl endet dann `unconfirmed` mit `timeout`, auch wenn noch nichts gesendet war. Wer seinen Schreibvorgang begrenzen will, legt die Frist selbst um den ganzen Aufruf von `write` (auch um das Warten auf die Verbindung) und unterscheidet zwei Enden: Ist nichts gesendet, `WriteRefused("<code>")`; ist die Anfrage schon gesendet, `TimeoutError`, damit der Befehl `unconfirmed` bleibt. Integrationen importieren nur `plugin_api`, also nimmt das Plugin `context.sleep` und nicht den Kern.
- **Beispiel: das Shelly-Plugin.** Es beschreibt je Kanal einen Ausgang (`relay_N`/`switch_N` mit Zustand und Impulsknopf `…_pulse`, `light_N` mit Helligkeit, `roller_N`/`cover_N` mit Position und den Knöpfen `…_open`, `…_close`, `…_stop`) und baut das Profil im Code (`catalog.py`, nicht in YAML). Der Impuls liest vor dem Schreiben den Relaiszustand in derselben Transaktion und verweigert mit `WriteRefused("relay_on")` bzw. `WriteRefused("state_unknown")`; jede Schreibanfrage geht mit `once=True`; die Frist von 10 s ist `WRITE_DEADLINE_SECONDS` in `plugin.py` (`write_deadline`). Der Fingerabdruck der Erkennung enthält die Namen der Schreibpunkte, damit eine geänderte Kalibrierung das Profil neu übergibt, ohne eine Freigabe zu entziehen.

**Neu in 0.13.0: Verifikationsstufe `device_reported`.** Ein im Code gebautes Profil, dessen Punkte nur vom Gerät selbst gemeldet sind (das Shelly), trägt `Verification.DEVICE_REPORTED`; `write_points()` liefert dann seine Schreibpunkte. Eine Profildatei (YAML) darf die Stufe nicht angeben, sie wird abgelehnt. Der Schreibschutz gilt auch für sie (seit 0.24.0: `control.active` und die Freigabe je Ausgang statt `control.devices`).

**Neu in 0.12.0: Schreiben für Geräteintegrationen.**
- `DeviceIntegration.write(point, value)` ist eine **optionale** `async`-Methode. Sie schreibt `value` (ein `Decimal`, von der Plattform schon gegen Grenzen, Schrittweite und Schalterwerte 0/1 des Schreibpunkts geprüft; nie runden), liest zurück und liefert `WriteResult(readback)`; `readback` ist der gelesene Wert oder `None`, wenn das Gerät nicht rücklesbar ist (nur endliche `Decimal`). Ohne Überschreiben lehnt die Plattform jeden Befehl an das Gerät ab (`point_not_writable`).
- Schreiben und Rücklesen geschehen in **einer** Transaktion der Verbindung mit `Priority.CONTROL`. Die Methode kann an jedem `await` abgebrochen werden (Zeitgrenze `control.execute_timeout_seconds`, Beenden): Dann gilt der Ausgang als unbekannt (`unconfirmed`, `timeout`). Die Plattform ruft `write` für dasselbe Gerät nie gleichzeitig zweimal auf.
- Ein Plugin sieht nie, wer einen Befehl abgesetzt hat. Die Plattform prüft die Rolle des Aufrufers als vierte Schutzebene vor dem Plugin: `CommandManager.submit(..., caller=Caller(token_id, role))` lehnt jeden Aufrufer außer `operator` mit `role_forbidden` ab, nachdem die Ebenen 1 bis 3 geöffnet sind und bevor der Sollwert geprüft wird; interne Aufrufer übergeben keinen `caller`. Die Token-Kennung steht als `actor` im Befehlsprotokoll.
- `WriteRefused(code)` (Unterklasse von `PluginError`) nur auslösen, wenn das Gerät den Wert **sicher nicht** übernommen hat; das ergibt `failed`. Jede andere Ausnahme und jede Zeitüberschreitung ergibt `unconfirmed`. Der `code` landet im Befehlsprotokoll und muss ein fester Bezeichner sein (`[a-z][a-z0-9_]{0,39}`); jeder andere Text wird zu `write_refused`. Keine Adressen, Namen oder Antworttexte in Codes und Ausnahmen.
- Ein Gerät wird nur beschrieben, wenn sein **verwendetes Profil** verifiziert ist (`verified_document` oder `field_tested`); `Discovery.write_points` allein genügt nie. `WritePoint.min_interval_seconds` ist auf 86 400 begrenzt.
- `writes(plugin)` in `confluxius.plugin_api` sagt, ob ein Plugin `write` überschreibt. Die mitgelieferten Integrationen für Wechselrichter und Zähler überschreiben es nicht und werden nie beschrieben.
- Migration von 0.11: nur die Version im Manifest ändert sich (`api: ">=0.12,<0.13"`); alles andere kam nur hinzu.

**Neu in 0.11.0: Beschreibungen für Exportplugins.**
- `describe_entities()` liefert je aktiver Entität ein `EntityInfo`: `entity_uid`, `entity_id`, `name` (der Name des Anwenders, sonst der Name der Beschreibung in der Plattformsprache), `entity_type`, `measurement_class`, `unit`, `value_behavior`, `integration` und `device_key` (wie bei `StateView`) und `device` als `DeviceInfo` mit `uid`, `name`, `manufacturer`, `model`, `firmware`. Die Werte selbst kommen weiter als `StateView`; Beschreibungen fragt ein Plugin nur bei Bedarf ab.
- `await wait_registry_change(after=0)` kehrt zurück, sobald sich die Registry geändert hat (neue, geänderte, umbenannte, verwaiste, wiederhergestellte Entitäten, geänderte Überschreibungen, geänderte Geräte), und liefert die neue Revision. Wer sie sich merkt und beim nächsten Aufruf übergibt, verpasst keine Änderung; mehrere Änderungen kurz hintereinander können zu einer zusammenfallen. Wertmeldungen ändern die Revision nicht.
- `connection.status_online` und `connection.status_offline` nennen die Nutzlasten des Status-Themas der Broker-Ressource (leer ohne Status-Thema).
- `ExportRunner(context, connection, selection, encode, *, sendable=..., on_connected=..., feed_size=1000)` in `confluxius.plugin_api.export` ist die Sendeschleife, auf der `mqtt_export` und `homeassistant_mqtt` laufen: `await runner.run()` sendet je Verbindung zuerst die Nachrichten aus `on_connected()` (einzeln gezogen, also aus dem aktuellen Wissen gebaut), dann die mit `push(messages)` eingereihten (je Thema die neueste), dann die Werte (`encode(view)` liefert eine `Message` oder `None`; nach jeder Verbindung der Stand aus `snapshot_states()`, danach jeder neue Wert, höchstens einer je Entität wartend). `refresh()` wirkt wie eine neue Verbindung. Fehler beim Senden behandelt der Runner selbst (auf die nächste Verbindung warten, sonst `Backoff`); `counters()` liefert `sent`, `coalesced`, `dropped`, `send_errors`, `pending`, `messages_sent` zählt die gesendeten Nachrichten. `json_value(value)` gibt einen Wert JSON-fähig zurück.

**Auswahl je Ziel (neu in 0.19.0).** Trägt der Eintrag eines Exportziels `export_selection`, filtert die Plattform: `subscribe_states()`, `snapshot_states()` und `describe_entities()` zeigen dem Plugin nur, was ausgewählt ist. Ein Plugin muss dafür nichts tun. Ändert sich die Auswahl im Betrieb, läuft die Instanz weiter: Neu Ausgewähltes erscheint mit seinem aktuellen Zustand in jedem offenen Abonnement, und `wait_registry_change` kehrt zurück. Was ein Plugin schon in Händen hält, kann die Plattform nicht zurückholen. Wer Werte selbst warten lässt (eigene Warteschlange, Puffer), fragt unmittelbar vor dem Senden `is_exported(entity_uid)` und verwirft sonst den Wert; der `ExportRunner` tut das für jeden `StateView`, nicht für selbst gebaute `Message`-Objekte aus `push` oder `on_connected`. Wer beim Empfänger aufräumen will, führt Buch über das, was er senden darf (aus `describe_entities()`), und fragt nach jeder Rückkehr von `wait_registry_change`, was davon `is_exported` nicht mehr zulässt; so macht es `mqtt_export`. Eine bloß entfernte Entität gilt nicht als abgewählt.

**Was das Gerät über sich verrät (`describe`).** Eine Plugin-Klasse kann `describe(self) -> Mapping[str, Any]` überschreiben und darin, was sie über das Gerät erfahren hat, als JSON-fähige Daten zurückgeben (neu in 0.7.0). Die Vorgabe liefert `{}`.

Ein ungültiges Erkennungsergebnis, etwa ein Entitätsname, der nicht zum Katalog der Plattform passt, löst `PluginError("discovery_invalid", reason=...)` aus. Ein `PluginError` hat einen stabilen `code` und `params`.

## Lebenszyklus

Eine Instanz entsteht aus einem Eintrag unter `integrations` in `confluxius.yaml` und läuft in einer eigenen überwachten Gruppe `plugin:<instance_id>`. Ein Fehler bleibt in seiner Gruppe; die Plattform und andere Instanzen laufen weiter.

Ablauf: Manifest prüfen, Einstellungen gegen `settings_schema` prüfen, **einrichten** (`setup()`, bei Geräteintegrationen danach `discover()` und Anmelden des Geräts), **laufen** (`run()`), **stoppen** (`stop()`).

Fristen und Wiederholung (Vorgaben, einstellbar unter `plugins`):

| Schritt | Regel |
| --- | --- |
| Einrichten | Frist 30 s für `setup()` und bei Geräten zusätzlich `discover()` zusammen |
| Wiederholung | nach einem gescheiterten Versuch Pause von 5 s, die sich bei jedem weiteren verdoppelt (5, 10, 20, 40 s), höchstens 300 s |
| Aufgeben | nach 5 gescheiterten Versuchen bleibt die Instanz im Zustand `failed`, bis die Plattform neu gestartet wird |
| Stabil | läuft eine Instanz 600 s ohne Fehler, beginnt die Zählung der Versuche neu |
| Stoppen | Frist 10 s für `stop()`, begrenzt durch die gemeinsame Stoppfrist der Plattform |

Als **gescheiterter Versuch** zählen: Zeitüberschreitung beim Einrichten, eine Ausnahme in `setup()`, in `discover()` oder im Konstruktor der Klasse, ein Absturz von `run()` und ein vorzeitiges Ende von `run()`.

Fristen werden auf der Uhr der Plattform gemessen. Läuft eine Frist ab, wird die Coroutine des Plugins abgebrochen und bekommt noch **1 Sekunde**, um zu enden. Danach wird sie aufgegeben und im Log vermerkt; die Plattform wartet nicht weiter, auch wenn der Plugin-Code den Abbruch ignoriert. Das gilt ebenso beim Stoppen der Plattform: `stop()` jedes Plugins bleibt innerhalb der gemeinsamen Stoppfrist (`lifecycle.stop_timeout_seconds`).

Konsequenzen für den Plugin-Code:

- Jede Wartezeit gehört in `await` auf Operationen, die sich abbrechen lassen. Blockierende Aufrufe (`time.sleep`, synchrones Lesen eines Netzwerks) halten die Ereignisschleife an; der Wächter der Plattform beendet den Prozess, wenn die Schleife länger als `watchdog.stall_seconds` blockiert ist.
- `CancelledError` nicht verschlucken.
- `stop()` muss auch aufrufbar sein, wenn `setup()` nur zum Teil gelaufen ist: Es wird aufgerufen, sobald die Klasse konstruiert wurde.
- Die Ausnahme eines Plugins erscheint nur mit ihrem Typ in Log, Ereignissen und Status, nie mit ihrem Text, denn der Text kann Einstellungen oder Geheimnisse enthalten. Wer eine Fehlerursache melden will, wählt dafür einen eigenen Ausnahmetyp. Das gilt auch für Ausnahmen in Aufgaben, die das Plugin selbst mit `asyncio.create_task` startet und nicht abwartet. Ein `sys.exit()` in `setup()`, `discover()`, `run()` oder `stop()` beendet nur die Instanz (Zustand `setup_failed` oder `crashed`), nicht die Plattform. Nach dem Stoppen einer Instanz melden `publish()` nichts mehr (Rückgabe `False`) und `register_device()` löst `PluginError("closed")` aus; Aufgaben, die ein Plugin nicht beendet, können also nichts mehr schreiben.

Kein `sys.exit()`, `os._exit()`, `exit()`, `quit()` und kein `raise SystemExit`: Das beendet die ganze Plattform, denn in einer Aufgabe, die das Plugin selbst startet, lässt es sich nicht eingrenzen. Das Vertragstest-Kit meldet es als `forbidden_exit`. Es findet nur direkte Aufrufe (`sys.exit`, `os._exit`, `exit`, `quit`, `raise SystemExit`); Aliase findet es nicht, und eine eigene Funktion namens `exit` oder `quit` meldet es ebenfalls.

Die Zustände einer Instanz (`rejected`, `config_invalid`, `starting`, `running`, `retrying`, `failed`, `stopped`) und die Codes der Probleme stehen im Administratorhandbuch.

## Verbindungen und Transaktionen

Seit API 0.3.0 hat die Plattform Kommunikationsressourcen (serielle Schnittstellen, TCP, seit 0.4.0 auch HTTP, seit 0.5.0 auch MQTT-Broker; siehe Administratorhandbuch, „Ressourcen und Verbindungen“). Ein Plugin öffnet nie selbst eine Schnittstelle und startet keine eigenen Timer für den Bus: Es bekommt eine **Verbindung** zu der Ressource und der Adresse, die der Administrator unter `connection` eingetragen hat.

```python
connection = context.connection()
```

`context.connection()` liefert ein `Connection`. Hat die Instanz keine `connection.resource`, löst der Aufruf `PluginError("no_connection")` aus; nach dem Stoppen der Instanz `PluginError("closed")`. Das Manifest nennt unter `adapters` die Protokolladapter, die das Plugin braucht (etwa `adapters: [modbus_rtu, modbus_tcp]`); passt der Adapter der Ressource nicht dazu, hat die Instanz keine Verbindung.

Die Basisklasse einer Geräteintegration darf `run()` nicht überschreiben; wann ein Gerät gelesen wird, entscheidet der Scheduler. Transaktionen ruft sonst nur ein Plugin auf, das `run()` überschreiben darf (Art `service`). Das Beispielplugin `examples/plugins/bus_load` zeigt genau das und ist kein Vorbild für echte Plugins.

### Transaktionen

Eine Transaktion ist ein oder mehrere Telegramme, die ein Gerät unterbrechungsfrei beantwortet. Sie läuft in einem asynchronen Kontextmanager:

```python
from decimal import Decimal

from confluxius.plugin_api import CommunicationError, Priority


async def read_block(self):
    try:
        async with self.context.connection().transaction(Priority.SCHEDULED) as modbus:
            values = await modbus.read_holding_registers(0, 10)
    except CommunicationError as error:
        self.context.log.debug(error.code)
        return
    self.context.publish("meter", "voltage", Decimal(values[0]) / 10)
```

`transaction(priority=Priority.SCHEDULED, *, contiguous=False)` wartet, bis die Ressource frei ist, und liefert den Client des Protokolladapters, hier den `modbus_rtu`- oder `modbus_tcp`-Client. Beim Verlassen des Blocks gibt die Plattform die Ressource in jedem Fall frei, auch bei einer Ausnahme oder beim Abbruch.

| Priorität | Wert | Gedacht für |
| --- | --- | --- |
| `Priority.CONTROL` | 0 | Befehle der Regelung |
| `Priority.MANUAL` | 1 | Eingriffe eines Bedieners |
| `Priority.SCHEDULED` | 2 | regelmäßiges Lesen (Vorgabe) |
| `Priority.MAINTENANCE` | 3 | Erkennung, Diagnose, seltene Abfragen |

Ein kleinerer Wert kommt zuerst dran; innerhalb einer Stufe wird reihum über die Geräte bedient, je Gerät in der Reihenfolge des Eingangs. Die Wartezeit ist begrenzt (`queue_timeout_seconds` der Ressource): `SCHEDULED` und `MAINTENANCE` scheitern dann mit `overdue`, `CONTROL` und `MANUAL` mit `queue_timeout`. Nur die beiden niedrigen Stufen werden außerdem durch die Sperre je Gerät abgewiesen (`device_blocked`).

**Teiltransaktionen statt langer Vorgänge.** Eine Transaktion hält die Ressource, solange sie läuft; alle anderen Geräte am Bus warten. Lesen Sie darum viele Blöcke in mehreren kurzen Transaktionen statt in einer langen, damit dazwischen andere Geräte oder ein Befehl mit höherer Priorität drankommen. Die Plattform begrenzt eine Transaktion auf `max_requests` Telegramme (Vorgabe 8) und auf eine Höchstdauer, die sich aus Antwortfrist, Pausen und Übertragungszeit ergibt; darüber löst der nächste `send` `transaction_limit` aus. Die Plattform erzwingt die Höchstdauer mit einem Zeitgeber: Nach Ablauf lösen alle weiteren Aufrufe `transaction_limit` aus und die Ressource wird für andere frei, auch wenn Ihr Code noch im Block hängt. `contiguous=True` hebt die Grenze auf `contiguous_max_requests` (Vorgabe 64) und gehört nur dorthin, wo das Geräteprofil einen unterbrechungsfreien Lesevorgang verlangt (`ReadGroup.contiguous`); setzen Sie es nicht aus Bequemlichkeit.

### Fehler: `CommunicationError`

Jeder Fehlschlag des Austauschs ist ein `CommunicationError` mit stabilem `code` und `params`. Er enthält nie empfangene oder gesendete Bytes und nie den Text einer Betriebssystem-Ausnahme. Loggen dürfen Sie den Code.

| Code | Bedeutung |
| --- | --- |
| `response_timeout` | Das Gerät hat nicht rechtzeitig geantwortet (zählt für die Sperre des Geräts) |
| `frame_error` | Eine Antwort war unbrauchbar: falsche Prüfsumme, falsche Länge, falsche Einheit oder Funktion; `params["reason"]` nennt den Grund (zählt für die Sperre) |
| `device_exception` | Das Gerät hat mit einem Ausnahmecode geantwortet; `params` enthält `function` und `exception`. Das Gerät lebt, die Anfrage war nicht erfüllbar; kein Fehler der Verbindung |
| `invalid_address` | Die Adresse der Verbindung passt nicht zum Protokoll (beim Modbus-Adapter keine Zahl von 1 bis 247) |
| `device_blocked` | Das Gerät ist nach wiederholten Fehlern gesperrt; `params["retry_in"]` nennt die Restzeit in Sekunden. Nur für `SCHEDULED` und `MAINTENANCE` |
| `overdue` | Die Anfrage hat zu lange gewartet und wurde verworfen (`SCHEDULED`, `MAINTENANCE`) |
| `queue_timeout` | Wie `overdue`, für `CONTROL` und `MANUAL` |
| `transaction_limit` | Die Transaktion hat die Zahl der Telegramme oder ihre Höchstdauer überschritten |
| `resource_unavailable` | Die Ressource ist ausgefallen (Schnittstelle weg, Verbindung getrennt) oder unbekannt; die Plattform öffnet sie selbst neu |
| `closed` | Die Ressource oder die Plattform wird beendet |
| `not_transactional` | Die Ressource ist ein Datenstrom oder die Verbindung hat keinen Adapter |
| `not_a_stream` | `stream()` auf einer Ressource, die kein Datenstrom ist |
| `stream_busy` | Der Datenstrom hat schon einen Empfänger |
| `connection_closed` | Das Gerät hat die Verbindung geschlossen (neu in 0.4.0). Kein Ausfall der Ressource und kein Fehler des Geräts: Die Plattform baut die Verbindung bei der nächsten Anfrage neu auf, das Gerät wird nicht gesperrt |
| `response_too_large` | Eine Antwort war zu groß: Körper über 1 048 576 Bytes, Kopf über 16 384 Bytes oder mehr als 100 Kopfzeilen (neu in 0.4.0) |
| `not_a_broker` | `subscribe()` oder `publish()` auf einer Ressource, die kein MQTT-Broker ist (neu in 0.5.0) |
| `not_multicast` | `datagrams()` auf einer Ressource, die keine Multicast-Gruppe ist (neu in 0.33.0) |
| `device_not_found` | Ein Bluetooth-Gerät ist nicht zu finden: außer Reichweite, aus oder mit einem anderen Programm verbunden (neu in 0.33.3). Zählt als Fehlversuch dieses Geräts |
| `connect_failed` | Ein Bluetooth-Gerät hat die Verbindung abgelehnt oder abgebrochen (neu in 0.33.3). Zählt als Fehlversuch dieses Geräts |
| `subscription_refused` | Der Broker hat das Abonnement abgelehnt; beim nächsten Wiederverbinden versucht die Plattform es erneut (neu in 0.5.0) |

Prüfen Sie die eigenen Argumente selbst: Ein Aufruf des Modbus-Clients, der außerhalb der Protokollgrenzen liegt (Adresse oder Anzahl außerhalb des erlaubten Bereichs, ein Wert außerhalb von 0 bis 65535), löst **`ValueError`** aus, nicht `CommunicationError`. Das ist ein Fehler im Plugin und kein Ausfall des Geräts; er zählt auch nicht für die Sperre. Fange `ValueError` deshalb nicht pauschal ab.

Eine Zeitüberschreitung ist kein Grund, sofort zu wiederholen: Die Plattform sperrt ein Gerät nach drei Fehlern in Folge, und der nächste Takt versucht es ohnehin. Im Plugin gibt es darum keine eigene Wiederholschleife und keine eigenen Timer; Wartezeiten laufen über `context.sleep()`.

### Datenströme

Ein Gerät, das ohne Anfrage sendet, hängt an einer Ressource der Art `serial_stream`. Dort gibt es keine Transaktion; das Plugin liest die ankommenden Blöcke:

```python
async with self.context.connection().stream() as chunks:
    async for chunk in chunks:
        self.handle(chunk)
```

`stream()` liefert ein `Stream`, das ein asynchroner Kontextmanager und ein asynchroner Iterator ist. Benutzen Sie es immer mit `async with`: Das Verlassen des Blocks gibt den Datenstrom frei, damit ein neuer Empfänger ihn bekommt. Es gibt genau einen Empfänger; ein zweiter erhält beim Lesen `stream_busy`. Ein langsamer Empfänger verliert die ältesten Blöcke (die Plattform hält 64 vor), und `CommunicationError("closed")` beendet das Lesen beim Stoppen. Ein Block ist ein beliebiges Stück der Bytefolge, nicht ein Telegramm: Das Plugin setzt Telegramme selbst zusammen und prüft sie. Ob ein Gerät noch sendet, überwacht die Plattform (`absence_seconds`).

### Nachrichten über einen Broker

An einer Ressource der Art `mqtt` gibt es weder Transaktionen noch einen Datenstrom, sondern Abonnements und Veröffentlichungen über die eine gemeinsame Verbindung zum Broker (neu in 0.5.0). Das Manifest nennt dafür `adapters: [mqtt]`:

```python
connection = self.context.connection()
async with connection.subscribe("haus/zaehler/+/leistung") as messages:
    async for message in messages:
        self.handle(message.topic, message.payload)
```

`subscribe(filter)` prüft den Themenfilter sofort (ein ungültiger Filter wie `a/#/b` ist `ValueError`) und liefert ein `Subscription`, einen asynchronen Iterator über `Message(topic, payload, qos, retain)`, der zugleich asynchroner Kontextmanager ist. Benutzen Sie es mit `async with` oder rufen Sie `aclose()` auf, sonst bleibt das Abonnement bis zur Speicherbereinigung bestehen; nach `aclose()` noch gepufferte Nachrichten verfallen. Mehrere Integrationen dürfen denselben Filter abonnieren, jede bekommt jede passende Nachricht. Kommt ein Abonnent zu einem Filter hinzu, fragt die Plattform den Broker noch einmal, damit auch er die gehaltenen Nachrichten erhält; die anderen bekommen sie dabei nicht erneut. Die Plattform puffert je Abonnement höchstens 256 Nachrichten und verwirft bei einem langsamen Leser die ältesten. Nach einem Verbindungsabbruch abonniert die Plattform selbst neu, die Iteration läuft einfach weiter; gehaltene Nachrichten (`retain`) kommen dabei erneut. Beim Stoppen beendet `CommunicationError("closed")` die Iteration, ein abgelehnter Filter `subscription_refused`.

```python
await connection.publish("haus/confluxius/status", b"online", qos=1, retain=True)
```

`publish(topic, payload, *, qos=0, retain=False)` sendet eine Nachricht. Mit `qos=1` kehrt der Aufruf erst nach der Quittung des Brokers zurück; bleibt sie aus, kommt `response_timeout`, bricht die Verbindung vorher ab, `connection_closed`. Ist der Broker gerade nicht verbunden (etwa während des Wiederverbindens), kommt sofort `resource_unavailable`; `subscribe` ist davon nicht betroffen, ein Abonnement wird nach dem Wiederverbinden von der Plattform selbst erneuert. Die Plattform sendet nicht von sich aus nach. QoS 2 und ein Thema mit `+`, `#` oder ohne Inhalt sind `ValueError`. Themen und Nutzdaten gehören nie ins Log.

**Neu in 0.10.0: Status und Verbindungsereignis.** `connection.status_topic` nennt das Status-Thema der Broker-Ressource (leer ohne eines und bei anderen Ressourcen). Mit Status-Thema sendet die Ressource selbst `online` nach jedem Verbinden, `offline` beim Beenden und als Last Will; ein Plugin sendet darauf nichts. `await connection.wait_connected(after=0)` wartet, bis die Verbindung steht und mehr als `after` Verbindungen zustande kamen, und liefert ihre Zahl; `online` ist dann schon gesendet. Wer sich die Zahl merkt und sie beim nächsten Aufruf übergibt, erfährt so von jedem Wiederverbinden. Nach dem Beenden der Ressource kommt `CommunicationError("closed")`, an anderen Ressourcen `not_a_broker`.

**Neu in 0.30.0: der Verbindungsverlust.** `connection.connected` sagt, ob die Verbindung gerade steht, `connection.connections` ist die Zahl der zustande gekommenen Verbindungen und damit die Nummer der laufenden (an anderen Ressourcen `False` und `0`). `await connection.wait_disconnected(nummer)` wartet, bis die Verbindung mit dieser Nummer weg ist, und kehrt für eine ältere sofort zurück; nach dem Beenden kommt `CommunicationError("closed")`, an anderen Ressourcen `not_a_broker`. Weil das Abonnement über das Wiederverbinden hinweg weiterläuft, prüft ein Plugin, das Werte beim Ausfall ungültig macht, beide Eigenschaften auch bei jeder Nachricht.

### Empfang im Heimnetz (Multicast)

Manche Geräte senden ihre Messwerte ungefragt an eine Multicast-Gruppe im Heimnetz, zum Beispiel der SMA Energy Meter. Seit 0.33.0 empfängt ein Plugin solche Pakete mit `connection.datagrams()`. Das gilt nur für eine Ressource der Art `multicast`; auf jeder anderen Ressource löst der Aufruf `not_multicast` aus (`resource_unavailable`, wenn es die Ressource nicht gibt).

```python
async with self.connection.datagrams() as datagrams:
    async for datagram in datagrams:   # ein Datagramm je Durchlauf, als `bytes`
        ...
```

Jedes Datagramm kommt bei jedem Empfänger an, auch wenn mehrere Plugins oder Geräte dieselbe Gruppe abhören; die Plattform verteilt es. Verlassen Sie die Schleife oder den `async with`-Block, wird der Empfänger freigegeben (`aclose()` ist idempotent). Das Plugin sendet nie: Es gibt keine Methode zum Senden, und die Plattform tritt der Gruppe nur lesend bei. Bleibt das Netz länger still, meldet die Plattform die Ressource als nicht verfügbar, und der Ausfallhinweis greift wie bei jeder anderen Ressource. Unicast wird nicht unterstützt: Das Gerät muss Multicast senden. Mehrere Geräte teilen sich eine solche Ressource; jedes erfährt seine Adresse (bei SMA die Seriennummer) aus `connection.address` (neu in 0.33.0, als Text, leer ohne Adresse) und behält nur die Pakete, die zu ihr gehören. Schweigt das Gerät, während andere weiter senden, merkt das nur das Plugin: Es veröffentlicht dann alle seine Punkte mit `Quality.UNAVAILABLE`, und daran erkennt die Plattform den Ausfall dieses einen Geräts.

Sendet ein Gerät öfter, als Werte gebraucht werden, hilft `Throttle` (neu in 0.33.0): `Throttle(10.0, {"frequency": 60.0})` nimmt den Abstand in Sekunden für alle Punkte und abweichende Abstände je Punkt. `throttle.offer(punkt, wert, context.monotonic(), counter=False)` liefert den Wert, der jetzt zu veröffentlichen ist, oder `None`. Der erste Wert eines Punkts geht sofort durch, danach kommt einer je Abstand: bei Momentanwerten der Mittelwert, mit `counter=True` (Zählerstände) der letzte. Der Abstand 0 schaltet die Drosselung aus.

Im Einrichtungsassistenten deklarieren Sie die Gruppe mit der Anschlussart `multicast`: `Attachment(kinds=("multicast",), multicast=Multicast("239.12.255.254", 9522))`. Die Anschlussart steht allein; die Gruppe muss eine IPv4-Adresse aus 224.0.0.0/4 sein, der Port liegt zwischen 1 und 65535, und `multicast` ohne die Anschlussart ist ein Fehler von `check_setup`. Der Schritt `detect` gilt für `serial_stream` und für `multicast`; bei `multicast` braucht `Setup` zusätzlich `identify`, eine Funktion `Callable[[bytes], Heard | None]`. Der Assistent hört auf der Gruppe zu und ruft `identify` für jedes Datagramm auf; sie liefert `Heard(address, label, summary)` für einen erkannten Absender (`address` ist die Adresse, mit der das Gerät eingerichtet wird, etwa eine Seriennummer) oder `None` für fremde Pakete. `identify` darf bei fremden oder fehlerhaften Daten nicht werfen und nichts loggen.

### Geräte über Bluetooth (neu in 0.33.3)

Eine Ressource der Art `bluetooth` ist ein Funkmodul. Ihr Adapter bekommt in `client(adapter, link)` einen `BluetoothLink` statt des `Link` mit Bytes:

- `await link.subscribe(*merkmale, settle=0.0)` verbindet beim ersten Aufruf und abonniert die Benachrichtigungen; `settle` ist eine Wartezeit danach.
- `await link.write(merkmal, daten, response=...)` sendet, mit oder ohne Bestätigung durch das Gerät.
- `await link.receive_some()` liefert das nächste Stück der Antwort.

Merkmale nennt man mit ihrer UUID, auch in der Kurzform (`"ffe1"`). **Die Plattform trennt am Ende jeder Transaktion**, auch nach einem Fehler oder Abbruch; ein Adapter kann es weder vergessen noch selbst tun. Verbinden und Antwort dauern zusammen höchstens 30 Sekunden, die Antwort nach `write` höchstens 6. `send` und `receive` lösen hier `not_transactional` aus.

**Ein zweiter Versuch.** Funkverbindungen scheitern gelegentlich ohne erkennbaren Grund. Nach `connect_failed` darf der Adapter in derselben Transaktion noch einmal bei `subscribe` anfangen: Die Plattform trennt, wartet eine Sekunde und verbindet neu, höchstens einmal und nur, wenn von den 30 Sekunden noch genug übrig ist (sonst kommt gleich wieder `connect_failed`). Wiederholen Sie immer die ganze Anfrage, und nur eine, die am Gerät nichts ändert. Bei `device_not_found` lohnt es nicht, die Suche hat ihre Zeit schon gehabt. Den Grund jedes Fehlversuchs schreibt die Plattform ins Log.

Ein Adapter bietet keine freien Schreibbefehle an, sondern nur benannte Abfragen, wie `ble_bms` (`src/confluxius/integrations/ble_bms/`) mit genau zwei festen Anfragen.

Im Einrichtungsassistenten sucht der Schritt `detect` nach Geräten in Reichweite. Das Plugin erkennt sie an ihrem Bluetooth-Namen mit `Setup.recognize`: Die Funktion bekommt den Namen und gibt `Recognized(label, profile)` zurück oder `None`. Die Bluetooth-Adresse gehört nie in eine Entität, ein Log oder eine Ausnahme.

### Protokolladapter

Ein Protokoll-Plugin (Art `protocol`) übersetzt zwischen dem Gerätewissen eines Plugins und den Bytes auf dem Bus, ohne selbst Bytes zu übertragen. Die Plattform erzeugt je angenommenem Protokoll-Plugin genau ein Objekt der Klasse (ohne Einstellungen, ohne `run()`), und dieses Objekt bedient alle Ressourcen, deren `adapter` es anbietet. Das Manifest nennt sie unter `provides_adapters`:

```yaml
id: modbus
kind: protocol
entry: plugin:ModbusAdapter
api: ">=0.33,<0.34"
provides_adapters: [modbus_rtu, modbus_tcp]
```

Die Klasse hat die abstrakte Methode `client(adapter, link)`. `setup()` ist vorgegeben und tut nichts. Bei jeder Transaktion ruft die Plattform `client` mit dem Namen des Adapters und einem `Link` auf, und der Rückgabewert ist das, was `transaction()` dem Plugin liefert:

```python
from confluxius.plugin_api import Link, ProtocolAdapter


class ExampleAdapter(ProtocolAdapter):
    def client(self, adapter: str, link: Link) -> "ExampleClient":
        if adapter == "example_serial":
            return ExampleClient(link)
        raise ValueError(f"unknown adapter: {adapter}")
```

Der `Link` gehört genau zu dieser Transaktion und kennt nur:

| Mitglied | Bedeutung |
| --- | --- |
| `address` | die Adresse des Geräts aus `connection.address`, als Text |
| `await send(data)` | sendet Bytes; die Plattform hält vorher die nötige Pause zwischen Telegrammen ein |
| `await receive(size)` | liefert genau `size` Bytes, sonst `response_timeout` (oder `closed`, `resource_unavailable`) |
| `await receive_some()` | liefert mindestens ein Byte, und zwar alles, was gerade da ist; kommt nichts, `response_timeout`. Für Protokolle ohne feste Länge, die ein Parser Stück für Stück füttert (neu in 0.4.0) |
| `reset()` | meldet, dass der Zustand der Verbindung unbestimmt ist (halb gelesene Antwort, Protokollfehler). Vor dem nächsten Senden wird der Eingang geleert, bei einer Verbindung auf Abruf (HTTP) die Verbindung neu aufgebaut (neu in 0.4.0) |
| `peer` | `host` oder `host:port` einer Netzwerk-Ressource (der Port nur, wenn er nicht der Standardport der Ressourcenart ist: tcp 502, http 80, https 443), `""` bei einer seriellen; geeignet für den `Host`-Kopf (neu in 0.4.0) |
| `credentials` | die Zugangsdaten der Ressource als `Credentials(username, password)` oder `None`, wenn keine eingetragen sind; das Passwort ist ein `Secret` (`.reveal()`), `repr` zeigt nichts (neu in 0.4.0) |
| `memo` | Zwischenspeicher dieser Verbindung (ein veränderliches Wörterbuch `str` zu Objekt), geleert bei jedem Öffnen der Ressource. Hier gehört Zustand über Transaktionen hinweg hin (Anmeldung, Cookies), denn ein Adapter hält selbst keinen. Bei `connections > 1` hat jede Verbindung ihr eigenes `memo` (neu in 0.4.0) |

Regeln für Adapter:

- **Keine eigenen Timer, keine eigenen Pausen.** Die Frist für `receive` und die Pause vor `send` setzt die Plattform aus der Baudrate und der Konfiguration. Ein Adapter ruft nicht `asyncio.sleep` oder `time.sleep` auf.
- **Kein Herstellerwissen.** Ein Adapter kennt das Protokoll (Rahmen, Prüfsumme, Funktionscodes), nie ein Gerät, ein Register oder eine Einheit eines Herstellers. Das gehört in Geräteprofile und Geräteintegrationen.
- **Antwort prüfen, nie raten.** Ein Rahmen, der nicht zur Anfrage gehört (andere Einheit, Funktion, Transaktionsnummer, falsche Prüfsumme oder Länge), darf nie als Wert zurückgegeben werden; löse `CommunicationError("frame_error", reason=...)` aus. Die Plattform leert nach einer Zeitüberschreitung den Eingang, bevor das nächste Telegramm gesendet wird; eine späte Antwort bei TCP (Modbus-Transaktionsnummer) erkennt der Adapter selbst und liest weiter.
- Lesen Sie nicht mehr Bytes, als das Protokoll angibt: Zuerst die Länge aus dem Kopf, dann den Rest.
- Ein Adapter hält keinen Zustand zwischen Transaktionen, außer was er teilen muss (der Modbus-Adapter teilt den Zähler der Transaktionsnummern über alle TCP-Clients).

Der mitgelieferte Adapter `modbus` (`src/confluxius/integrations/modbus/`) ist das Vorbild für Protokolle mit festen Rahmen; sein Client bietet `read_coils`, `read_discrete_inputs`, `read_holding_registers`, `read_input_registers`, `write_coil`, `write_register`, `write_coils` und `write_registers`. Der Adapter `http` (`src/confluxius/integrations/http/`) ist das Vorbild für Protokolle mit Anmeldung, Zustand und Verbindungen auf Abruf. Mit den Schreibmethoden schreibt ein Plugin auf Geräte; die Plattform erlaubt das nur für Ausgänge, die der Betreiber freigegeben hat.

**Beispiel `schueco`: ein Textprotokoll mit Befehlen und Feldern.** Der mitgelieferte Adapter `schueco` (`src/confluxius/integrations/schueco/`) liest die Schüco-Wechselrichter an einem RS485-Bus. Er ist das Vorbild für Protokolle, bei denen eine Anfrage einen Befehl nennt und die Antwort eine Zeile mit Feldern ist; die Bedeutung der Felder steht nur im Profil des Geräteplugins `schueco_inverter`.

- **Anfrage:** `#`, die Geräteadresse zweistellig (1 bis 99, aus `connection.address`), das Befehlszeichen, CR. Beispiel `#010\r` (Adresse 1, Befehl 0). Befehle sind genau ein Zeichen aus `0-9`, `A-Z`, `a-z`.
- **Antwort:** ein LF (darf fehlen), `*`, Adresse, Befehl, der Nutztext, ein Leerzeichen, das Prüfbyte P und CR. P ist die Summe aller Bytes von `*` bis einschließlich des Leerzeichens davor, modulo 256, als rohes Byte. P kann selbst CR oder ein Leerzeichen sein; der Client erkennt das Ende der Antwort deshalb an der Prüfsumme, nicht am ersten CR (`framing.frame_end`).
- **Prüfungen:** Andere Adresse oder anderer Befehl im Kopf, falsches Prüfbyte, ein Kopf ohne `*`, Nicht-ASCII-Text und Bytes nach der Antwort sind `frame_error` mit Grund (`address`, `command`, `checksum`, `start`, `format`, `trailing`). Mehr als 256 Byte ohne Ende sind `response_too_large`. Ein Gerät, das schweigt (der SGI nachts, ein unbekannter Befehl), endet mit `response_timeout`.
- **Befehle des SGI 3502:** `9` liefert das Modell (Feld 0, `SG3502`), `0` die Messwerte. Andere Befehle sind nicht bekannt; der SGI beantwortet sie nicht.
- **Felder von Befehl 0** (Feld 0 ist das erste nach dem Kopf): 0 Status, 1 DC-Spannung V, 2 DC-Strom A, 3 DC-Leistung W, 4 AC-Spannung V, 5 AC-Strom A, 6 AC-Leistung W, 7 Temperatur °C, 8 Tagesertrag Wh. Die Statuscodes stehen im Profil (`map` des Punkts `status`); ein Code, den das Profil nicht kennt, bleibt im Punkt `status_code` als Zahl sichtbar.
- **Leser:** `SchuecoReader` (Adressierung `field`) stellt je Befehl einer Lesegruppe genau eine Anfrage; alle Punkte desselben Befehls kommen aus derselben Antwort. Ein Feld, das in der Antwort fehlt, fehlt im Ergebnis; die übrigen Punkte bleiben gültig.

**Broker-Protokolle.** Ein Adapter für eine Ressource `kind: mqtt` überschreibt zusätzlich `broker(adapter, settings)` (neu in 0.5.0; die Vorgabe löst `NotImplementedError` aus, und eine `mqtt`-Ressource mit einem solchen Adapter wird abgelehnt). `settings` ist ein `BrokerSettings(client_id, keepalive, credentials)`. Die Methode liefert ein `BrokerProtocol`: eine Zustandsmaschine ohne Ein- und Ausgabe, die nur Bytes erzeugt (`connect()`, `subscribe(filters)`, `unsubscribe(filters)`, `publish(message)`, `ping()`, `disconnect()`) und empfangene Bytes in Ereignisse zerlegt (`receive(data)` liefert `Connected`, `Refused(reason)`, `Delivered(message, reply)`, `Acknowledged(token, granted)`, `Pong` und `Skipped(reply)`), dazu `matches`, `valid_filter` und `valid_topic`. Verbindung, Fristen, Keepalive, Verteilung an Abonnenten und Wiederverbinden übernimmt die Plattform; für jede neue Verbindung ruft sie `broker()` erneut auf. Eine kaputte Eingabe meldet `receive()` mit `CommunicationError("frame_error")`. Optional (neu in 0.11.1) gibt `release(token)` die Paketkennung einer QoS-1-Veröffentlichung frei, deren Quittung nicht rechtzeitig kam; die Plattform ruft sie dann auf, sonst bleibt die Kennung bis zum nächsten Verbinden belegt. Das Vorbild ist das mitgelieferte Plugin `mqtt` (`src/confluxius/integrations/mqtt/`, MQTT 3.1.1 ohne Fremdbibliothek).

### HTTP-Client

Das mitgelieferte Protokoll-Plugin `http` (Adapter `http`, eigener Client auf h11, `requires: ["h11>=0.16"]`) liefert einer Geräteintegration oder Dienstintegration einen `HttpClient`. Die Ressource dazu ist `kind: http` (siehe Administratorhandbuch, „HTTP-Ressourcen“); das Manifest des Plugins nennt den Adapter unter `adapters` und die API unter `api`:

```yaml
id: http_load
version: 0.1.0
kind: service
entry: plugin:HttpLoad
api: ">=0.33,<0.34"
platforms: [linux-armv7, linux-aarch64, linux-x86_64]
adapters: [http]
```

Eine Anfrage ist eine Transaktion; die Antwort ist ein vollständiges `HttpResponse`:

```python
from decimal import Decimal, InvalidOperation

from confluxius.plugin_api import CommunicationError, Priority


async def read_power(self):
    try:
        async with self.context.connection().transaction(Priority.SCHEDULED) as http:
            response = await http.get("/status", query={"fields": "power_w"})
    except CommunicationError as error:
        self.context.log.debug(error.code)
        return
    if response.status != 200:
        return
    try:
        power = Decimal(str(response.json()["power_w"]))
    except (ValueError, KeyError, TypeError, InvalidOperation):
        return
    # Gerät und Entität vorher mit register_device anlegen, sonst gibt publish False zurück
    self.context.publish("meter", "power", power)
```

Der Client bietet:

- `await get(path, *, query=None, headers=(), once=False)` und `await request(method, path, *, query=None, headers=(), body=b"", once=False)`. Der Pfad beginnt mit `/`; `query` ist ein Wörterbuch und wird kodiert angehängt. Ein ungültiger Aufruf (Pfad ohne `/`, Zeichen außerhalb von latin-1) löst **`ValueError`** aus, kein `CommunicationError`.
- `HttpResponse` mit `status`, `reason`, `headers` (Namen klein geschrieben, in der Reihenfolge des Eingangs), `body` (Bytes), `header(name)`, `header_values(name)` und `json()` (löst `ValueError` aus, wenn der Körper kein JSON ist). `repr` zeigt weder Kopf noch Körper.

Was der Client für das Plugin übernimmt:

- **Anmeldung.** Auf `401` mit `WWW-Authenticate: Basic` oder `Digest` wiederholt er **genau einmal** mit den Zugangsdaten der Ressource (`link.credentials`); danach geht die Antwort, auch eine zweite 401, an den Aufrufer. Digest nach RFC 7616 mit `MD5` und `SHA-256` (auch `-sess`), mit `qop=auth` oder ohne qop (RFC 2069); Verfahren, Nonce und Zähler bleiben im `memo`, die folgenden Anfragen melden sich gleich an. Ohne Zugangsdaten sendet er nie eine Anmeldung, und eine 401 geht ohne Wiederholung an den Aufrufer. Formular- oder Token-Anmeldungen gehören in die Geräteintegration.
- **Cookies.** `Set-Cookie` wird gespeichert (nur `name=value`, höchstens 32 je Verbindung), jede Anfrage sendet sie zurück. Gelöscht wird ein Cookie mit `Max-Age` von 0 oder weniger, ohne `Max-Age` auch mit einem `Expires` in der Vergangenheit (nach der Uhr des Rechners; ein unlesbares Datum löscht nicht).
- **Verbindung.** Er schickt die Anfrage nach `connection_closed` vor dem ersten Antwortbyte einmal neu, wenn die Methode `GET`, `HEAD`, `OPTIONS`, `PUT` oder `DELETE` ist; sonst geht `connection_closed` an den Aufrufer. **Mit `once=True` sendet er nie neu**, auch nicht bei `GET` (neu in 0.24.0, siehe dort); die Wiederholung nach einer `401` bleibt, wird aber auch nur einmal gesendet. Eine Antwort, die erst mit dem Schließen der Verbindung endet (Körper ohne Längenangabe, ältere Firmware), gilt als vollständig. Nach einer vollständigen Antwort ohne `Connection: close` bleibt die Verbindung offen, sonst ruft er `link.reset()`.
- **Grenzen.** Körper bis 1 048 576 Bytes, Kopf bis 16 384 Bytes und 100 Zeilen, sonst `response_too_large`. Weiterleitungen (3xx) folgt er nicht. Er sendet keinen `Accept-Encoding`; eine Antwort mit `Content-Encoding` außer `identity` ist `frame_error` mit `reason="encoding"`, eine ungültige Antwort `frame_error` mit `reason="http"`.

Der Client setzt `Host`, `User-Agent`, `Content-Length`, `Cookie` und `Authorization` selbst; eigene Kopfzeilen unter diesen Namen gehören nicht in `headers`. Kein Text einer Ausnahme, keine URL, keine Kopfzeile und kein Körper gelangt in eine Fehlermeldung.

### Erlaubte Importe

| Plugin | Darf importieren |
| --- | --- |
| jedes Plugin | `confluxius.plugin_api`, die Standardbibliothek, die eigenen Module unter `confluxius_plugins.<id>` und die Pakete aus `requires` |
| **nur mitgelieferte** Plugins unter `src/confluxius/integrations/<id>/` | zusätzlich das eigene Unterpaket `confluxius.integrations.<id>` (absoluter Import) |

Relative Importe unter `src/` sind verboten. Hintergrund: Die Plattform lädt ein Plugin als `confluxius_plugins.<id>`; ein absoluter Import der eigenen Module unter `confluxius.integrations.<id>` funktioniert für mitgelieferte Plugins, weil das Paket installiert ist. Das Vertragstest-Kit erlaubt deshalb genau `confluxius.integrations.<manifest.id>` und meldet **jedes andere** `confluxius.integrations.<id>` als `forbidden_import`. Für Plugins von Dritten gilt diese Ausnahme nicht; sie importieren nur `confluxius.plugin_api`.

### Manifest

Alle Plugins verlangen jetzt `api: ">=0.33,<0.34"`. Eine Geräte- oder Dienstintegration nennt die Adapter, die sie versteht, unter `adapters`; die Plattform lehnt ein Plugin ab, das einen Adapter braucht, den kein angenommenes Protokoll-Plugin anbietet (`adapter_missing`).

## Formularvertrag

Einstellungen werden mit der Klasse `Field` beschrieben; dieselbe Beschreibung prüft von Hand geschriebene YAML-Konfiguration und zeichnet später das Formular der Oberfläche.

```python
from confluxius.plugin_api import Field

schema = Field(
    kind="object",
    fields={
        "token": Field(
            kind="string",
            secret=True,
            required=True,
            label_key="settings.token.label",
            help_key="settings.token.help",
        ),
        "interval_seconds": Field(
            kind="number",
            minimum=1,
            maximum=86400,
            default=60,
            label_key="settings.interval_seconds.label",
        ),
        "mode": Field(kind="choice", choices=("auto", "manual"), default="auto"),
        "manual_power": Field(kind="number", minimum=0, visible_when={"mode": "manual"}),
    },
)
```

Feldarten (`kind`): `string`, `integer`, `number`, `boolean`, `choice`, `object`, `list` (mit `item`) und `any`. Weitere Angaben:

| Angabe | Bedeutung |
| --- | --- |
| `required`, `default` | Pflichtfeld; Vorgabewert (muss selbst zum Feld passen) |
| `minimum`, `maximum` | Grenzen für `integer` und `number` |
| `choices` | feste Auswahlliste für `choice` |
| `options_from` | Name einer Quelle; die Auswahlliste liefert zur Laufzeit `Plugin.options(source, values)`. Entweder `choices` oder `options_from` |
| `pattern` | der ganze Text muss auf den regulären Ausdruck passen (nur `string`) |
| `secret` | geheimes Feld: kommt aus der Geheimnisdatei, wird nie angezeigt oder zurückgeliefert |
| `visible_when` | das Feld gilt nur, wenn die genannten Nachbarfelder die genannten Werte haben; sonst ist eine Angabe `not_applicable`. Die Nachbarfelder müssen selbst sichtbar sein (verkettete Abhängigkeiten; Zyklen gelten als verborgen), und der Vergleich ist typstreng: `True` passt nicht auf `1`. Statt eines Werts darf ein Tupel stehen; es bedeutet „einer davon“ (`visible_when={"kind": ("http", "mqtt")}`, neu in 0.5.0) |
| `label_key`, `help_key` | Übersetzungsschlüssel für Beschriftung und Hilfetext |
| `option_keys` | Übersetzungsschlüssel für die Einträge einer Auswahlliste, je Wert als Text (`{"0": "settings.qos.option.0", "1": "settings.qos.option.1"}`). Nur bei `choice` mit festen `choices` oder bei `integer`, dessen `minimum` und `maximum` höchstens fünf Werte zulassen (solche Felder zeigt die Oberfläche als Liste); jeder Wert braucht genau einen Schlüssel. Gespeichert und geprüft wird weiter der Wert selbst. Erklärt die Liste ihre Einträge, kann `help_key` entfallen (neu in 0.21.0) |

Ein Verstoß ergibt eine Meldung mit Code und Parametern (zum Beispiel `required`, `too_small`, `not_in_choices`, `unknown_key`), nie mit dem eingegebenen Wert, damit kein Geheimnis in einer Fehlermeldung landet.

### Mehrere Schritte

Ein `Form` teilt die Felder des Schemas in Schritte; jedes Feld der obersten Ebene steht in genau einem Schritt oder, **neu in 0.20.0**, in `Form(hidden=(…))`: Felder, die die Einrichtung bewusst nicht anbietet (etwa Listen, die nur in der YAML-Datei stehen sollen). Ein Feld steht nie an beiden Stellen:

```python
from confluxius.plugin_api import Form, FormStep

form = Form(
    steps=(
        FormStep(key="auth", title_key="form.auth.title", fields=("token",)),
        FormStep(key="site", title_key="form.site.title", fields=("interval_seconds", "mode")),
    )
)
```

`Plugin.check(step, values)` prüft die Angaben eines Schritts mit einem echten Abruf beim Gegenüber und liefert `FieldError(path, code, params)` für jedes fehlerhafte Feld. `Plugin.options(source, values)` liefert `Option(value, label_key)` für Felder mit `options_from`; so kann ein späterer Schritt von den Eingaben des vorigen abhängen. Fehlercodes und Optionstexte sind Übersetzungsschlüssel.

`check_step(form, schema, step, values)` prüft die Eingaben der bisherigen Schritte plus dieses Schritts gegen das ganze Schema und liefert nur die Probleme der Felder dieses Schritts. So werden Abhängigkeiten über `visible_when` richtig beurteilt, auch wenn das Feld, von dem sie abhängen, in einem früheren Schritt steht. Ein unbekannter Schritt löst `KeyError` aus. `step_schema` bleibt für die Darstellung eines einzelnen Schritts.

**Nachträgliches Ändern.** Der Bearbeiten-Dialog der Oberfläche baut seinen Abschnitt „Einstellungen“ aus dem `form` des Plugins: Es erscheinen nur Felder, die in den Schritten (`steps`) des Formulars genannt sind; Felder der Arten `object` und `list` zeigt der Dialog nicht. Felder mit `secret=True` behandelt die Plattform selbst: Der Wert wird nie zurückgegeben (der Dialog sieht nur, ob einer gesetzt ist) und liegt in der Geheimnisdatei; das Plugin bekommt ihn beim Start wie jede andere Einstellung. Ein Plugin muss dafür nichts tun.

## Profilformat

Geräteprofile sind YAML-Dateien im Verzeichnis `profiles/` des Plugins; der Dateiname ohne `.yaml` ist der Profilschlüssel. Die Plattform prüft Aufbau, Übereinstimmung mit dem Katalog der Entitäten und Querverweise. Fehler tragen Codes und Pfade, nie Text aus der Datei. Ein ungültiges Profil wird übersprungen und mit `profile_invalid` als Warnung gemeldet; das Plugin bleibt angenommen.

```yaml
manufacturer: Example
model: EX-1000
firmware: {from: "1.0", to: null}
verification: field_tested          # verified_document | field_tested | unverified
defaults: {byte_order: big, word_order: big}
points:
  power_scale:
    helper: true
    stages: {decode: {type: s16}}
  ac_power:
    entity: {name: entity.ac_power, entity_type: sensor, measurement_class: power, unit: W,
             role: pv_production}
    stages:
      decode: {type: s16}
      invalid: [-32768]
      combine: {op: pow10, with: power_scale}
      plausible: {min: 0, max: 12000}
      normalize: {from_unit: W}
  charge_limit:
    entity: {name: entity.charge_limit, entity_type: number, measurement_class: power, unit: W}
    stages: {decode: {type: u16}}
    write: {minimum: 0, maximum: 5000, step: 100, confirm_seconds: 30, tolerance: 50}
variants:
  modbus:
    transport: modbus
    addressing: register
    points:
      ac_power: {address: 30775}
      power_scale: {address: 30776}
      charge_limit: {address: 40100}
    no_read_together: [[charge_limit, ac_power]]
  http:
    transport: http
    addressing: path
    points:
      ac_power: {path: data.ac.power}
      power_scale: {path: data.ac.scale}
    unsupported: [charge_limit]
test_cases:
  - {variant: modbus, point: ac_power, raw: {ac_power: [500], power_scale: [1]}, expected: "5000"}
```

- **Prüfstatus** (`verification`): `verified_document` (gegen Herstellerunterlage verifiziert), `field_tested` (praktisch geprüft) oder `unverified`. Ein ungeprüftes Profil wird immer geladen und hat nie einen schreibbaren Punkt: `DeviceProfile.write_points()` ist dafür leer. Ein Gerät mit einem ungeprüften Profil liest auch ohne Bestätigung; die freiwillige Bestätigung am Gerät (`profile_check` im Eintrag, ausgestellt im Assistenten oder in der Geräteliste nach einem Vergleich mit Display oder App) ändert nur, was die Geräteliste zum Profil sagt. Der Schalter `plugins.allow_unverified_profiles` ist überholt und wirkt nicht mehr auf das Lesen. Für diese Prüfung zählen im Profil `plausible` und `invalid` je Punkt, ein `identify`-Block (Modell und Firmware werden mit der Bestätigung gespeichert) und eine Entität an jedem Messpunkt, den man mit dem Display vergleichen kann. Die Bestätigung gilt für den Inhalt des Profils (Adressen, Leseregeln, Wertstufen der Variante); Texte, Entitäten und `test_cases` gehören nicht dazu.
- **Messpunkte** (`points`): entweder ein Punkt mit `entity` (wird eine Entität) oder ein Hilfspunkt mit `helper: true` (wird nur mitgelesen, zum Beispiel ein Skalierungsfaktor). Genau eines von beiden. Ein Hilfspunkt ist nie schreibbar. `write` beschreibt die Grenzen eines schreibbaren Punkts; bei einem Modbus-Profil kommen `address`, `values`, `readback`, `persistent` und das Pflichtfeld `min_interval_seconds` dazu (siehe „Neu in 0.32.0“). Auch dort schreibt nur ein geprüftes Profil.
- **Aufbereitungsstufen** (`stages`): neun Schlüssel für sieben fachliche Stufen, siehe „Stufen der Wertaufbereitung“.
- **Anschlussvarianten** (`variants`): eine Variante je Anschlussweg (`modbus`, `http`, `meter`, …) mit den Adressdaten ihrer Punkte. `transport` ist eine Beschriftung für die Kompatibilitätsliste und die Einrichtung; **`addressing` ist Pflicht** und bestimmt, wie die Adressen der Punkte gelesen werden (siehe „Adressierungsarten“). `unsupported` nennt Punkte, die diese Variante nicht liefert; `read_together` und `no_read_together` sind Listen von Listen von Punktnamen: Punkte, die in einem Lesevorgang gelesen werden sollen, bzw. nicht zusammen gelesen werden dürfen (Sperrliste). `options` sind Optionen des Lesers der Variante (`max_gap`, `separator`). Jede Variante muss jeden Entitätspunkt entweder haben oder als `unsupported` nennen; das Vertragstest-Kit prüft das als `variant_missing_entity`.
- **Prüffälle** (`test_cases`): Variante, Punkt, Rohdaten und erwarteter Wert als Text, siehe „Prüffälle“. Das Vertragstest-Kit führt sie durch die Kette der Wertaufbereitung aus.

Der Name einer Entität im Profil (`entity.ac_power`) ist ein Übersetzungsschlüssel im Namensraum des Plugins, siehe nächstes Kapitel. Das Beispielprofil liegt unter `examples/plugins/example_device/profiles/ex_1000.yaml`.

### Adressierungsarten

Jede Variante nennt unter `addressing`, wie ihre Punkte adressiert sind. Der Protokolladapter der Ressource muss einen Leser für diese Art anbieten (siehe „Lesevertrag“); sonst ist die Instanz `variant_needs_reader`. Die Angaben je Punkt unter `variants.<name>.points.<punkt>`:

| `addressing` | Angaben je Punkt |
| --- | --- |
| `register` | `table`: `holding` (Vorgabe), `input`, `coil` oder `discrete`; `address` 0 bis 65535 (Pflicht); `length` 1 bis 125 Register, nur und genau bei `decode.type: string` |
| `path` | `path`: Punktpfad in eine JSON-Antwort (`data.ac.power`; ein Listenindex ist ein Ziffernsegment); `request`: Adresse der Abfrage (zum Beispiel `/status`), je Punkt oder für die ganze Variante als Option `request` (die Angabe am Punkt hat Vorrang; fehlt beides, scheitert die Planung mit `no_request`). Punkte mit gleicher Adresse werden mit einer Abfrage gelesen. Führt der Pfad ins Leere oder auf ein Objekt oder eine Liste, fehlt der Punkt im Ergebnis; nur dieser Punkt wird dann gemeldet, der Lauf bleibt gültig |
| `field` | `command`: 1 bis 64 druckbare ASCII-Zeichen; `field`: Ganzzahl ab 0; optional `char`: Ganzzahl ab 0, ein Zeichen des Felds (fehlt das Zeichen, fehlt der Punkt); die Variante darf unter `options` ein `separator` nennen; ohne ihn trennt der Leser des Adapters `schueco` an Folgen von Leerraum, mit ihm an genau diesem Text |
| `offset` | `command`; `offset` ab 0; `length` 1 bis 1024 Byte, nur und genau bei `string` |

Bei `coil` und `discrete` muss `decode.type` gleich `bool` sein; `bool` an einem Register braucht `decode.bit` (0 bis 15). Die Breite eines Punkts ergibt sich aus dem Typ: `u8`, `s8` ein Byte (nur bei `offset`; an einem Register oder beim Schreiben sind sie abgelehnt), `u16`, `s16` ein Register, `u32`, `s32`, `f32` zwei, `u64`, `s64`, `f64` vier (bei `offset` 2, 4 und 8 Byte), `string` aus `length`. Leser der mitgelieferten Adapter: `register` liest `modbus`, `path` liest `http`, `field` liest `schueco` und `pi30`, `offset` lesen `daly` und `ble_bms`. Ein Adapter ohne Leser für seine Adressierung ergibt `variant_needs_reader`. Die Zähleradressierung über OBIS (`code`) folgt später.

### Stufen der Wertaufbereitung

Ein Punkt durchläuft seine Stufen in fester Reihenfolge: `decode → invalid → scale → combine → formula → map → plausible → normalize`. `formula` gehört fachlich zur Stufe „Verknüpfen“ wie `combine`; `postprocess: true` ist der Ausweg in Plugin-Code und ersetzt `scale`, `combine`, `formula` und `map` (Reihenfolge dann `decode → invalid → postprocess → plausible → normalize`; zusammen mit einer dieser Stufen ist es ein Ladefehler `postprocess_exclusive`). Gerechnet wird mit `Decimal` (28 Stellen), nie mit `float`.

| Stufe | Schlüssel | Beispiel |
| --- | --- | --- |
| `decode` | `type` (`u8 s8 u16 s16 u32 s32 u64 s64 f32 f64 string bool`), `byte_order`, `word_order` (`big`/`little`; Vorgabe aus `defaults` des Profils, sonst `big`), `bit`, `encoding` (`ascii`, `latin-1`, `utf-8`) | `decode: {type: u32, word_order: little}` |
| `invalid` | Liste von Werten, die „kein Wert“ bedeuten (Qualität `unavailable`, Grund `no_value`) | `invalid: [-32768, 65535]` |
| `scale` | `factor`, `divisor`, `offset`; Ergebnis = Wert × factor / divisor + offset | `scale: {factor: 1, divisor: 10}` |
| `combine` | `op` (`mul`, `pow10`, `add`) und `with` (Punktname) | `combine: {op: pow10, with: power_scale}` |
| `formula` | `expr`, siehe unten | `formula: {expr: "a * b / 1000"}` |
| `map` | `values`: Zahl oder Text zu Text; ein unbekannter Wert ist `implausible` (Grund `unmapped`) | `map: {values: {0: standby, 1: running}}` |
| `plausible` | `min`, `max`, `max_step` (größte Änderung zum letzten gültigen Wert), `monotonic` | `plausible: {min: 0, max: 12000}` |
| `normalize` | `from_unit`, `invert` (Vorzeichen umkehren), `digits` (Nachkommastellen, gerundet auf die gerade Ziffer, `ROUND_HALF_EVEN`) | `normalize: {from_unit: kW, invert: true, digits: 1}` |

`normalize` kennt die Umrechnungen W↔kW, Wh↔kWh (je ×1000) und ct/kWh↔EUR/kWh (×100); eine `from_unit` gleich der Einheit der Entität rechnet nichts um, jede andere Kombination ist ein Ladefehler (`unit_conversion_unknown`). Gleitkommawerte werden vor der Rechnung sauber in Dezimalzahlen gewandelt (`f32` über den kürzesten Dezimaltext mit 1 bis 9 gültigen Stellen, der wieder dieselben vier Bytes ergibt, `f64` über `repr`), NaN und unendlich sind `implausible` (Grund `undecodable`). Zahlen aus Gerätetext (Adressierung `field`) dürfen höchstens 64 Zeichen lang sein, Texte (`string`) wie bei `path` höchstens 256 Zeichen, sonst ist der Punkt `undecodable`.

**Strenge Prüfung der Stufen (Migration von 0.5).** Seit 0.6.0 prüft das Laden den Inhalt jeder Stufe, nicht mehr nur ihre Form: unbekannte Schlüssel (`unknown_key`), falsche Typen und Grenzen, Verweise auf unbekannte Punkte, Kreise und Einheiten ohne Umrechnung sind Ladefehler. Ein Profil aus 0.5, das bisher mit beliebigem Inhalt einer Stufe durchging, muss darum nachgezogen werden; das Vertragstest-Kit meldet jede Stelle als Befund `profile`.

**Formeln** (`expr`) sind ein kleiner Ausdruck, kein Programmcode: Dezimalzahlen (auch `1.5e3`), Punktnamen (`[a-z_][a-z0-9_]*`), `+ - * /`, einstelliges `-`, Klammern und die Funktionen `min(…)`, `max(…)` (mindestens zwei Argumente), `abs(x)` und `round(x, n)` (n 0 bis 10). Die Größenordnung (Zehnerpotenz) einer Zahl im Text darf höchstens 100 betragen (`1e100` ja, `1e101` nein); sonst ist die Formel `formula_invalid`. Höchstens 200 Zeichen und Schachtelungstiefe 20; es gibt kein `eval`. Die Formel wird beim Laden geprüft (`formula_invalid` mit Position, `unknown_point` bei unbekanntem Namen). Zur Laufzeit führen Division durch null oder Überlauf zu `implausible` mit Grund `formula_failed`.

**Unplausible Werte** werden nicht übernommen: Bei `implausible` bleibt der letzte gültige Wert des Punkts (aus diesem Prozess) stehen, die Qualität ist `implausible`. `max_step` und `monotonic` vergleichen mit diesem Wert; nach einem Neustart gibt es keinen, und die erste Messung wird nur gegen `min` und `max` geprüft. Damit ein getauschter Zähler oder ein einzelner Ausreißer den Punkt nicht dauerhaft sperrt, gilt ein abgelehnter Wert nach einer Weile als neuer Stand: wenn mindestens drei Messungen über mindestens zehn Minuten untereinander zu `max_step` und `monotonic` passen und keine gültige dazwischenliegt. Der vergleichende Wert wird dann vergessen (Warnung `new level` im Log), und die nächste Messung wird geprüft wie die erste nach einem Neustart. Schreibpunkte dürfen kein `combine`, `formula`, `map` und kein `postprocess` haben (`write_not_reversible`), weil die Rückwärtskette (`normalize`, `scale`, `decode` umgekehrt) eindeutig sein muss.

**`postprocess`.** Ein Punkt mit `postprocess: true` wird von der Methode `postprocess(point, values)` der Geräteintegration ausgewertet. `values` enthält die verarbeiteten Werte der übrigen Punkte der Gruppe; solche Punkte werden nach allen anderen und erst nach der letzten Leseanfrage des Laufs ausgewertet. Eine Ausnahme (oder ein Rückgabewert, der kein Wert ist) macht nur diesen Punkt `implausible` (Grund `postprocess_failed`); Text und Messwerte kommen nie ins Log.

### Verweise und Hilfspunkte

`combine.with` und die Namen in einer Formel sehen den **verarbeiteten** Wert des anderen Punkts, also nach dessen eigenem `decode → invalid → scale → combine → formula`; auf `map`, `plausible` und `normalize` des anderen Punkts wartet der Verweis nicht. Ein Kreis von Verweisen ist ein Ladefehler (`reference_cycle`). Ein Punkt, auf den verwiesen wird, kommt automatisch in dieselbe Lesegruppe, auch wenn er keine Entität ist (Hilfspunkt, `helper: true`); er wird gelesen, aber nicht veröffentlicht. Ist der Hilfspunkt ungültig, ist der abhängige Punkt `implausible` mit Grund `helper_invalid`.

### Einrichtungshinweise

Eine Variante darf unter `setup` Angaben für die spätere Einrichtung durch den Anwender machen:

```yaml
variants:
  modbus:
    transport: modbus
    addressing: register
    setup:
      hints: [setup.modbus.enable]           # Übersetzungsschlüssel des Plugins
      quirks: [quirk.slow_after_midnight]
      defaults: {baudrate: 19200, parity: N, address: 3}
```

`hints` (Hinweise zur Einrichtung) und `quirks` (bekannte Eigenheiten im Betrieb) sind Übersetzungsschlüssel aus den Sprachdateien des Plugins; das Vertragstest-Kit nimmt sie in die gesuchten Schlüssel auf (fehlt einer in `en.json`, ist das `missing_translation`, nur in `de.json` der Hinweis `incomplete_language`). `defaults` nennt Vorgaben für die Verbindung: `port`, `baudrate`, `bytesize`, `parity`, `stopbits` mit den Typen und Grenzen einer Ressource und `address` (Geräteadresse: Ganzzahl 0 bis 65535 oder Text mit 1 bis 64 Zeichen). Angezeigt werden sie von der Oberfläche und der Kompatibilitätsliste. Der Assistent übernimmt die Leitungswerte in die serielle Ressource und schlägt `address` im Schritt „Adresse“ vor, bei `serial` und `tcp` (und bei einem Netzwerkgerät mit `Attachment.shared`); eine Adresse, die der Anwender selbst eingetippt hat, bleibt. Nennen Sie hier die Werkseinstellung des Geräts, damit ein einzelnes Gerät ohne Nachschlagen eingerichtet ist.

### Prüffälle

Ein Prüffall nennt `variant`, `point`, `raw` (Rohdaten je beteiligtem Punkt, Hilfspunkte eingeschlossen) und `expected`. Die Rohdaten richten sich nach der Adressierung: bei `register` eine Liste von Ganzzahlen 0 bis 65535 (bei `coil` und `discrete` von `true`/`false`), bei `offset` ein Hex-Text (`"0A1B"`), bei `field` ein Text, bei `path` ein JSON-Wert. Länge und Typ müssen zur Breite des Punkts passen (`test_case_invalid`). Das Kit führt jeden Fall durch die Kette der Variante; `expected` ist der Endwert als Text (`"5000"`, `"true"`, ein Optionstext) oder `implausible:<grund>`, `unavailable:<grund>`, `none`. Eine Abweichung meldet das Kit als `test_case_failed` mit Erwartung und Ergebnis. Für jeden Prüffall eines Schreibpunkts prüft es außerdem, dass Vor- und Rückwärtskette zusammenpassen (`not_reversible`).

### Kennungspunkte und Firmware

Ein Profil kann angeben, woran die Plattform das Gerät erkennt (`identify`), und einzelne Punkte auf Firmwarestände beschränken (`firmware` am Punkt):

```yaml
identify:
  model: {point: model_text, pattern: "EX-1000.*"}
  firmware: {point: firmware_text, pattern: "V(\d+)\.(\d+)"}
  serial: {point: serial_text}
points:
  battery_power:
    firmware: {from: "2.0", to: null}
```

- **Kennungspunkte** (`identify`): `model`, `firmware` und `serial` nennen je einen Punkt (`point`), der den Text liefert. Es müssen Hilfspunkte sein (`helper: true`), also ohne Entität. Jede Variante muss jeden Kennungspunkt entweder adressieren oder unter `unsupported` nennen. `pattern` ist ein regulärer Ausdruck (höchstens 200 Zeichen): Beim Modell muss er auf den ganzen Text passen (`re.fullmatch`). Bei der Firmware wird er im Text gesucht, und seine Gruppen sind die Versionszahlen; er muss mindestens eine Gruppe enthalten, sonst wäre die Firmware nie lesbar (`pattern_invalid`). Eine optionale Gruppe, die nicht teilnimmt, macht die Version unlesbar.
- **Firmware am Punkt** (`firmware: {from, to}`): Der Punkt gilt nur für Geräte, deren Firmware in diesem Bereich liegt. Beide Grenzen sind eingeschlossen; `null` oder ein fehlender Schlüssel lässt die Seite offen. Die Firmware am Profil (`firmware` auf oberster Ebene) bleibt wie bisher.
- **Vergleich**: Firmwaretexte werden als Zahlenfolge verglichen, nicht als Text. Ohne Muster zählt jede Gruppe aus ASCII-Ziffern der Reihe nach (`"V2.10.1"` ist `(2, 10, 1)`). Die kürzere Folge wird mit Nullen aufgefüllt, also ist `2.0` gleich `2` und `2.10` größer als `2.9`. Ein Text, der nicht lesbar ist (länger als 64 Zeichen, mehr als 8 Gruppen, eine Gruppe mit mehr als 9 Ziffern, keine Ziffern), ergibt keine Zahlenfolge; die Hilfsfunktionen `firmware_numbers`, `compare_firmware` und `firmware_in_range` stehen in `confluxius.plugin_api`.
- **Codes**: `identify_point_not_helper` (ein Kennungspunkt hat eine Entität), `identify_point_not_addressed` (eine Variante nennt einen Kennungspunkt weder bei `points` noch bei `unsupported`), `pattern_invalid` (das Muster lässt sich nicht übersetzen, ist zu lang oder hat bei der Firmware keine Gruppe), `firmware_invalid` (eine Grenze ist keine lesbare Version, oder `from` liegt nach `to`); ein unbekannter Punkt ist `unknown_point`.
- **Migration 0.32 nach 0.33**: Rein additiv: `Connection.datagrams()` und `Connection.address`, die Anschlussart `multicast` mit `Multicast`, `Heard` und `Setup.identify` sowie `Throttle` (siehe „Empfang im Heimnetz (Multicast)“). Manifeste brauchen `api: ">=0.33,<0.34"`, ein Plugin mit `<0.33` wird abgelehnt.
- **Migration 0.31 nach 0.32**: Manifeste brauchen `api: ">=0.32,<0.33"`, ein Plugin mit `<0.32` wird abgelehnt. **Bricht Profile:** Jeder `write:`-Block braucht jetzt `min_interval_seconds`, den kürzesten Abstand zwischen zwei Schreibvorgängen; bisher galten 60 Sekunden als Vorgabe. Bei `persistent: true` müssen es mindestens 300 Sekunden sein. Außerdem muss `tolerance` kleiner sein als `step` und als der kleinste Abstand zwischen zwei Einträgen von `values` (`write_tolerance_too_large`). Neu und rein additiv sind `PointWriter`, `ProtocolAdapter.writer`, `WriteResult.unchanged`, `respect_health`, `WritePoint.values` sowie `write.address`, `write.readback` und `write.persistent` im Profil. Ein Plugin ohne Profile mit `write:` braucht nur den neuen Versionsbereich.
- **Migration 0.30 nach 0.31**: Rein additiv: das freiwillige Manifestfeld `category`. Manifeste brauchen `api: ">=0.31,<0.32"`, ein Plugin mit `<0.31` wird abgelehnt.
- **Migration 0.29 nach 0.30**: Rein additiv: `Connection.connected`, `Connection.connections` und `Connection.wait_disconnected` (siehe „Neu in 0.30.0“). Manifeste brauchen `api: ">=0.30,<0.31"`, ein Plugin mit `<0.30` wird abgelehnt.
- **Migration 0.28 nach 0.29**: Rein additiv: die Messgrößenklasse `power_factor` (siehe „Neu in 0.29.0“). Manifeste brauchen `api: ">=0.29,<0.30"`, ein Plugin mit `<0.29` wird abgelehnt.
- **Migration 0.27 nach 0.28**: Rein additiv: die Einheiten `VA` und `var` (siehe „Neu in 0.28.0“). Manifeste brauchen `api: ">=0.28,<0.29"`, ein Plugin mit `<0.28` wird abgelehnt.
- **Migration 0.26 nach 0.27**: Rein additiv: `setup.min_pause_seconds` einer Variante und `VariantSetup.min_pause_seconds` (siehe „Neu in 0.27.0“). Die Vorgabe von `connection.min_pause_seconds` im Eintrag ist `None` statt 0, das Ergebnis ohne Profilangabe bleibt 0. Manifeste brauchen `api: ">=0.27,<0.28"`, ein Plugin mit `<0.27` wird abgelehnt.
- **Migration 0.25 nach 0.26**: Rein additiv: die Anschlussart `tcp` mit `TcpMode` und `Attachment.tcp_modes` (siehe „Neu in 0.26.0“). Manifeste brauchen `api: ">=0.26,<0.27"`, ein Plugin mit `<0.26` wird abgelehnt.
- **Migration 0.24 nach 0.25**: Rein additiv: der Einrichtungsschritt `profile` (siehe „Neu in 0.25.0“) und der Parameter `profile_count` von `check_setup`. Manifeste brauchen `api: ">=0.25,<0.26"`, ein Plugin mit `<0.25` wird abgelehnt.
- **Migration 0.23 nach 0.24**: Die Ergänzungen sind rein additiv (`OutputKind`, `OutputAction`, `WritePoint.output`, `kind`, `action`); Manifeste brauchen `api: ">=0.24,<0.25"`, ein Plugin mit `<0.24` wird abgelehnt. Ohne die neuen Angaben ist jeder Schreibpunkt ein eigener Ausgang. Ein Plugin, das schon Werte vom Typ `button` liefert, beachtet, dass sie keine Werte mehr sind (siehe „Neu in 0.24.0“).
- **Migration 0.22 nach 0.23**: Rein additiv: die Anschlussart `server` für Exportplugins mit `ExportIntegration.check_target` (siehe „Einrichtung im Assistenten“) und `TARGET_PROBLEMS`. Manifeste brauchen `api: ">=0.23,<0.24"`; ein Plugin mit `<0.23` wird abgelehnt.
- **Migration 0.21 nach 0.22**: Rein additiv: `PluginContext.history_feed` (siehe „Aus der Historie senden“) und das Manifestfeld `reads_history`. Manifeste brauchen `api: ">=0.22,<0.23"`; ein Plugin mit `<0.22` wird abgelehnt.
- **Migration 0.20 nach 0.21**: Nur die Version im Manifest ändert sich (`api: ">=0.21,<0.22"`); `Field.option_keys` kam hinzu und ist optional.
- **Migration 0.19 nach 0.20**: Rein additiv: die Anschlussart `broker` für Exportplugins (siehe „Einrichtung im Assistenten“) und `Form.hidden`. Manifeste brauchen `api: ">=0.20,<0.21"`.
- **Migration 0.18 nach 0.19**: Neu sind `PluginContext.is_exported` und die Auswahl je Exportziel (siehe „Auswahl je Ziel“). Ein Geräte-, Dienst- oder Protokollplugin braucht nur `api: ">=0.19,<0.20"`. Ein Exportplugin mit eigener Warteschlange prüft zusätzlich vor dem Senden mit `is_exported`.
- **Migration 0.17 nach 0.18**: Rein additiv: `PluginContext.watch_sources`, `entity_uid` und `check_entity` (siehe „Werte beobachten“), das Manifestfeld `reads_values` und das Zustandskennzeichen `substituted`; Manifeste brauchen `api: ">=0.18,<0.19"`.
- **Migration 0.16 nach 0.17**: Rein additiv. `PluginContext.location` (`SiteLocation(latitude, longitude)` oder `None`) liefert den Standort der Anlage; Manifeste brauchen `api: ">=0.17,<0.18"`.
- **Migration 0.15 nach 0.16**: Nur die Version im Manifest ändert sich (`api: ">=0.16,<0.17"`); `Plugin.display_defaults` kam hinzu.
- **Migration 0.14 nach 0.15**: Nur die Version im Manifest ändert sich (`api: ">=0.15,<0.16"`); `Setup`, `Attachment`, `Preset` und `Plugin.wizard` kamen hinzu.
- **Migration 0.13 nach 0.14**: Nur die Version im Manifest ändert sich (`api: ">=0.14,<0.15"`); `publish_series`, `read_series`, `SeriesResult` und `Series.unit` kamen hinzu.
- **Migration 0.12 nach 0.13**: Nur die Version im Manifest ändert sich (`api: ">=0.13,<0.14"`); `Verification.DEVICE_REPORTED` kam hinzu.
- **Migration 0.11 nach 0.12**: Nur die Version im Manifest ändert sich (`api: ">=0.12,<0.13"`); alle Ergänzungen sind optional.
- **Migration 0.10 nach 0.11**: Nur die Version im Manifest ändert sich (`api: ">=0.11,<0.12"`); alle Ergänzungen sind abwärtsverträglich.
- **Migration 0.9 nach 0.10**: Nur die Version im Manifest ändert sich (`api: ">=0.10,<0.11"`); alle Ergänzungen sind abwärtsverträglich.
- **Migration 0.8 nach 0.9**: Nur die Version im Manifest ändert sich (`api: ">=0.9,<0.10"`); bestehende Profile laden unverändert.

**Ablauf zur Laufzeit.** Er gilt nur für Instanzen, deren Profil `identify` hat und die ihre Geräte nicht erst aus Daten lernen (`learns_devices`); alle anderen laufen unverändert.

1. **Wann gelesen wird:** Die Plattform ruft `discover()` auf und liest dann einmal die Kennungspunkte, bevor sie das Gerät anmeldet und den Leseplan baut. Der Lauf bekommt höchstens 5 Sekunden (und höchstens ein Drittel des Einrichtungszeitraums `setup_timeout`). Ein Timeout oder ein Fehler lässt den Start nicht scheitern. Der Kennungsjob steht nie in der Liste der Lesejobs des Schedulers; er liest nur die Kennungspunkte und veröffentlicht nichts.
2. **Der Filter:** Punkte, deren Firmwarebereich die gelesene Firmware nicht enthält, entfallen aus Entitäten, Lesegruppen, Schreibpunkten und Fähigkeiten. Ausgeschlossen ist auch jeder Punkt, der über `combine` oder `formula` (auch über mehrere Stufen) auf einen ausgeschlossenen Punkt verweist. Ist die Firmware unbekannt, entfallen alle Punkte mit Bereich (die Probe nennt sie unter `firmware_unchecked`). Die Kennungspunkte selbst werden nie gefiltert. Aus dem Modell und der Firmware der Kennung füllt die Plattform `model` und `firmware` des Geräts in der Registry.
3. **Rückfall auf die Registry:** Ist die Kennung beim Start nicht lesbar (Timeout, Lesefehler, Ressource noch nicht offen) oder kommt die Firmware nicht mit (etwa weil nur das Modell antwortet), nimmt die Plattform den Firmwaretext, den die Registry vom Gerät gespeichert hat, und liest daraus mit dem Firmwaremuster die Zahlenfolge. Sie überschreibt die gespeicherte Firmware dabei nicht. Weiß auch die Registry nichts, gilt die Firmware als unbekannt. Ebenso bleibt das früher ausgelesene Modell am Gerät stehen, sofern das Profil ein Modell liest; der Name eines Profils zählt dabei nicht als ausgelesen.
4. **Nachlesen:** Nach dem Start liest eine Aufgabe die Kennung erneut: der erste Versuch 30 Sekunden nach dem Start, wenn sie ungelesen ist, danach alle 600 Sekunden, solange sie ungelesen ist oder die Firmware noch nicht vom Gerät bestätigt ist, und alle 86 400 Sekunden (täglich), sobald sie gelesen ist. Ein Versuch entfällt, solange das Gerät laut Nachtregel still sein darf (`offline_expected`). Nach einem entfallenen Versuch wird nach 60 Sekunden wieder nachgesehen, damit die Kennung kurz nach dem Ende der Nacht gelesen wird; scheitert ein Versuch (keine Antwort oder kein neuer Leseplan), folgt der nächste nach 600 Sekunden, auch wenn die Kennung schon bekannt war. Ändert sich die Zahlenfolge der Firmware, wird der Filter neu angewendet, das Gerät neu angemeldet (Entitäten, die nun fehlen, werden verwaist und ihre Zustände `unavailable`), der Leseplan erneuert (scheitert die Planung, bleibt alles wie es war und es wird ein Fehler ohne Texte protokolliert) und `instance <id>: firmware changed, read plan renewed` geschrieben, ohne Firmwaretext. Ändert sich nur der Text oder wird ein ungelesener Stand gelesen, wird das Gerät mit dem neuen Text angemeldet, ohne den Leseplan zu ändern. Die Aufgabe endet mit der Instanz.
5. **Erreichbarkeit:** Jeder gescheiterte Kennungslauf zählt in der Erreichbarkeit des Geräts wie ein gescheiterter Lesejob (Gerätezustand und Sperre). Das ist gewollt: Ein Gerät, das die Kennung nicht beantwortet, ist meist auch sonst nicht erreichbar.
6. **Seriennummer:** Sie steht nur in der Ausgabe des Verbindungstests; die Registry hat dafür noch kein Feld.
7. **Verbindungstest (`probe`):** Die Ausgabe hat zusätzlich das Objekt `identity` mit `model`, `firmware`, `serial` (Texte oder `null`), `checks` (`model_mismatch`, `firmware_out_of_range`, `firmware_unknown`), `suggestions` (Schlüssel der Profile des Plugins, die zur Kennung passen) und `firmware_unchecked` (Punkte, die wegen unbekannter Firmware entfallen). Eine Abweichung ist ein Hinweis; der Exit-Code bleibt 0. Unter `items` steht kein Kennungsjob. Ein Modelltext über 64 Zeichen gilt ohne Prüfung des Musters als `model_mismatch`.

## Lesen durch die Plattform

Eine Geräteintegration liest nicht selbst; sie beschreibt nur, was gelesen werden soll. Alles Weitere übernimmt die Plattform.

**Profil und Variante der Instanz.** Der Administrator nennt je Instanz `profile` und `variant` (siehe Administratorhandbuch, Abschnitt `integrations`). Das Plugin bekommt sie als `context.profile` und `context.variant` (`DeviceProfile` und `ProfileVariant`, `None`, wenn nicht angegeben).

**`discovery_from_profile`.** Für Plugins, deren Gerät sich vollständig aus dem Profil ergibt, baut `discovery_from_profile(profile, variant, *, device_key, name=None, interval_seconds=10.0)` das `Discovery`: die Entitäten aller Punkte mit Entität, eine Lesegruppe `main` mit allen Entitätspunkten der Variante ohne `unsupported`, und die Schreibpunkte des Profils. Fähigkeiten (`capabilities`) setzt das Plugin selbst dazu (`dataclasses.replace`). Das Beispielplugin `example_device` zeigt das; es fällt **nicht** auf ein Standardprofil zurück: ohne Profil oder Variante meldet es ein Gerät ohne Lesegruppen, das nicht gelesen wird. Sein Leseintervall steht in der Einstellung `interval_seconds` (Vorgabe 10 s).

**Neu in 0.33.2: `ProfileDevice`.** Besteht ein Geräteplugin nur aus seinen Profilen, leitet es von `ProfileDevice` statt von `DeviceIntegration` ab und nennt nur noch, wie das Gerät angeschlossen wird (`wizard`). Die Basisklasse bringt `setup`, die Einstellung `interval_seconds` (1 bis 86400 Sekunden, Vorgabe 10) und `discover` mit; Schlüssel des Geräts ist die Kennung der Instanz. Ohne Profil oder Variante meldet sie ein Gerät ohne Lesegruppen.

```python
class MeinZaehler(ProfileDevice):
    wizard = Setup(
        Attachment(
            kinds=("serial", "tcp"),
            adapter="modbus_rtu",
            shared=True,
            tcp_modes=(MODBUS_TCP, RTU_OVER_TCP),
        ),
        ("connection", "address", "test", "name"),
    )
    settings_schema = Field(
        kind="object", fields={"interval_seconds": interval_field(minimum=5, default=30)}
    )
```

Andere Grenzen für das Leseintervall setzt ein eigenes `settings_schema` mit `interval_field(minimum=…, maximum=…, default=…)`; das Feld `interval_seconds` muss darin stehen. Wer mehr braucht, etwa eigene Lesegruppen, überschreibt `discover` und ändert das Ergebnis von `await super().discover()`. Die Texte `settings.interval_seconds.label` und `.help` sowie `mode.modbus_tcp` und `mode.rtu_over_tcp` stehen in den Sprachdateien des Plugins. Ein Plugin, das `ProfileDevice` nutzt, verlangt im Manifest `api: ">=0.33.2,<0.34"`.

**Neu in 0.33.2: das Modul `confluxius.plugin_api.learned`.** Es ist für Plugins mit `learns_devices` gedacht, die ein Gerät über HTTP fragen, was es ist. `Rediscovery` fragt beim Start, einmal am Tag, nach einem Ausfall und nach der Rückkehr des Geräts, wiederholt gescheiterte Versuche nach 10, 30 und 60 Sekunden und protokolliert jeden Fehlercode einmal je Ausfall. `write_with_deadline` begrenzt einen Schreibvorgang auf eine Frist, `json_document` und `check_write_status` beurteilen die Antwort des Geräts. Die Plugins `shelly` und `tasmota` zeigen die Verwendung.

**Lesepläne.** Aus Profil, Variante und `Discovery.read_groups` bildet die Plattform die wirksamen Gruppen: Punkte ohne Adresse in der Variante und Punkte in `unsupported` fallen weg, Hilfspunkte (Verweise) kommen dazu; eine danach leere Gruppe entfällt mit einer Logzeile. Hat eine Gruppe kein Intervall, gilt `scheduler.default_interval_seconds`. Ein Gerät ohne Lesegruppen oder ohne Variante wird nicht geplant; das bleibt der Weg für Plugins mit eigenem `run()`. Eine Instanz mit Fehlern im Profil bleibt `config_invalid` und wird nicht gelesen.

**Scheduler.** Je (Instanz, Gruppe) läuft eine Aufgabe im festen Raster auf der monotonen Uhr; die ersten Läufe sind um je 0,5 s versetzt. Ist ein Lauf beim nächsten Rasterpunkt noch nicht fertig, entfällt dieser Rasterpunkt (`skipped`); nie laufen zwei Läufe derselben Gruppe gleichzeitig. Ein Lauf liest die Anfragen des Plans nacheinander, jede in einer eigenen Transaktion mit der Priorität `SCHEDULED` (bei `ReadGroup.contiguous` alle in einer), und veröffentlicht jeden Punkt, sobald seine Verweise gelesen sind. Ein `CommunicationError` beendet den Lauf (gezählt in `errors`). Der nächste Lauf beginnt hinter der ausgefallenen Anfrage und liest danach die übrigen; so kommt auch an einer schlechten Leitung jede Anfrage an die Reihe, und eine, die nie gelingt, hält die anderen nicht auf. Nach einem vollständigen Lauf beginnt er wieder vorn, ebenso immer bei `ReadGroup.contiguous`. Ein Reader darf sich deshalb nicht auf eine feste Reihenfolge der Anfragen verlassen. Punkte mit `postprocess` gibt es nur nach einem vollständigen Lauf. Ausnahmen aus Plugin-Code (`reader.plan()`, `reader.read()`, `postprocess`) halten nie die anderen Aufgaben an. Kennzahlen je Aufgabe: `runs`, `skipped`, `errors`, `expected_offline_failures`, `postprocess_errors`, `last_duration`, `last_error`; den letzten Lauf mit Rohdaten und Zwischenwerten liefert der Diagnose-Endpunkt (Status-API, `GET /api/v1/devices/{uid}/diagnostics`).

### Probelesen beim Entwickeln eines Profils

`python -m confluxius --config DATEI --probe INSTANZ` liest die Instanz einmal und zeigt je Lesegruppe die Rohdaten, den Wert nach jeder Stufe der Aufbereitung und den Endwert samt Qualität als JSON, ohne den Dienst zu starten und ohne etwas zu speichern (Beschreibung und Exitcodes im Administratorhandbuch, Abschnitt „Verbindung testen“). Zusammen mit dem Simulator (`python -m confluxius.simulator tcp --values DATEI`) lässt sich ein Profil so Schritt für Schritt prüfen: Registerwerte in die Werte-Datei schreiben, Probelesen, Stufen ansehen. Ein Fehler im Profil erscheint als Exitcode 1 mit der Meldung auf der Fehlerausgabe; der Aufruf läuft über `probe_instance()`, dieselbe Funktion nutzen später API und Assistent.

### Lesevertrag

Ein Protokolladapter liefert generische Leseoperationen, ohne Herstellerwissen, indem er `ProtocolAdapter.reader(adapter)` überschreibt (Vorgabe `None`: der Adapter kann nichts nach Profil lesen). Der Rückgabewert ist ein `PointReader` (`confluxius.plugin_api`):

| Mitglied | Bedeutung |
| --- | --- |
| `addressing` | die Adressierungsart, die dieser Leser versteht (`register`) |
| `plan(addresses, options)` | gruppiert `PointAddress(point, address, width, decode_type)` zu `ReadRequest(key, points, data)`; `options` sind die `options` der Variante, `read_together` und `no_read_together` kommen als Optionen mit. `data` ist nur für den Leser bestimmt. Wirft `ValueError`, wenn die Optionen sich nicht einhalten lassen (`read_together_too_far`) |
| `await read(client, request)` | führt eine Anfrage mit dem Client der Transaktion aus und liefert je Punkt die Rohdaten (`Raw`: Register oder Bits als Tupel, Bytes, Text, `Decimal` oder `bool`). Ein Punkt, den das Gerät verweigert, fehlt im Ergebnis; ein `CommunicationError` beendet den Lauf, was vorher gelesen wurde, bleibt. Statt eines Ergebnisses darf `read` `ReadSplit(requests)` auslösen (siehe unten) |

**Anfrage aufteilen (`ReadSplit`).** Eine Transaktion ist auf `max_requests` Telegramme begrenzt (Vorgabe 8), eine Anfrage soll darum nie mehr Telegramme brauchen, als in eine Transaktion passen. Muss ein Leser eine Anfrage verkleinern (etwa weil das Gerät einen Block verweigert), liest er nicht selbst nach, sondern löst `ReadSplit(requests)` mit den Folgeanfragen aus (protokollfrei, in der Reihenfolge der Ausführung). Der Scheduler fängt das innerhalb der Transaktion, sodass sie nicht als gescheitert zählt und das Gerät nicht belastet, und führt jede Folgeanfrage in einer eigenen Transaktion aus; bei `ReadGroup.contiguous` laufen sie in derselben Transaktion weiter, und ist deren Budget (`contiguous_max_requests`, Vorgabe 64) aufgebraucht, bleiben die bis dahin gelesenen Punkte erhalten und der Rest fehlt (Lauf mit Fehler `transaction_limit`). Es gilt nur eine Ebene: löst eine Folgeanfrage wieder `ReadSplit` aus, endet der Lauf mit `reader_failed`. Das Budget einer zusammenhängenden Gruppe prüft die Plattform nicht beim Planen; wer `contiguous` nutzt, hält die Zahl der Anfragen samt möglicher Aufteilungen unter `contiguous_max_requests`.

Der Modbus-Leser (`integrations/modbus/reading.py`) bildet Blöcke je Tabelle, nach Adresse sortiert. Zwei Punkte kommen in einen Block, wenn die Lücke höchstens `max_gap` Register beträgt (Option der Variante, Vorgabe 8) und der Block höchstens 125 Register (bei `coil` und `discrete` 2000 Bit) umfasst. `no_read_together` trennt, `read_together` erzwingt einen Block. Antwortet das Gerät für einen Block mit mehreren Punkten mit einer Modbus-Ausnahme, löst der Leser `ReadSplit` mit einer Einzelanfrage je Punkt aus; die Punkte eines `read_together` bleiben dabei in einer gemeinsamen Anfrage. Der Scheduler liest die Anfragen je in einer eigenen Transaktion, und Punkte, die wieder scheitern, fehlen im Ergebnis (ein Block mit nur einem Punkt oder nur einem `read_together` liefert dann ein leeres Ergebnis). Lässt sich ein `read_together` nicht in einem Block erfüllen (zu weit auseinander oder über 125 Register), wirft `plan()` `ValueError("read_together_too_far")`; der Scheduler meldet die Aufgabe dann nicht an und schreibt `read <instanz>/<gruppe> not planned: ValueError` ins Log. Gemerkt wird nichts zwischen den Läufen.

### Schreibvertrag (seit 0.32.0)

Ein Protokolladapter, der Profile beschreiben kann, überschreibt `ProtocolAdapter.writer(adapter)` und liefert einen `PointWriter` (Vorgabe `None`: der Adapter schreibt nichts nach Profil).

| Mitglied | Bedeutung |
| --- | --- |
| `addressing` | die Adressierungsart, die dieser Schreiber versteht (`register`) |
| `await write(client, address, data)` | schreibt `data` (Registerwörter oder ein Bit) an `address` mit dem Client der Transaktion. `ValueError`, bevor etwas gesendet ist, wenn die Adresse die Daten nicht aufnehmen kann; `WriteRefused(code)`, wenn das Gerät sicher nicht danach gehandelt hat; jeder andere Fehler lässt den Ausgang unbekannt |

Der Modbus-Schreiber (`integrations/modbus/writing.py`) nimmt Funktion 06 für ein Register, 16 für mehrere und 05 für ein Bit und schreibt genau die Breite des Punkts, nie mehr. Die Ausnahmeantworten 01, 02 und 03 des Geräts werden zu `WriteRefused` mit `device_rejected_function`, `_address` und `_value`; 04, eine Zeitüberschreitung oder ein falsches Echo lassen den Ausgang unbekannt. Der Aufrufer des Schreibers (der Profilschreiber der Plattform) wandelt Wert und Schreibpunkt vorher in Rohdaten um, prüft Grenzen, Schritt und `values`, liest vorher und nachher den Rücklesepunkt in **derselben** Transaktion mit `Priority.CONTROL` und schreibt nichts, wenn der Wert schon im Gerät steht (`WriteResult.unchanged`).

## Prüfsummen und Rahmung

Seit API 0.6.0 liefert `confluxius.plugin_api` die Bausteine, die viele Geräteprotokolle brauchen, damit kein Plugin sie selbst schreibt:

| Name | Zweck |
| --- | --- |
| `Crc16(poly, init, reflect_in, reflect_out, xor_out)` | tabellengesteuerte 16-Bit-CRC; `compute(data)` liefert die Prüfsumme als Zahl |
| `CRC16_MODBUS`, `CRC16_XMODEM`, `CRC16_X25`, `CRC16_KERMIT` | fertige Varianten; Prüfwerte für `b"123456789"`: `0x4B37`, `0x31C3`, `0x906E`, `0x2189` |
| `sum8(data)` | Summe aller Bytes modulo 256 |
| `to_hex_text(data)` / `from_hex_text(text)` | Bytes als Hex-Text in Großbuchstaben und zurück; `from_hex_text` nimmt nur `[0-9A-Fa-f]` in gerader Länge, ohne Leerraum, sonst `ValueError` |
| `from_bcd(data)` | gepackte BCD-Zahl, höchstwertiges Byte zuerst; eine Ziffer über 9 ist ein `ValueError` |
| `await read_until(link, terminator, *, limit)` | liest mit `link.receive_some()`, bis der Puffer auf `terminator` endet; Bytes nach dem Abschluss sind `frame_error`, mehr als `limit` Bytes ohne Abschluss `response_too_large`, eine Zeitüberschreitung des Links wird unverändert weitergegeben |

Die CRC-Bytes eines Telegramms setzt das Plugin selbst in der Reihenfolge seines Protokolls an (Modbus: niedriges Byte zuerst, `compute(data).to_bytes(2, "little")`).

## Übersetzungen und Namensräume

Alle Texte, die ein Benutzer sieht, sind Übersetzungsschlüssel. Das Plugin liefert die Texte in `locales/<sprache>.json` als flache Zuordnung Schlüssel zu Text:

```json
{
  "name": "Beispielgerät",
  "description": "Ein Geräteplugin, das seine Gerätebeschreibung aus einem Profil bezieht.",
  "settings.serial.label": "Seriennummer",
  "entity.ac_power": "AC-Leistung"
}
```

Die Plattform lädt jede Datei unter dem Namensraum `plugin.<id>.`; der Schlüssel `entity.ac_power` des Plugins `example_device` heißt in der Plattform `plugin.example_device.entity.ac_power`. Im Plugin und im Profil steht immer der kurze Schlüssel. Das gilt für:

- den Anzeigenamen und die Beschreibung (`name_key`, `description_key`, Vorgaben `name` und `description`),
- `label_key` und `help_key` aller Felder und die `title_key` der Formularschritte,
- die Namen der Entitäten: `EntityDescription.name` und das Feld `name` im Profil sind Schlüssel im Namensraum des Plugins.

**Texte für Auswahlwerte.** Ein Punkt, der einen Code liefert (etwa die Betriebsart `battery` aus einer `map`-Stufe), wird in der Oberfläche mit einem Text angezeigt, wenn das Plugin einen liefert:

- `value.<punkt>.<code>`: Text für einen Code eines Punkts, z. B. `"value.mode.battery": "Batterie"`.
- `value.<code>`: Text für einen Code, der im ganzen Plugin dasselbe heißt, z. B. `"value.fault": "Störung"`. Der Text des Punkts geht vor.

Gespeichert, exportiert (MQTT, InfluxDB) und in Automationen verglichen wird immer der Code; der Text ist nur Anzeige. Ohne Text erscheint der Code. Die Texte gibt es seit confluxius 0.4.1 ohne neue API-Version: Es sind nur Einträge der Sprachdatei, und eine ältere Plattform übergeht sie. Die Entitäts-API liefert die Texte je Entität im Feld `value_texts` (Code → Text in der Sprache der Anfrage). Für die mitgelieferten Plugins verlangt `tests/unit/test_value_texts.py` einen deutschen und englischen Text für jeden Code einer `map`, der wie ein Code aussieht (`[a-z][a-z0-9_]*`); Modellnamen und andere Werte sind ausgenommen.

Fehlt ein Text in der Sprache des Benutzers, gilt die englische Fassung; fehlt auch sie, erscheint der Schlüssel. Logs bleiben immer englisch und unübersetzt. `en.json` ist Pflicht und muss alle Schlüssel enthalten; weitere Sprachen sind zusätzliche Dateien ohne Änderung am Programm. Platzhalter wie `{field}` werden mit den Parametern der Meldung gefüllt.

## Vertragstest-Kit

Das Kit prüft ein Plugin-Verzeichnis ohne Hardware und ohne laufende Plattform. Es ist Teil der Plattform (`confluxius.plugins.contract`) und lässt sich aus eigenen Tests aufrufen:

```python
from pathlib import Path

from confluxius.plugins.contract import check_plugin, errors

PLUGIN = Path(__file__).resolve().parents[1] / "my_plugin"


def test_plugin_fulfils_contract():
    assert errors(check_plugin(PLUGIN)) == []
```

`check_plugin(directory)` liefert eine Liste von `Finding(severity, code, detail)`. Die Schwere ist `error` oder `hint`; `errors(findings)` filtert die Fehler. Die Einzelheiten sind englisch, nennen Dateien, Schlüssel oder Punkte und enthalten nie einen Einstellungswert. Die Reihenfolge ist je Prüfung und innerhalb einer Prüfung fest.

| Code | Schwere | Prüft |
| --- | --- | --- |
| `manifest` | Fehler | Manifest unlesbar oder ungültig; Plugin verlangt eine API-Version, die die Plattform nicht bietet (`api_incompatible`) |
| `forbidden_import` | Fehler | eine `.py`-Datei importiert etwas außerhalb von Standardbibliothek, `confluxius.plugin_api`, dem eigenen Paket und den Paketen aus `requires` (für das eigene Unterpaket `confluxius.integrations.<id>` siehe „Erlaubte Importe“; jedes andere `confluxius.integrations.<id>` wird gemeldet); auch eine Datei, die sich nicht lesen oder zerlegen lässt, wird gemeldet |
| `forbidden_exit` | Fehler | eine `.py`-Datei ruft `sys.exit`, `os._exit`, `exit` oder `quit` auf oder löst `SystemExit` aus (Zeile und Name stehen im Befund) |
| `load` | Fehler | Import der Einstiegsklasse gescheitert (`entry_failed`) oder falsche Art (`wrong_kind`) |
| `device_runs_own_task` | Fehler | eine Geräteintegration überschreibt `run()`, ohne `learns_devices = True` zu setzen |
| `missing_translation` | Fehler | `locales/en.json` fehlt, ist unlesbar oder enthält einen Schlüssel nicht, den Manifest, Schema, Formular oder Profile verwenden |
| `missing_language` | Hinweis | `locales/de.json` fehlt |
| `incomplete_language` | Hinweis | eine weitere Sprachdatei ist unlesbar oder enthält nicht alle Schlüssel von `en.json` |
| `platforms` | Hinweis | das Manifest nennt nicht alle fünf Plattformen |
| `display_defaults` | Fehler | `display_defaults` nennt für die Entitäten eines Profils einen unbekannten Punkt, einen doppelten oder leeren Eintrag oder mehr als 5 Einträge |
| `form` | Fehler | das Formular nennt ein unbekanntes Feld, ein Feld in mehreren Schritten oder lässt ein Feld aus |
| `profile` | Fehler | ein Profil ist ungültig, auch strukturell fehlerhafte Prüffälle (Ungeprüfte Profile werden dazu geladen) |
| `test_case_failed` | Fehler | ein Prüffall liefert nicht den erwarteten Wert (Erwartung und Ergebnis stehen im Befund) |
| `not_reversible` | Fehler | der Prüffall eines Schreibpunkts kommt über die Rückwärtskette nicht auf die Rohdaten zurück |
| `variant_missing_entity` | Fehler | eine Anschlussvariante hat eine Entität weder als Adresse noch als `unsupported` |
| `write_state_text_missing` | Fehler | für einen erlaubten Zustand eines Schreibpunkts (`write.values`, sonst jeder Wert von `minimum` bis `maximum`, wenn `step` 1 ist und es höchstens 32 sind) fehlt in `en.json` oder `de.json` der Text `value.<punkt>.<code>` (oder `value.<code>`) |
| `read_together_too_far` | Fehler | der Leser der Variante (die mitgelieferten Protokoll-Plugins liefern sie, wie die Plattform sie lädt) kann die Punkte der Variante nicht planen, etwa weil ein `read_together` nicht in einen Block passt; ohne Leser für die Adressierung der Variante entfällt die Prüfung |

Was das Kit absichtlich nicht meldet:

- Umgebungsprobleme (`platform_unsupported`, `python_incompatible`, `adapter_missing`, `dependency_missing`, `dependency_conflict`). Sie beschreiben den Rechner, auf dem der Test läuft, nicht das Plugin. Die Plattformdeklaration prüft stattdessen der Hinweis `platforms`.
- Die Verbindung zu einem Gerät: das Kit liest nichts. Die Prüffälle der Profile laufen dagegen durch die Kette (siehe „Prüffälle“).

Die Beispielplugins werden von `tests/contract/test_example_plugins_contract.py` mit demselben Aufruf geprüft.

## API-Version und Stabilität

`confluxius.plugin_api.API_VERSION` ist **0.33.4** (in 0.33.4 kamen `PluginContext.remembered` und `remember` und die Einheit `Ah`; in 0.33.3 kamen die Anschlussart `bluetooth` mit `Recognized` und `Setup.recognize`, `BluetoothLink` und die Codes `device_not_found` und `connect_failed`; in 0.33.2 kamen `ProfileDevice`, `interval_field`, `MODBUS_TCP`, `RTU_OVER_TCP` und das Modul `confluxius.plugin_api.learned` hinzu; in 0.33.1 entfielen die Windows-Kennungen, siehe oben; in 0.33.0 neu sind `Connection.datagrams()` mit dem Typ `Datagrams` und dem Code `not_multicast`, die Anschlussart `multicast` mit `Multicast`, `Heard`, `Attachment.multicast` und `Setup.identify`, dazu `Connection.address` und `Throttle`; in 0.32.0 kamen `PointWriter`, `ProtocolAdapter.writer`, `WriteResult.unchanged`, `WritePoint.values` und `Connection.transaction(respect_health=...)`; in 0.31.0 kam das Manifestfeld `category`; die Texte für Auswahlwerte aus confluxius 0.4.1 sind nur Einträge der Sprachdateien und brauchen keine neue Version; in 0.30.0 kam der Zustand der Broker-Verbindung; in 0.29.0 kam die Messgrößenklasse `power_factor`; in 0.28.0 kamen die Einheiten `VA` und `var`; in 0.27.0 kam `setup.min_pause_seconds` einer Variante; in 0.26.0 kam die Anschlussart `tcp` mit `TcpMode`; in 0.25.0 kam der Einrichtungsschritt `profile`; in 0.24.0 kamen die Ausgänge auf der Schreibseite mit `OutputKind`, `OutputAction` und den Feldern `output`, `kind` und `action` an `WritePoint`, Knöpfe sind keine Messwerte mehr, `is_exported` ist für sie `False`; in 0.23.0 kamen die Anschlussart `server`, `ExportIntegration.check_target` und `TARGET_PROBLEMS`; in 0.22.0 kamen `PluginContext.history_feed` mit den Typen `HistoryFeed`, `HistoryBatch`, `HistoryRow`, `HistoryBacklog` und `HistoryGap` und das Manifestfeld `reads_history`; in 0.21.0 kam `Field.option_keys`, Texte für die Einträge einer Auswahlliste; in 0.20.0 kamen die Anschlussart `broker` und `Form.hidden`; in 0.19.0 kam `PluginContext.is_exported`, und die Zahl von `wait_registry_change` zählt auch Änderungen der Auswahl eines Exportziels; in 0.18.0 kamen `PluginContext.watch_sources` mit `SourceWatch` und `SourceValue`, `PluginContext.check_entity`, `Flag.SUBSTITUTED`, `reads_values` im Manifest und das Modul `confluxius.plugin_api.formula`; in 0.17.0 kam `PluginContext.location` mit dem Typ `SiteLocation`; seit 0.16.0 gibt es die optionale Methode `Plugin.display_defaults`; seit 0.15.0 gibt es `Setup`, `Attachment`, `Preset`, `check_setup` und das Klassenattribut `Plugin.wizard`; seit 0.14.0 gibt es `PluginContext.publish_series`, `PluginContext.read_series` und `SeriesResult`; seit 0.13.0 gibt es `Verification.DEVICE_REPORTED`; seit 0.12.0 gibt es `DeviceIntegration.write`, `WriteResult`, `WriteRefused` und `writes`; ein Plugin aus 0.11 braucht nur den neuen Versionsbereich im Manifest); frühere Stände waren 0.11.1 (neu nur die optionale Methode `BrokerProtocol.release`), 0.11.0, 0.10.0, 0.9.0, 0.8.0, 0.7.0, 0.6.0, 0.5.0, 0.4.0, 0.3.0 und 0.2.0. Neu in 0.11.0 sind `PluginContext.describe_entities()` mit den Typen `EntityInfo` und `DeviceInfo`, `PluginContext.wait_registry_change()`, `Connection.status_online` und `Connection.status_offline`; alles kam nur hinzu, ein Plugin aus 0.10 braucht also nur den neuen Versionsbereich im Manifest. Neu in 0.10.0 sind `PluginContext.snapshot_states()`, die Felder `unit`, `integration` und `device_key` an `StateView`, `Plugin.counters()`, `Connection.status_topic` und `Connection.wait_connected()`, das Feld `will` an `BrokerSettings` und das Modul `confluxius.plugin_api.export`; alles kam nur hinzu, ein Plugin aus 0.9 braucht also nur den neuen Versionsbereich im Manifest. Neu in 0.9.0 sind die Firmware-Grenzen je Punkt (`firmware: {from, to}` an einem Punkt), der Abschnitt `identify` im Profil mit dem Typ `ProfileIdentify` und die Codes `identify_point_not_helper`, `identify_point_not_addressed`, `pattern_invalid` und `firmware_invalid`; alles kam nur hinzu, ein Plugin aus 0.8 braucht also nur den neuen Versionsbereich im Manifest. Neu in 0.8.0 sind `PluginContext.use_profile()` und die Codes `auth_required` und `auth_failed`; alles kam nur hinzu, ein Plugin aus 0.7 braucht also nur den neuen Versionsbereich im Manifest. Neu in 0.7.0 sind `PluginContext.evaluate()`, der Typ `PointResult` und die optionale Methode `Plugin.describe()`, dazu das Klassenattribut `learns_devices` für Geräteintegrationen, die ihr Gerät erst aus empfangenen Daten kennen. Außerdem ist `read_until` strenger geworden: `limit` gilt genau (ein Teil von genau `limit` Bytes wird angenommen, ein längerer ist `response_too_large`, auch wenn der Abschluss im selben Block eintrifft), und ein leerer `terminator` ist ein `ValueError`. Alles andere kam nur hinzu, ein Plugin aus 0.6 braucht also nur den neuen Versionsbereich im Manifest; nur wer `read_until` mit knappem `limit` oder leerem Abschluss aufruft, prüft seinen Aufruf. Neu in 0.6.0 sind die Bibliothek für Prüfsummen und Rahmung (`CRC16_MODBUS`, `CRC16_XMODEM`, `CRC16_X25`, `CRC16_KERMIT`, `Crc16`, `sum8`, `to_hex_text`, `from_hex_text`, `from_bcd`, `read_until`), der Lesevertrag (`PointReader`, `PointAddress`, `ReadRequest`, `ReadSplit`, `Raw`, `ProtocolAdapter.reader()`), `PluginContext.profile` und `PluginContext.variant` sowie `discovery_from_profile()`. Ein Plugin aus 0.5 braucht den neuen Versionsbereich im Manifest; nur Profile müssen angepasst werden: jede Variante braucht das Feld `addressing`, und der Inhalt der Stufen wird nun streng geprüft (siehe „Strenge Prüfung der Stufen“ unter „Stufen der Wertaufbereitung“). Neu in 0.5.0 sind `Connection.subscribe()` und `Connection.publish()`, die Typen `Message`, `Subscription`, `BrokerSettings`, `BrokerProtocol` und die Ereignisse `Connected`, `Refused`, `Delivered`, `Acknowledged`, `Pong` und `Skipped`, die nicht abstrakte Methode `ProtocolAdapter.broker()`, die Codes `not_a_broker` und `subscription_refused` sowie Tupel in `visible_when`; alles kam nur hinzu, ein Plugin aus 0.4 braucht also nur den neuen Versionsbereich im Manifest. Neu in 0.4.0 sind `Link.receive_some()`, `Link.reset()`, `Link.peer`, `Link.credentials` und `Link.memo`, die Typen `Credentials` und `HttpResponse` sowie die Codes `connection_closed` und `response_too_large`; die `Link`-Methoden kamen nur hinzu, ein Plugin aus 0.3 braucht also nur den neuen Versionsbereich im Manifest. Neu in 0.3.0 waren `Priority`, `CommunicationError`, `Link`, `Stream` und `Connection`, die Methode `PluginContext.connection()` und die abstrakte Methode `ProtocolAdapter.client`; ein Protokolladapter aus 0.2 läuft darum nicht unverändert weiter. Alle mitgelieferten Manifeste verlangen `">=0.33,<0.34"`. Das Manifest gibt einen Bereich an, und die Plattform lehnt ein Plugin ab, dessen Bereich ihre Version nicht enthält. Solange die Hauptversion 0 ist, kann sich die API noch ändern; Plugins geben deshalb eine enge Obergrenze an (`">=0.12,<0.13"`).

Die Version **1.0.0** wird freigegeben, wenn ein verifiziertes Profil gegen reale Hardware läuft, spätestens vor der Installation fremder Plugins. Bis dahin kann sich die API noch ändern. Ab 1.0.0 gilt:

- Eine Änderung, die bestehende Plugins brechen kann, erhöht die Hauptversion.
- Erweiterungen sind Ergänzungen und erhöhen die Nebenversion; ein Plugin mit `">=1.0,<2"` läuft weiter.
- Plugins mit dem Bereich `">=1,<2"` laufen daher über alle Nebenversionen von 1.x.

## Binäre Abhängigkeiten

Alle Plugins teilen sich eine Python-Umgebung. Zwei Plugins mit unvereinbaren Paketversionen können nicht zusammen laufen; die Plattform meldet den Konflikt (`dependency_conflict`). Die Plattform selbst hat als Laufzeitabhängigkeiten nur `packaging`, `PyYAML`, Starlette und uvicorn. Starlette und uvicorn bringen weitere reine Python-Pakete in die gemeinsame Umgebung: `anyio`, `h11`, `idna`, `typing_extensions` und `click`. Starlette und uvicorn gehören zur Status-API und sind ein internes Detail, das sich ändern kann: Plugins dürfen sich nicht darauf verlassen. Die Importregeln der Plattform (`tests/unit/test_import_rules.py`) beschränken Integrationscode, der zur Plattform gehört (`src/confluxius/integrations`), auf die Plugin-API (`confluxius.plugin_api`) und verbieten ihm `sqlite3`; Starlette und uvicorn darf nur die Web-Schicht der Plattform importieren. Für Plugins von Dritten prüft die Plattform keine Importe; sie sollten sich auf `confluxius.plugin_api` beschränken.

Ein Plugin mit **binären** Abhängigkeiten (Pakete mit kompiliertem Code) muss nachweisen, dass sie für alle unterstützten Plattformen als Wheel verfügbar sind. Geprüft wird gegen `piwheels.org/simple` und PyPI:

- **ARMv7** (32-Bit, Pi 2 Rev 1.1): Wheel von piwheels, Kennung `linux-armv7`;
- **aarch64** (64-Bit, Pi 4): Wheel von PyPI, Kennung `linux-aarch64`;
- **x86_64** (Linux-PC, Docker): Wheel von PyPI, Kennung `linux-x86_64`.

Gibt es für eine Plattform kein Wheel, lässt man sie unter `platforms` weg; das Plugin wird dort mit `platform_unsupported` abgelehnt, statt beim Import zu scheitern. Rechenintensiven Code (der wegen der GIL die Ereignisschleife belastet) kennzeichnet man mit `cpu_intensive: true`.

## Einrichtung im Assistenten (neu in 0.15.0)

Ein Plugin sagt dem Geräteassistenten der Weboberfläche in einer Deklaration, wie es eingerichtet wird. Der Core liefert die Schritte (Anschluss wählen, Adresse eintragen, Mitlesen, Test, Name und Rollen), das Plugin nur die Reihenfolge und seine eigenen Felder. Die Deklaration ist das Klassenattribut `wizard` (`setup` heißt schon die Methode des Plugins):

```python
from confluxius.plugin_api import Attachment, Form, FormStep, Setup

class MeinGeraet(DeviceIntegration):
    form = Form(steps=(FormStep(key="main", title_key="form.main.title", fields=("interval_seconds",)),))
    wizard = Setup(
        Attachment(kinds=("network",), default_port=80, tls="optional", auth=True),
        ("connection", "form:main", "test", "name"),
    )
```

**Anschlussarten** (`Attachment.kinds`, bei mehreren fragt der Assistent zuerst, welche gemeint ist): `none` (kein Anschluss, etwa ein Dienst), `serial_stream` (ein Gerät, das von selbst sendet, etwa ein Lesekopf), `serial` (ein Bus mit Adresse, mit `adapter`, `defaults` für die Leitung und `shared=True` bei mehreren Geräten), `tcp` (Modbus über das Netzwerk mit `tcp_modes`, neu in 0.26.0), `multicast` (Pakete einer festen Multicast-Gruppe empfangen, `multicast=Multicast(group, port)`, neu in 0.33.0, siehe „Empfang im Heimnetz (Multicast)“), `bluetooth` (Geräte an einem Bluetooth-Funkmodul, steht allein und braucht `adapter`, neu in 0.33.3, siehe „Geräte über Bluetooth“), `network` (HTTP-Gerät mit Adresse und Port, `default_port`, `tls` als `off`/`optional`/`required`, `auth=True`, wenn das Gerät Benutzer und Passwort kennen kann). **Voreinstellungen** (`presets`, nur bei `network`) sind Gegenstellen, die das Plugin selbst festlegt (aWATTar: Deutschland/Österreich und Schweiz mit eigenen Hosts); der Benutzer wählt nur aus der Liste und tippt nie einen Host. Bei genau einer Voreinstellung entfällt die Frage.

**Exportziele an einem Broker (neu in 0.20.0).** Die Anschlussart `broker` gilt nur für Exportplugins und steht allein: `Attachment(kinds=("broker",), adapter="mqtt", default_port=1883, auth=True)`, ohne Voreinstellungen. `adapter` ist Pflicht (der Name des Protokolladapters), die `form` braucht ein Feld `base_topic` in einem ihrer Schritte, und `steps` enthält `connection`. Die Plattform legt für jedes Ziel eine eigene Broker-Verbindung an, setzt Adapter und Status-Thema (`<base_topic>/status`, mit der Vorgabe des Felds, wenn nichts eingetragen ist) und prüft auf Wunsch die Anmeldung; das Plugin muss dafür nichts tun. Solche Plugins stehen in `GET /api/v1/setup/plugins?kind=export`, nicht im Geräteassistenten. `base_topic` lässt sich nach dem Anlegen nicht ändern, ebenso `include` und `exclude`, wenn das Plugin Felder dieses Namens hat (für ein Ziel mit ihnen verlangt die API, dass sie fehlen).

**Exportziele an einem HTTP-Server (neu in 0.23.0).** Die Anschlussart `server` gilt nur für Exportplugins und steht allein: `Attachment(kinds=("server",), adapter="http", default_port=8086)`, mit `adapter` und `default_port`, ohne Voreinstellungen, `auth` und `tls` (Zugangsdaten gehören in die Einstellungen des Plugins, Geheimnisse mit `secret=True`; TLS gibt es nur über die YAML-Datei). `steps` enthält `connection`. Das Plugin **muss** `check_target` ersetzen, sonst bietet der Assistent es nicht an:

```python
@classmethod
async def check_target(cls, settings: Mapping[str, Any], connection: Connection) -> str | None:
    ...  # None: in Ordnung, sonst ein Wert aus TARGET_PROBLEMS
```

`settings` sind geprüft und haben ihre Vorgaben, Geheimnisse kommen als `Secret`; Felder, die wegen `visible_when` nicht gelten, fehlen. `connection` führt zu der eingetippten Adresse (die Plattform hat sie vorher geprüft) und wird danach geschlossen. `TARGET_PROBLEMS` sind `unreachable`, `auth_required`, `auth_failed`, `not_allowed`, `unknown_target` und `not_recognized`. **Der Test darf keine Werte schreiben**, kein Text des Servers darf ihn verlassen (nicht im Ergebnis, im Protokoll oder in einer Ausnahme), und er behauptet nur, was die Antwort hergibt: Kann ein fremder Dienst dasselbe antworten, ist das Ergebnis `not_recognized`. Das InfluxDB-Plugin sendet dafür eine leere Schreibanfrage und glaubt einer Antwort nur mit einem Kopf `X-Influxdb-…`.

**Schritte** (`Setup.steps`): `profile` (nur bei mindestens zwei Profilen, vor `connection`; neu in 0.25.0), `connection`, `detect` (nur bei `serial_stream`, `multicast` und `bluetooth`; bei `multicast` mit `identify`, bei `bluetooth` mit `recognize`), `address` (nur bei `serial` und `tcp`), `test`, `name` und `form:<schlüssel>` für einen Schritt der eigenen `form`. `summary` hängt der Core an. `name` und `test` kommen nach `connection`; `connection` darf nur bei `none` oder genau einer Voreinstellung fehlen.

`check_setup(setup, form, kind)` prüft die Deklaration; das Testkit ruft es auf (Befund `setup`). **Adressen und Passwörter** übernimmt der Core: Eine getippte Netzwerkadresse muss im Heimnetz liegen (sonst lehnt der Assistent sie ab), die Voreinstellungen dagegen nicht; ein Passwort legt der Core in `secrets.yaml` ab, das Plugin bekommt es wie jedes Geheimnis über die Ressource. Das Plugin muss dafür nichts tun.

**Eine fehlerhafte Deklaration stört die Plattform nicht:** Das Plugin erscheint nur nicht im Assistenten, der Grund steht einmal im Log. Ein Plugin ohne `wizard` bleibt wie bisher in YAML und Konfigurationsversion nutzbar.

## Anzeige in der Geräteliste (neu in 0.16.0)

Die Zeile eines Geräts in der Geräteliste zeigt mehrere Werte. Ein Plugin schlägt sie mit der optionalen Methode `display_defaults(entities)` vor; der Anwender ändert die Auswahl je Gerät im Bearbeiten-Dialog, sie steht dann in der Konfiguration unter `devices.<Gerät>.display`.

- `entities` sind die `EntityDescription` des Geräts. Die Rückgabe ist ein Tupel von **Anzeigeeinträgen** in der Reihenfolge der Zeile, **höchstens 5**. Ein Eintrag ist ein Punktname (`point`) einer Entität oder `sum:power`, die Summe der Leistungen aller Entitäten des Geräts mit Einheit `W` oder `kW` (in W); die Summe erscheint nur, wenn mindestens zwei Entitäten beitragen und alle Beiträge `valid` sind.
- Der Standard ist `()`: keine Voreinstellung. Die Plattform zeigt dann den Wert der ersten Entität mit Einheit `W` oder `kW`, sonst der ersten mit `Wh` oder `kWh`. Ein Zähler oder Wechselrichter braucht die Methode darum meist nicht.
- Nennt die Rückgabe einen Punkt, den das Gerät nicht liefert, überspringt die Plattform ihn; das Testkit meldet das als Befund `display_defaults`.
- Eine Position ohne Kalibrierung ist kein Wert: Nennen Sie einen Positionspunkt nur, wenn die Entität existiert.

Beispiel für ein Gerät mit Shelly-ähnlichen Kanälen (Zustand und Leistung je Kanal; bei mehreren messenden Kanälen die Summe statt der Einzelleistungen):

```python
def display_defaults(self, entities):
    points = {e.point for e in entities}
    states = [f"relay_{n}" for n in range(4) if f"relay_{n}" in points]
    powers = [f"power_{n}" for n in range(4) if f"power_{n}" in points]
    if len(powers) >= 2:
        return (*states, "sum:power")[:5]
    return (*states, *powers)[:5]
```

## Dienst mit Gerät (neu in 0.17.0)

Ein Dienst (`ServiceIntegration`) liefert von sich aus Reihen mit Werten für die Zukunft. Soll er zugleich als Gerät in der Geräteliste erscheinen (das mitgelieferte `openweathermap` zeigt sich als Gerät „Wetter“), meldet er zusätzlich ein Gerät an und veröffentlicht den **Wert von jetzt** aus seiner Reihe. Das Muster:

- **Gerät in `setup()` anmelden.** `context.register_device(Discovery(...))` gehört in `setup()`, nicht erst nach dem ersten Abruf: Das Gerät steht dann auch da, wenn der erste Abruf scheitert, seine Werte warten. Jede Entität braucht einen Namen im Katalog der Plattform und eine Einheit, die der Katalog kennt (neu eingetragen wurde `m/s`).
- **Wert von jetzt veröffentlichen.** Die Reihe (`publish_series`) bleibt die Quelle; daraus bestimmt der Dienst den Abschnitt, der jetzt gilt (`start <= jetzt < start + Auflösung`; fehlt er, weil die Liste des Dienstes erst mit dem nächsten Abschnitt beginnt, wie bei OpenWeatherMap, der früheste Abschnitt, der höchstens eine Auflösung voraus beginnt), und veröffentlicht dessen Wert mit `context.publish(device_key, point, value, measured_at=jetzt)`. Das geschieht nach jedem Abruf und **zusätzlich an jeder Rastergrenze** der Reihe (beim Wetter alle 3 Stunden UTC): Die Schleife schläft bis zum nächsten Abruf oder bis zur nächsten Rastergrenze, je nachdem, was früher kommt, sonst bliebe der Wert bis zum nächsten Abruf stehen. Gespeichert wird die letzte vollständig gute Vorhersage, ein fehlgeschlagener Abruf ändert sie nicht.
- **Rechtzeitig verstummen.** Ein Dienst, der nichts Frisches mehr hat, veröffentlicht nicht weiter: beim Wetter, sobald der letzte gute Abruf `2 x Abrufintervall` alt ist oder kein Abschnitt mehr den Jetzt-Zeitpunkt enthält. Die Plattform lässt die Werte dann von selbst verfallen, wenn die Anmeldung `push_interval_seconds` trägt (beim Wetter ein Rasterschritt plus 10 Minuten); ein alter Wert steht so nie als aktuell da.
- **Ende der Schleife.** Wirft `publish` einen `PluginError` (die Instanz wird beendet), bricht die Schleife ab; ein Abruffehler dagegen wird gezählt und später wiederholt.
- **Anzeige.** `display_defaults()` nennt den Wert, den die Zeile zeigt (beim Wetter die Temperatur); die übrigen Entitäten kann der Anwender im Bearbeiten-Dialog wählen.

**Zweites Beispiel: aWATTar.** `awattar` (Strompreise) folgt demselben Muster mit kleinen Unterschieden: Die Reihe hat die Auflösung 1 Stunde, das Gerät „Strompreis“ meldet *jetzt*, *nächste Stunde*, *Niedrigster* und *Höchster Preis* (`measurement_class="price"`, Einheit `ct/kWh`); ein Eintrag der Antwort ohne Zahl wird ausgelassen, für eine fehlende Stunde gibt es keinen Wert. Die Wiederholung nach einem Fehler und die zusätzlichen Abrufe in einem Zeitfenster (die Preise des nächsten Tages erscheinen gegen 14 Uhr) liegen in einer reinen Funktion (`next_fetch_wait`), die ohne Uhr testbar ist; mit zwei Voreinstellungen (Deutschland, Österreich) fragt der Assistent zusätzlich nach dem Land (Schritt `connection`); die Fälligkeit läuft auf `context.monotonic()`, die Ortszeit nur zur Wahl des Fensters.

**Einrichtung im Assistenten.** Ein Dienst mit einem festen Gegenüber braucht keine Verbindungsfrage: `Setup(Attachment(kinds=("network",), adapter="http", tls="required", presets=(Preset(...),)), ("form:main", "test", "name"))` mit **einer** Voreinstellung (Host, Port, `tls`). Der Assistent übernimmt sie ohne Frage und zeigt gleich das Formular. Der Schritt `test` ist die Sonde des Core: Sie startet die Instanz in einer Wegwerf-Plattform und liest dabei `describe()`. Für einen Dienst entscheidet **allein `describe()`**: `fetched: true` heißt „Schlüssel und Ort funktionieren“ (der Dienst setzt es gleich nach der ersten guten Antwort, vor dem Veröffentlichen), ein Eintrag `last_error` mit einem Code (nie der Schlüssel, nur der Code) heißt „gescheitert“ und beendet die Probe sofort. Die Codes `unauthorized`, `location_not_found`, `location_required`, `appid_required`, `location_invalid` (der Dienst nimmt den Ort nicht an) und `rate_limited` (zu viele Anfragen) haben Texte in der Oberfläche; jeder andere Code eines Dienstes (auch `invalid_response`) erscheint als „Dienst nicht erreichbar“ (`service_unavailable`). Der Test kostet eine echte Anfrage, `Plugin.check` ruft der Core dabei nicht auf.

**Geheimnisse.** Eine Einstellung mit `secret=True` im Schema (beim Wetter `appid`) legt der Assistent beim Anlegen in der Geheimnisdatei ab, unter dem Namen `<Instanzkennung>_<Feld>`, und schreibt in die Konfiguration nur den Verweis `{"$secret": name}`; das Plugin bekommt den echten Wert. Schlägt das Anlegen fehl oder wird die Instanz entfernt, räumt die Plattform die Zeile wieder weg. Ohne Geheimnisspeicher lehnt das Anlegen mit `secret_store_unavailable` (503) ab, nie wird ein Geheimnis im Klartext in die Konfiguration geschrieben.

## Werte beobachten (neu in 0.18.0)

Ein Plugin, das aus Werten **anderer** Geräte eigene Werte bildet (das mitgelieferte `computed`), braucht `reads_values: true` im Manifest. Nach `register_device` nennt es für jedes eigene Ziel (Entity-UID) die Quellen:

```python
watch = context.watch_sources({ziel_uid: [quelle_a, quelle_b]})
while True:
    await watch.changed()          # der erste Aufruf kehrt sofort zurück
    a = watch.read(quelle_a)       # SourceValue(value, measured_at, unit) oder None
```

- `substituted` ist wahr, wenn die Zahl selbst ein unvollständiges Ergebnis ist (Kennzeichen `substituted` an der Quelle); geben Sie das an Ihrem Ergebnis weiter.
- `value` ist nur gesetzt, solange die Quelle eine gültige Zahl ist; veraltete, unplausible, nicht verfügbare und nach einem Neustart wiederhergestellte Werte sowie Texte liefern `None`. `read` gibt `None` für eine unbekannte, deaktivierte oder verwaiste Entität. Gelesen werden darf nur, was deklariert ist (`not_allowed`).
- `changed()` kehrt zurück, wenn sich eine deklarierte Quelle, der Bestand der Entitäten oder eine Deklaration irgendeiner Instanz geändert hat. Was ohne Pause veröffentlicht wird, sieht ein einziger Durchlauf. Ein Durchlauf kann auch ohne Änderung der eigenen Quellen kommen; veröffentliche deshalb nur, was sich geändert hat (sonst weckt eine Kette sich selbst).
- `watch.origins(ziel_uid)` nennt die ursprünglichen Quellen eines Ziels (über andere Ziele hinweg) mit ihrem `value_behavior`.
- `watch.cyclic(ziel_uid)` sagt, ob ein Ziel über die Deklarationen aller Instanzen aus sich selbst berechnet würde.
- Endet die Instanz, werden ihre Ziele `unavailable`.
- Formeln: `confluxius.plugin_api.formula.parse_formula(text, computed=True)` und `Formula.evaluate_computed` (Modul direkt importieren). Die Kennung eines eigenen Werts liefert `context.entity_uid(device_key, point)`. `context.check_entity(beschreibung)` liefert den Fehlercode des Katalogs oder `None`, bevor man ein Gerät anmeldet.

## Einen kleinen Stand merken (neu in 0.33.4)

Was ein Plugin nach einem Neustart nicht neu lesen kann, etwa ob es eine Abweichung schon gemeldet hat, merkt es sich mit `await context.remember({...})` und liest es beim Start mit `context.remembered()` (`{}`, wenn nichts da ist).

- Ein JSON-Objekt je Instanz, höchstens 4096 Byte; jeder Aufruf ersetzt das vorige. Zu Großes oder nicht Darstellbares lehnt die Plattform mit `invalid_parameter` ab.
- Rufen Sie es nur bei einer Änderung auf: Jede ist ein Schreibvorgang auf der SD-Karte. Gleicher Inhalt wird nicht noch einmal geschrieben.
- Nicht für Messwerte, Einstellungen oder Geheimnisse.
- Der Stand verschwindet mit dem Gerät. Die Probe des Assistenten merkt sich nichts.

## Aus der Historie senden (neu in 0.22.0)

Ein Exportziel, das jeden aufgezeichneten Wert bekommen soll, auch nach einem Ausfall (etwa eine Zeitreihendatenbank), führt keine eigene Warteschlange, sondern liest aus der Historie der Plattform. Es braucht `reads_history: true` im Manifest. Die Plattform merkt sich je Ziel, bis wohin es bestätigt hat; ein neues Ziel bekommt nur, was ab seinem Anlegen aufgezeichnet wird.

```python
feed = context.history_feed(Selection.from_settings(include, exclude))
if feed is None:
    ...  # die Historie ist ausgeschaltet: das melden, es gibt nichts zu senden
while True:
    batch = await feed.read()            # höchstens 5000 Zeilen ab dem Stand, auch mit größerem limit
    if batch.rows:
        await send(batch.rows)           # wirft bei einem Fehlschlag
    await feed.commit(batch)             # erst nach bestätigtem Erfolg, auch ein leeres Paket
    if not batch.more:
        await context.sleep(10)
```

- **`read` verschiebt nichts.** Erst `commit` setzt den Stand, und nur vorwärts. Bestätigt wird erst, wenn die Gegenseite den Empfang bestätigt hat.
- **Vor jedem Sendeversuch neu lesen**, auch nach einem Fehlschlag: Nur so wirken eine inzwischen geänderte Auswahl, ein abgeschalteter Wert und ein entferntes Gerät. Ein altes Paket nie noch einmal senden.
- **Doppelt senden ist möglich** (etwa nach einem Absturz zwischen Senden und `commit`). Die Gegenseite sollte denselben Messpunkt mit derselben Zeit nur einmal führen.
- **Auch ein leeres Paket bestätigen**, mit `more=True` sofort. Es kann aus lauter Zeilen bestehen, die das Ziel nicht bekommt; ohne `commit` bliebe der Stand stehen und `backlog()` zeigte weiter einen Rückstand. Ist nichts weitergekommen, ändert `commit` nichts.
- **`quality` filtert das Plugin.** Die Zeilen kommen in der Reihenfolge, in der sie aufgezeichnet wurden, mit jeder Qualität.
- **`unreadable` und `unassigned` als abgelehnt zählen.** `unreadable` sind unlesbare Zeilen. Braucht `include` oder `exclude` den Besitzer eines Geräts und hat sich dessen Instanz noch nicht angemeldet, endet das Paket vor dieser Zeile; 300 Sekunden nach `history_feed` wird sie übergangen und in `unassigned` gezählt.
- **`backlog()`** liefert `oldest_ms`, die Zeit der ältesten noch nicht bestätigten Zeile, die das Ziel bekommen kann (`None`: nichts offen). Was abgewählt oder ausgeschaltet ist oder durch `include`/`exclude` ausscheidet, zählt nicht mit; was nur das Plugin auslässt (ungültige Werte), zählt bis zur Bestätigung. **`include` und `exclude`:** Haben diese Einstellungen eines Plugins mit `reads_history` die Gestalt von `SELECTION_SCHEMA`, wertet auch die Plattform sie wie `Selection` aus (damit ein wieder aufgenommener Wert nichts Älteres bekommt). Ein solches Plugin darf den Namen keine andere Bedeutung geben. Geprüft wird nur ein begrenztes Stück: Folgen lauter Zeilen, die nicht zählen, steht die Zeit der ersten ungeprüften für den Rest. Und `gap`: Die Aufbereitung hat Zeilen gelöscht, bevor sie bestätigt waren. Das heißt „möglicherweise fehlt etwas zwischen diesen Zeiten“.
- `entity` an einer Zeile beschreibt den Wert so, wie er beim Lesen ist (Name, Einheit, Gerät), nicht wie beim Aufzeichnen.
- **Zeitlimit.** Auf eine Antwort wartet ein Ziel mit `reads_history` mindestens 15 s, auch wenn die Ressource ein kürzeres Zeitlimit hat (`connection.response_timeout_seconds` der Instanz geht vor); damit wächst auch die Höchstdauer eines Vorgangs.
- **Was die Zielseite zeigt (`describe`).** Damit die Oberfläche sagen kann, wie weit das Ziel ist, gibt `describe()` diese Schlüssel zurück: `state` (`starting`, `ok`, `unreachable`, `login_refused`, `unknown_target`, `too_large`, `rejected`, `all_refused`, `history_off` oder `resource_credentials`; alles andere erscheint als `unknown`), `cause` (ein Code aus `[a-z0-9_]`, höchstens 40 Zeichen; nie ein Antworttext des Servers), `last_success` und `backlog_since` (ISO 8601 **mit Zeitzone**) und `gap` (zwei solche Zeiten). Die Plattform prüft jedes Feld einzeln; was nicht passt, bleibt leer, und weitere Schlüssel gibt sie nicht weiter (`GET /api/v1/exports`, `delivery`). `{}` heißt: Das Plugin sagt nichts.
- **Mit `Priority.MANUAL` senden:** Nach wiederholten Fehlschlägen sperrt die Plattform nur Vorgänge mit `SCHEDULED` oder `MAINTENANCE`. Das beigelegte Beispiel ist `integrations/influxdb_export`.

## Kompatibilitätsliste

Die Liste der unterstützten Geräte wird aus den mitgelieferten Geräteplugins und ihren Profilen erzeugt, nicht von Hand gepflegt:

```
python tools/compat_list.py --out DIR
```

Das Werkzeug schreibt `DIR/kompatibilitaet.md` und `DIR/kompatibilitaet.html` (eine eigenständige Seite ohne externe Ressourcen). Je Geräteplugin gibt es einen Abschnitt mit Name und Beschreibung aus `locales/de.json`; je Profil eine Zeile mit Hersteller, Modell, Firmware von/bis, Verifikation, Varianten mit Transport und den Einrichtungshinweisen. Plugins ohne Profile erscheinen mit „erkennt Geräte selbst“; ein Text unter dem Schlüssel `<plugin-id>.compat.discovery` in `locales/de.json` wird dahinter angezeigt. Der Test `tests/unit/test_compat_list.py` vergleicht die Ausgabe mit `tests/fixtures/compat_list/expected.md` und nennt bei Abweichung den Befehl zum Neuerzeugen.

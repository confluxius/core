# Exporte und Internetdienste

Teil der Anleitung [Betrieb aus den Quellen](betrieb-aus-quellen.md). Wie Ressourcen und Verbindungen eingetragen werden, steht in [Ressourcen und Verbindungen](ressourcen-und-verbindungen.md).

## Inhalt

- [MQTT-Export](#mqtt-export)
- [Home Assistant (MQTT)](#home-assistant-mqtt)
- [OpenWeatherMap (Wettervorhersage)](#openweathermap-wettervorhersage)
- [Forecast.Solar (PV-Prognose)](#forecastsolar-pv-prognose)
- [aWATTar (Strompreise)](#awattar-strompreise)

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

**Ziele über die API anlegen.** Statt in der YAML-Datei lässt sich ein Exportziel auch im laufenden Betrieb anlegen und entfernen (`POST` und `DELETE /api/v1/integrations`, siehe die API-Beschreibung); die Seite „Exporte“ der Oberfläche tut dasselbe (siehe `oberflaeche.md`). Jedes so angelegte Ziel bekommt seine eigene Broker-Verbindung, das Status-Thema `<base_topic>/status` setzt confluxius selbst, das Passwort steht danach nur in `secrets.yaml`. Gesendet wird nur, was beim Anlegen ausgewählt wurde. `POST /api/v1/setup/test` prüft vorher die Anmeldung am Broker, ohne etwas zu veröffentlichen. Eine so angelegte Verbindung kennt kein TLS (der Broker-Zugang hat nur Adresse, Port und Zugangsdaten); für MQTT über TLS legen Sie die Verbindung als Ressource mit `tls: true` in der YAML-Datei an (siehe „Abschnitt `resources`“ in [Ressourcen und Verbindungen](ressourcen-und-verbindungen.md)). Die Verbindung eines Ziels lässt sich nachträglich nicht ändern (entfernen und neu anlegen). Beim Entfernen bleibt beim Empfänger alles liegen: gehaltene Werte und die Beschreibungen in Home Assistant; nur das Status-Thema geht auf `offline`. Wer das nicht will, wählt vor dem Entfernen alles ab (`PUT /api/v1/exports/selection`) und löscht in Home Assistant die Geräte dort.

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
- **Einrichten im Assistenten:** „+ Gerät einrichten“ → „OpenWeatherMap“ → API-Schlüssel (und, falls gewünscht, Orts-ID oder eigene Koordinaten; leer = Standort der Anlage) → Test → Name. Eine Verbindungsfrage gibt es nicht. Der Test macht eine echte Anfrage und meldet einen falschen Schlüssel, einen unbekannten Ort oder einen fehlenden Standort in verständlichen Worten, bevor etwas angelegt wird. Der Schlüssel landet in der Geheimnisdatei (`<Kennung>_appid`), nicht in der Konfiguration. Das YAML oben ist der Weg ohne Assistenten und bleibt gleichwertig.
- **Reihen** (Schlüssel `<Instanz>/<name>`, Auflösung 3 Stunden, Einheiten in Metrik): `temperature` (°C), `humidity` (%), `clouds` (Bewölkung, %), `wind_speed` (m/s) und `precipitation_probability` (%; die Schnittstelle liefert 0 bis 1, das Plugin rechnet mit 100 um). Der laufende 3-Stunden-Abschnitt gehört dazu, solange er nicht vorbei ist. Ändert sich die Vorhersage zwischen zwei Abrufen, entsteht eine neue Version; sonst wird nichts geschrieben.
- **Ablesen:** `GET /api/v1/series/wetter/temperature` (und die anderen vier). Strahlung liefert die Schnittstelle nicht; für eine PV-Schätzung ist die Bewölkung der nächstliegende Wert.
- **Fehler:** Das Plugin meldet je Art einmal im Log `openweathermap failed: <Code>` (`unauthorized` bei falschem Schlüssel, `location_not_found`, `status_<n>`, `invalid_response`, `no_forecast_points` oder ein Verbindungscode) und versucht es nach fünf Minuten erneut; scheitert es wieder, verdoppelt sich die Pause (10, 20, 40 Minuten …) bis zum eingestellten Takt. Bei `status_429` (Anfragelimit) und `status_503` wartet es mindestens so lange, wie der Server mit `Retry-After` verlangt (höchstens eine Stunde). Nach einem erfolgreichen Abruf gilt wieder der eingestellte Takt. Der Schlüssel steht nie im Log. Zähler `requests`, `published`, `unchanged`, `errors` stehen im Plugin-Status.
- **Verschlüsselung:** Die Ressource braucht `tls: true`. Ohne TLS geht der API-Schlüssel im Klartext über das Netz (Vorgabe der Ressource ist `tls: false`).
- Die Reihen brauchen `storage.series.enabled: true` (Vorgabe); ohne sie scheitert jedes Veröffentlichen mit `series_unavailable`.

## Forecast.Solar (PV-Prognose)

Das mitgelieferte Plugin `forecast_solar` holt die erwartete PV-Leistung für heute und morgen von [Forecast.Solar](https://forecast.solar/) („The restful API for solar production forecast data“) und legt sie als **Reihe** ab, für bis zu **4 Dachflächen**, zusammengezählt. Ein Konto braucht es nicht: ohne Schlüssel gilt die kostenlose Schnittstelle. Damit lässt sich zusammen mit den aWATTar-Preisen planen, etwa ob ein Speicher nachts aus dem Netz laden oder auf die Sonne warten soll.

```yaml
# confluxius.yaml
resources:
  - id: fs
    kind: http
    host: api.forecast.solar
    port: 443
    tls: true
    adapter: http
    response_timeout_seconds: 10
integrations:
  - id: pv_prognose
    plugin: forecast_solar
    connection: {resource: fs}
    settings:
      plane1_declination: 30   # Neigung: 0 flach, 90 senkrecht
      plane1_azimuth: 90       # Kompass: Nord 0, Ost 90, Süd 180, West 270
      plane1_kwp: 4.2
      plane2: true             # weitere Fläche
      plane2_declination: 30
      plane2_azimuth: 270
      plane2_kwp: 4.2
```

- **Ort:** `latitude` und `longitude` (beide zusammen), sonst der **Standort der Anlage**. Ist nur eine Koordinate gesetzt oder fehlt beides samt Standort, scheitert die Instanz sofort mit `location_required`.
- **Flächen:** Fläche 1 ist Pflicht (`plane1_declination` 0 bis 90, Vorgabe 30; `plane1_azimuth` 0 bis 359, Vorgabe 180; `plane1_kwp` ab 0,01). `plane2: true` schaltet Fläche 2 ein, `plane3` geht nur bei eingeschalteter Fläche 2, `plane4` nur bei Fläche 3. Die Ausrichtung wird in **Kompassgrad** angegeben; Forecast.Solar zählt intern anders (Süd = 0), das rechnet das Plugin selbst um. Felder einer nicht eingeschalteten Fläche sind ein Konfigurationsfehler.
- **Schlüssel (freiwillig):** `api_key: !secret fs_key` nur für einen eigenen, bezahlten Zugang. Er steht bei Forecast.Solar im Pfad der Adresse; das Plugin schreibt deshalb nie einen Pfad ins Log. Im Assistenten landet er in der Geheimnisdatei (`<Kennung>_api_key`). Bezahlte Zugänge liefern mehr Tage und feinere Schritte; das Plugin nutzt davon nichts zusätzlich.
- **Grenzen ohne Schlüssel:** heute und morgen, in Stundenschritten, **12 Abrufe je Stunde für alle Programme hinter Ihrem Internetanschluss** (auch Home Assistant oder andere, die Forecast.Solar nutzen). Jede Fläche braucht einen Abruf je Runde, ebenso der Test im Assistenten.
- **Takt:** `interval_hours` (Vorgabe 1, 1 bis 24). Die erste Runde läuft beim Start, jede weitere nach dem Takt plus einem zufälligen Versatz von bis zu 15 Minuten und nie in den Minuten :00, :15, :30 und :45 (so bittet es Forecast.Solar).
- **Alles oder nichts:** Eine Runde fragt die Flächen nacheinander. Scheitert eine, wird nichts veröffentlicht, und die letzte vollständige Prognose bleibt stehen; eine halbe Summe sähe sonst aus wie ein trüber Tag.
- **Reihe** `<Instanz>/power` (W, Auflösung 1 Stunde, Stunden in UTC): je Stunde die mittlere Leistung aller Flächen zusammen, für den ganzen heutigen Tag (auch vergangene Stunden) und morgen. In Zeitzonen mit halbstündigem Versatz wird die Energie einer Ortsstunde anteilig auf die beiden berührten Stunden verteilt. Ablesen mit `GET /api/v1/series/pv_prognose/power`.
- **Als Gerät „PV-Prognose“:** Leistung jetzt (W, Voreinstellung der Geräteliste), Ertrag heute, noch zu erwarten heute und Ertrag morgen (kWh), zu jeder vollen Stunde neu. Bei zwei oder mehr Flächen kommen dieselben vier Werte je Fläche dazu („Fläche 1: Leistung jetzt (Prognose)“ usw., Punkte `plane<n>_power_now` …), wählbar unter „Angezeigte Werte“; die Summe bleibt die Voreinstellung. Ein Wert, den die Prognose nicht hat (etwa „morgen“ kurz nach Mitternacht), bleibt leer statt 0; „Leistung jetzt“ zeigt nachts 0 W (Forecast.Solar nennt Stunden ohne Sonne nicht, der Tag gehört aber zur Prognose). Ist der letzte erfolgreiche Abruf doppelt so alt wie der Takt, zeigt das Gerät keine Werte mehr. Die Werte zählen nicht als Erzeugung in der Bilanz.
- **Einrichten im Assistenten:** „+ Gerät einrichten“ → „Forecast.Solar“ → Ort (leer = Standort der Anlage), Flächen, freiwillig Schlüssel → Test → Name. Eine Verbindungsfrage gibt es nicht.
- **Fehler:** je Art einmal im Log `forecast_solar failed: <Code>`. `location_invalid` (der Ort wird nicht angenommen, meist liegt er auf dem Wasser) und `unauthorized` (Schlüssel falsch) werden erst nach dem vollen Takt wieder versucht. `rate_limited` (Anfragelimit): das Plugin wartet bis zu der Zeit, die Forecast.Solar nennt (sonst so lange wie `Retry-After`, sonst eine Stunde), mindestens 15 Minuten und höchstens 2 Stunden. Der Assistent zeigt für alle drei Fälle einen eigenen Hinweis. Sonst (`status_<n>`, `invalid_response`, `no_forecast_points` oder ein Verbindungscode) nach fünf Minuten, dann doppelt so lange bis zum Takt; bei `status_<n>` mindestens so lange, wie der Server mit `Retry-After` verlangt (höchstens eine Stunde). Zähler `requests`, `published`, `unchanged`, `errors` stehen im Plugin-Status.
- Die Reihe braucht `storage.series.enabled: true` (Vorgabe).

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
- **Einrichten im Assistenten:** „+ Gerät einrichten“ → „aWATTar“ → Land (Deutschland oder Österreich) → Aufschlag, Mehrwertsteuer, Abrufintervall und Zeitraum → Test (eine echte Anfrage) → Name. Aufschlag und Mehrwertsteuer lassen sich später im Bearbeiten-Dialog unter „Einstellungen“ ändern.
- **Fehler:** Das Plugin meldet je Art einmal im Log `awattar failed: <Code>` (`rate_limited`, `status_<n>`, `invalid_response`, `no_prices` oder ein Verbindungscode). Zähler `requests`, `published`, `unchanged`, `errors` stehen im Plugin-Status.
- **Verschlüsselung:** Die Preise sind öffentlich; `tls: true` bleibt trotzdem richtig, damit niemand die Antwort verfälschen kann.
- Die Reihe braucht `storage.series.enabled: true` (Vorgabe).

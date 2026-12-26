# Plugins, Geräte und berechnete Werte

Teil der Anleitung [Betrieb aus den Quellen](betrieb-aus-quellen.md), die Grundbetrieb, Konfiguration und Start beschreibt.

## Inhalt

- [Plugins](#plugins)
  - [Abschnitt `plugins`](#abschnitt-plugins)
  - [Abschnitt `integrations`](#abschnitt-integrations)
  - [Standort und Zeitzone (`location`)](#standort-und-zeitzone-location)
  - [Nachts erwartet offline (`availability`)](#nachts-erwartet-offline-availability)
  - [Zeitpläne (`schedules`)](#zeitpläne-schedules)
  - [Schüco SGI einrichten](#schüco-sgi-einrichten)
  - [Lesen nach Profil](#lesen-nach-profil)
  - [Verbindung testen](#verbindung-testen)
  - [Zustände einer Instanz](#zustände-einer-instanz)
  - [Testplugin `stall_test`](#testplugin-stall_test)
- [Berechnete Werte](#berechnete-werte)
  - [Anlegen und ändern in der Oberfläche](#anlegen-und-ändern-in-der-oberfläche)
  - [Konfiguration von Hand](#konfiguration-von-hand)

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
- `allow_unverified_profiles` (Vorgabe `false`): **überholt, ohne Wirkung auf das Lesen.** Geräteprofile mit dem Prüfstatus `unverified` werden immer geladen, jedes Gerät damit liest auch ohne Bestätigung, und schreibbar sind sie nie. Der Schlüssel bleibt erlaubt, damit vorhandene Dateien gültig bleiben; mit `true` meldet die Geräteliste solche Geräte als bestätigt. Gelesen wird nach der Profildatei des Geräts (`device-profiles/`, siehe [Profil eines Geräts anpassen](geraet-einrichten.md#profil-eines-geräts-anpassen)); ein Update ändert sie nicht.
- `profile_check` (im Eintrag unter `integrations`): die freiwillige Bestätigung eines ungeprüften Profils an diesem Gerät mit `profile`, `variant`, `content_hash`, `confirmed_at`, `compared` (die verglichenen Werte) und freiwillig `model`, `firmware`. Sie entsteht in der Oberfläche (Assistent oder Geräteliste) und ändert nur, was die Geräteliste zum Profil sagt.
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
- `connection`: Anschluss an eine Ressource, nur für Plugins, die mit einem Gerät über einen Bus sprechen; siehe [Ressourcen und Verbindungen](ressourcen-und-verbindungen.md).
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
- `timezone` ist ein IANA-Name aus Region und Ort (`Europe/Berlin`, nicht nur `Europe`). Ein unbekannter Name ergibt `timezone_unknown`. Die Zeitzonen kommen aus dem Paket `tzdata`, nicht vom Betriebssystem; auf jedem Gerät gelten dieselben Regeln.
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

Ob ein Gerät nachts schweigt, lässt sich für überwachte Solargeräte auch in der Oberfläche unter [Benachrichtigungen](benachrichtigungen.md) angeben; die Antwort „ja“ setzt `offline_at_night: true` und, wenn noch keine eigenen Minuten eingetragen sind, beide auf `-60`.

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

**Lastmeldungen.** Für jede Ressource schätzt die Plattform, welchen Anteil der Zeit ihre Lesegruppen sie belegen (Dauer eines Laufs geteilt durch sein Intervall; nach den ersten Läufen mit der gemessenen Zeit auf dem Bus, ohne das Warten auf andere Gruppen und ohne die Pausen aus `min_pause_seconds`, in denen die Ressource frei ist; braucht ein einzelnes Gerät samt seinen Pausen einen größeren Anteil, gilt dieser). Über 80 % steht `bus_overbooked` im Log, dauert ein Lauf samt Pausen länger als sein Intervall `interval_shorter_than_run`; sinkt die Last unter 75 %, folgt `load ok`. Feste Uhrzeiten, Sonnenzeitpläne und der Nachttakt zählen dabei nicht, MQTT- und Stream-Ressourcen werden nicht geprüft. `GET /api/v1/health` zeigt unter `load` je Ressource `utilization` und `findings`.

**Speichern bei überlastetem Bus.** Eine Änderung in der Oberfläche oder über die API wird abgelehnt (Code `load_not_feasible`), wenn sie eine überlastete Ressource noch stärker belastet, etwa durch ein kürzeres Intervall oder ein weiteres Gerät. Alles andere lässt sich weiter speichern: Geräte umbenennen oder entfernen, ein Intervall verlängern und Änderungen an anderen Anschlüssen. Hilft es nicht, das Intervall zu verlängern, verteilen Sie die Geräte auf mehrere Anschlüsse.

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

**Diagnose.** `GET /api/v1/devices/{uid}/diagnostics` (siehe Status-API, `docs/api/status-api-v1.md`) zeigt je Lesegruppe den letzten Lauf: Dauer, Fehlercode, Kennzahlen und je Punkt die Rohdaten, den Wert nach jeder Stufe der Aufbereitung und den Endwert samt Qualität. Damit lässt sich bei einem falschen Wert erkennen, in welcher Stufe er entsteht. Rohdaten und Zwischenwerte sind Gerätedaten und kommen nie in das Log, nur in diese Antwort. Die Antwort ist wie die übrige Status-API nur lokal erreichbar (siehe „Status-API“ in [Betrieb aus den Quellen](betrieb-aus-quellen.md#status-api)).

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

Den Zustand der Instanzen liefert die Status-API (`GET /api/v1/integrations`, siehe „Status-API“ in [Betrieb aus den Quellen](betrieb-aus-quellen.md#status-api)); die Einzelheiten stehen im Log.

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

**Anlegen:** *Geräte* → *+ Gerät einrichten* → Karte **Berechnete Werte** (Abschnitt „Dienste und Berechnungen“). Die Seite hat den Namen des Geräts und je Wert eine Karte: Name, Art, Einheit, Zählerart (nur wo ein Zählerstand möglich ist), die Eingänge mit Kurzname, Quelle (mit Suche) und Ersatzwert und die Formel. Knöpfe unter der Formel setzen Kurznamen und Funktionen an die Schreibmarke; „Hilfe zur Formel“ erklärt jede Funktion. Die Vorschau rechnet die Plattform, kurz nachdem Sie aufgehört haben zu tippen, mit den Werten dieses Augenblicks.

**Ändern:** Ein berechnetes Gerät hat in der Geräteliste dieselben Knöpfe wie jedes andere Gerät. „Gerät bearbeiten“ öffnet unter dem Gerät den Editor mit dem Namen des Geräts (Kasten „Allgemein“), den Karten der Werte (Formel, Quellen, Vorschau) und „Daten senden an“. „Werte bearbeiten“ öffnet die gemeinsame Tabelle mit „Anzeigen“, eigenem Namen und „Rolle in der Energiebilanz“; ein eigener Name überdeckt dort den Namen aus der Karte nur in der Anzeige. Nach dem ersten Speichern eines neuen berechneten Geräts geht es zurück zur Geräteliste. Ein Gerät aus der YAML-Datei bleibt gesperrt.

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

**Die Kennung einer Quelle** (`source`) ist das Feld `uid` des Werts in der Status-API (siehe „Status-API“ in [Betrieb aus den Quellen](betrieb-aus-quellen.md#status-api)). Die Kennungen oben sind Platzhalter (bei den Schüco-Wechselrichtern steht in der Mitte die Kennung der Instanz, sie melden keine Seriennummer). Eine Kennung kann die Seriennummer oder Zählerkennung Ihres Geräts enthalten; geben Sie Ihre Konfiguration deshalb nicht ungeprüft weiter.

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

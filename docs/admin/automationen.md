# Automationen

Eine Automation schaltet Geräte, wenn ein **Auslöser** eintritt und eine **Bedingung** erfüllt ist. Die Regeln stehen in der Konfiguration oder werden in der Oberfläche (Editor, siehe unten) oder über die API angelegt.

Als Aktion gibt es nur **Geräte schalten** (auch Werte setzen, zum Beispiel eine Leistungsgrenze). Eine Regel kann einen Ausgang nur schalten, wenn er für die Steuerung freigegeben ist und der Hauptschalter der Steuerung an ist; es gibt keine eigene Freigabe für Automationen. Wer einen freigegebenen Ausgang nicht automatisieren will, legt keine Regel dafür an.

## Aufbau einer Regel

Der Abschnitt `automations` ist eine Liste. Beispiel:

```yaml
automations:
  - id: rollladen_abends
    name: Rollladen abends schließen
    min_interval_seconds: 300
    trigger:
      - sun: {event: sunset, offset_minutes: 15}
      - time: {at: "21:30", days: [mo, di, mi, do, fr]}
    condition:
      all:
        - value: {entity: aussen_helligkeit, below: 400}
        - not: {sun: {is: day}}
    action:
      - output: {device: "shelly:aabbccddeeff", output: roller_0, do: position, value: 0}
      - output: {device: "shelly:112233445566", output: relay_0, do: "off"}
  - id: akku_leer
    name: Ladegerät einschalten
    trigger:
      - value: {entity: batterie_soc, below: 20, for_minutes: 5}
    action:
      - output: {device: "shelly:112233445566", output: relay_0, do: "on"}
      - notify: {text: "Akku fast leer, Ladegerät um {zeit} eingeschaltet"}
```

| Feld | Bedeutung |
|---|---|
| `id` | Kennung: Kleinbuchstaben, Ziffern und `_`, höchstens 64 Zeichen, einmalig |
| `name` | Anzeigename, höchstens 80 Zeichen |
| `enabled` | `true` (Vorgabe) oder `false`; in der Oberfläche und per API schaltbar |
| `min_interval_seconds` | Mindestabstand zwischen zwei Ausführungen, 10 bis 86400, Vorgabe 60; er läuft ab dem Beginn der letzten Ausführung |
| `trigger` | 1 bis 10 Auslöser; jeder von ihnen löst die Regel aus |
| `condition` | Optional; ohne Bedingung läuft die Regel bei jedem Auslöser |
| `action` | 1 bis 10 Aktionen, der Reihe nach |

Höchstens 100 Regeln.

## Auslöser

* `sun: {event: sunrise | sunset, offset_minutes: -180..180}` – Sonnenauf- oder -untergang des Standorts, mit Versatz. Ohne Standort (Stammdaten) löst er nie aus.
* `time: {at: "HH:MM", days: [mo, di, mi, do, fr, sa, so]}` – feste Uhrzeit in der Ortszeit (die Zeitzone steht in den Stammdaten, `location.timezone`; ohne sie rechnet die Plattform in UTC und warnt im Protokoll); `days` ist optional (sonst täglich). Gibt es die Uhrzeit an einem Tag nicht (Umstellung auf Sommerzeit), entfällt der Tag; gibt es sie zweimal, zählt die erste. Springt die Uhr vorwärts (zum Beispiel nach dem Stellen durch NTP), entfallen die Zeiten, die um mehr als zwei Minuten verpasst wurden; sie werden nicht nachgeholt. Nach jedem Sprung der Uhr rechnet die Plattform die nächsten Zeiten neu; geht die Uhr nur ein Stück zurück, wiederholt sie eine schon ausgelöste Zeit nicht. Solange die Uhr nach dem Start noch nicht als gestellt gilt (höchstens `scheduler.time_sync_grace_seconds`), lösen `time` und `sun` nicht aus; `value` ist davon nicht betroffen.
* `value: {entity: <Entitäts-ID>, above | below | equals: <Zahl oder Text>, for_minutes: 0..1440}` – ein Wert. `above` und `below` gelten nur für Zahlen und Schalter (aus = 0, an = 1); Texte vergleichen Sie mit `equals`. Er löst **beim Übergang** von „nicht erfüllt“ nach „erfüllt“ aus, nicht dauernd, solange er erfüllt ist. Mit `for_minutes` muss er so lange erfüllt bleiben. Der erste Wert nach dem Start löst nie aus, und ein Wert, der zwischendurch fehlte (Gerät offline), zählt nicht als Übergang. Mit `for_minutes` geht dabei nichts verloren: Fehlt der Wert, bricht die Wartezeit ab; ist er danach erfüllt, beginnt sie von vorn. Hat der Auslöser vor der Lücke schon ausgelöst, löst er erst wieder aus, nachdem der Wert einmal nicht erfüllt war.

## Bedingungen

`all` (alle), `any` (eine), `not` (nicht) und die Blätter `value` (wie oben, ohne `for_minutes`), `time_between: {from: "HH:MM", to: "HH:MM"}` (über Mitternacht möglich; gleiche Zeiten heißen „ganztägig“) und `sun: {is: day | night}`. Tiefe höchstens 5. Fehlt ein Wert, ist die Bedingung „unbekannt“ und die Regel läuft nicht (`value_unavailable`); `any` mit einem erfüllten Zweig und `all` mit einem nicht erfüllten Zweig sind trotzdem entschieden.

## Aktionen

`output: {device: <Geräte-UID>, output: <Ausgang>, do: on | off | pulse | up | down | stop | position | level | set, value: <Zahl>}`. `device` und `output` stehen wie in der Ausgangs-Liste (`GET /api/v1/outputs`). `value` nur bei `position` (Rollladen, ganze Zahl 0..100), `level` (Helligkeit eines Lichts, ganze Zahl 0..100) und `set` (ein Wert an einem Ausgang der Art `value`, zum Beispiel eine Leistungsgrenze; Pflicht, eine Zahl, auch mit Nachkommastellen). Bei `set` zeigt der Editor für einen Umschalter (feste, benannte Zustände) dieselbe Auswahl der Zustandsnamen wie die Steuerung, zum Beispiel „Betriebsart: Akku zuerst“; gespeichert wird die Zahl. Zahlenwerte bleiben ein Zahlfeld mit Einheit und Grenzen. Bei `set` prüfen Sie die Grenzen selbst nicht: Der Befehlsweg lehnt einen Wert außerhalb der Grenzen, der Schrittweite oder der erlaubten Werte ab (`limits` in der Ausgangs-Liste), die Regel meldet dann den Grund des abgelehnten Befehls. Alle Aktionen laufen der Reihe nach, auch wenn eine abgelehnt wird; das Ergebnis der Regel ist `ok`, `partial` (einige abgelehnt) oder `failed` (alle abgelehnt).

### Nachricht senden

`notify: {title: <Text>, text: <Text>}` schickt eine Nachricht über den Weg, der auf der Seite [„Benachrichtigungen“](benachrichtigungen.md) eingerichtet ist (ntfy oder Telegram). `text` ist Pflicht (höchstens 1000 Zeichen), `title` optional (höchstens 128 Zeichen; leer: der Name der Regel). Sind die Benachrichtigungen ausgeschaltet, wird die Aktion mit `notifications_off` abgelehnt; die übrigen Aktionen laufen trotzdem. Eine Nachricht geht **auch bei ausgeschalteter Steuerung** hinaus, denn sie schaltet nichts. Je Regel geht höchstens **eine Nachricht pro Minute** hinaus (`message_too_soon`), gleich wie kurz der Mindestabstand der Regel ist. Zugestellt wird mit einem einzigen Versuch; klappt er nicht, heißt der Grund `message_failed`.

### MQTT-Nachricht senden

`mqtt: {resource: <Broker-Ressource>, topic: <Thema>, payload: <Inhalt>, retain: true|false, qos: 0|1}` veröffentlicht eine Nachricht beim Broker einer MQTT-Ressource (siehe [Ressourcen und Verbindungen](ressourcen-und-verbindungen.md)), etwa um Home Assistant, Node-RED oder ein Tasmota-Gerät anzustoßen. `topic` ist Pflicht (höchstens 256 Zeichen, ohne `+` und `#`, nicht mit `$` am Anfang); `payload` (höchstens 1000 Zeichen), `retain` (Vorgabe `false`) und `qos` (Vorgabe 0) sind optional. Gibt es die Ressource nicht oder ist sie kein Broker, ist die Regel **unvollständig** (`broker_unknown`). Ist der Broker gerade nicht verbunden, wird die Aktion mit `broker_unavailable` abgelehnt; nachgeholt wird nichts.

Eine MQTT-Nachricht kann ein Gerät schalten. Das geschieht **an den Freigaben, Bestätigungen, Sollwertgrenzen und dem Befehlsprotokoll von confluxius vorbei**. Deshalb gilt für sie der Hauptschalter der Steuerung wie für Ausgänge: Ist die Steuerung aus, wird sie nicht gesendet (`control_off`).

### Platzhalter

In `title`, `text` und `payload` ersetzt die Plattform beim Auslösen:

| Platzhalter | Wird zu |
|---|---|
| `{regel}` | Name der Regel |
| `{zeit}`, `{datum}` | Uhrzeit (`07:05`) und Datum (`18.12.2026`) am Ort der Anlage |
| `{<Entitäts-Kennung>}`, etwa `{sensor.speicher_soc}` | der aktuelle Wert; in einer Nachricht mit Einheit (`95 %`), in einer MQTT-Nachricht ohne (`95`). Zahlen stehen immer ausgeschrieben da (`1000`, nicht `1E+3`): in einer Nachricht auf höchstens drei Nachkommastellen gerundet (unter 1 auf drei Ziffern), in einer MQTT-Nachricht wie im MQTT-Export. Ohne gültigen Wert: `–` in der Nachricht, leer bei MQTT |

Andere geschweifte Klammern bleiben, wie sie sind; ein JSON-Inhalt wie `{"state": "ON"}` lässt sich also direkt schreiben. Die Kennungen der Werte zeigt die Seite „Geräte“ unter „Alle Werte“.

## Schutz

* Alle Schutzebenen des Befehlskerns gelten: Hauptschalter, Freigabe des Ausgangs, Sollwertgrenzen, Mindestabstände je Gerät, Doppelbefehlsabwehr.
* Ein Ausgang mit **„Vor dem Schalten nachfragen“** wird von Automationen nicht geschaltet: der Befehl wird mit `confirmation_required` abgelehnt und steht im Befehlsprotokoll. Wer ihn automatisieren will, nimmt das Häkchen heraus. Ein **Stopp** ist davon ausgenommen.
* Ist die Steuerung aus, werden weder Ausgänge geschaltet noch MQTT-Nachrichten gesendet, und es wird nichts nachgeholt (`control_off`). Nachrichten an Personen gehen trotzdem hinaus; eine Regel ohne solche Nachricht wird ganz übersprungen.
* Zeigt eine Regel auf ein entferntes Gerät, eine entfernte Entität oder einen Broker, den es nicht gibt, ist sie **unvollständig** und löst nicht aus, bis sie ausgebessert ist; die Plattform startet trotzdem.
* Gegen Schleifen (zwei Regeln schalten einander) wirken der Mindestabstand je Regel und die Doppelbefehlsabwehr.

## Wo die Regeln stehen

Wie die Geräte: entweder in `confluxius.yaml` (dann nur dort änderbar; Oberfläche und API verweigern Änderungen mit `section_owned_by_yaml`) oder in einer Konfigurationsversion (über die API). Eine neue Version ersetzt die Regeln ohne Neustart; Fristen (`for_minutes`) beginnen dabei neu.

## Editor in der Oberfläche

Die Seite „Automationen“ hat für Bediener „Neue Regel“ und „Bearbeiten“. Unter „Dann“ wählt „+ Aktion“ die Art: „Ausgang schalten“, „Nachricht senden“ oder „MQTT-Nachricht senden“. Sind die Benachrichtigungen aus oder ist kein Broker eingerichtet, sagt das Formular es gleich. Beim Vergleich mit einer Zahl steht die Einheit des Werts am Feld „Grenzwert“ (etwa „Grenzwert (W)“) und in der Zusammenfassung der Karte („über 1000 W“); solange kein Wert gewählt ist, steht dort „Wert: noch keiner gewählt“. Der Editor deckt Regeln ab, die aus Auslösern, einer **flachen** Liste von Bedingungen (alle müssen gelten, je Bedingung „Nicht“ möglich) und Aktionen bestehen. Regeln mit `any`, verschachtelten Gruppen oder anderen Besonderheiten bleiben in der Datei oder der API; der Editor zeigt sie nur an und ändert sie nie. Beim Speichern prüft der Server wie bei der API. Die Kennung einer neuen Regel wird aus dem Namen gebildet (Umlaute als ae/oe/ue, Leerzeichen und Sonderzeichen als `_`).

## API

* `GET /api/v1/automations` – Regeln mit Status (`revision`, `from_yaml`, `items[{rule, status}]`) und `targets: {notify_available, brokers: [{id, connected}]}`: ob Nachrichten an Personen hinausgehen können und welche Broker-Ressourcen es gibt.
* `GET /api/v1/automations/{id}` – eine Regel.
* `PUT /api/v1/automations/{id}` mit `{"base_revision": n, "rule": {…}}` – anlegen oder ersetzen; Kennung im Pfad und in der Regel müssen gleich sein.
* `DELETE /api/v1/automations/{id}` mit `{"base_revision": n}`.
* `PATCH /api/v1/automations/{id}` mit `{"base_revision": n, "enabled": true|false}`.

Lesen darf jeder angemeldete Benutzer, ändern nur ein Bediener. Eine veraltete `base_revision` ergibt 409 `stale_revision`. Eine ungültige Regel ergibt 422 `invalid_parameter` mit dem Feld, das nicht stimmt; gespeichert wird dann nichts.

## Fehlersuche

* Die Seite „Automationen“ zeigt je Regel das letzte Ergebnis und den Grund (`disabled`, `control_off`, `incomplete`, `too_soon`, `running`, `condition_false`, `value_unavailable`; bei Nachrichten `notifications_off`, `message_too_soon`, `message_failed`, `broker_unavailable`, `mqtt_topic_invalid`; als unvollständig `output_unknown`, `entity_unknown`, `broker_unknown`). Löst eine Regel aus, während ihre Aktionen noch laufen, heißt der Grund `running`, auch wenn zugleich der Mindestabstand nicht erreicht ist.
* Nachrichten und MQTT-Nachrichten stehen nicht im Befehlsprotokoll; das Log nennt nur, wenn eine nicht zugestellt wurde, nie ihren Inhalt.
* Die Befehle einer Regel stehen im Befehlsprotokoll (Protokoll → Befehle) mit der Herkunft `automation` und dem Schlüssel `auto:<Kennung>:<Laufkennung>-<Nr der Auslösung>:<Nr der Aktion>`. Die Laufkennung wird bei jedem Start neu ausgelost, die Nummer zählt alle Auslösungen seit dem Start. So hat jede Auslösung einen eigenen Schlüssel, auch nach einem Neustart, und die Doppelbefehlsabwehr hält einen späteren Befehl nicht für einen Wiederholer.
* Der Status steht nur im Speicher: nach einem Neustart beginnen Zähler und „zuletzt ausgelöst“ von vorn.

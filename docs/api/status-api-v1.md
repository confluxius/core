# Status-API, Version 1 

Diese Referenz richtet sich an Entwickler der Weboberfläche und an alle, die den Zustand der Plattform von außen lesen wollen. Es gibt keine automatisch erzeugte Beschreibung (kein OpenAPI, keine Swagger-Seite); diese Datei ist die Referenz.

## Inhalt

- [Grundsätze](#grundsätze)
- [Werte](#werte)
- [Fehlerhülle](#fehlerhülle)
- [Sprache der Texte](#sprache-der-texte)
- [Kodierung der Geräte-Kennung im Pfad](#kodierung-der-geräte-kennung-im-pfad)
- [Anmeldung](#anmeldung)
- [Befehle](#befehle)
- [Endpunkte](#endpunkte)
  - System und Anmeldung: [`GET /api/v1/health`](#get-apiv1health), [`GET /api/v1/logs`](#get-apiv1logs), [`GET /api/v1/ui/start`](#get-apiv1uistart), [Wiederherstellen in der Ersteinrichtung: `/api/v1/restore`](#wiederherstellen-in-der-ersteinrichtung-apiv1restore), [`GET /api/v1/system`](#get-apiv1system), [`POST /api/v1/system/geocode`](#post-apiv1systemgeocode), [`POST /api/v1/system/restart`](#post-apiv1systemrestart)
  - Geräte und Werte: [`GET /api/v1/devices`](#get-apiv1devices), [`GET /api/v1/devices/{uid}`](#get-apiv1devicesuid), [`DELETE /api/v1/devices/{uid}`](#delete-apiv1devicesuid), [`GET /api/v1/devices/{uid}/diagnostics`](#get-apiv1devicesuiddiagnostics), [`GET /api/v1/devices/{uid}/raw-values`](#get-apiv1devicesuidraw-values), [`GET /api/v1/entities`](#get-apiv1entities), [`GET /api/v1/entities/{entity_id}`](#get-apiv1entitiesentity_id), [`PUT /api/v1/entities/{entity_id}/name`](#put-apiv1entitiesentity_idname), [`GET /api/v1/states`](#get-apiv1states), [`GET /api/v1/states/{entity_id}`](#get-apiv1statesentity_id), [`GET /api/v1/history/{entity_id}`](#get-apiv1historyentity_id), [`GET /api/v1/statistics/{entity_id}`](#get-apiv1statisticsentity_id), [`GET /api/v1/calendar`](#get-apiv1calendar), [`GET /api/v1/plugins`](#get-apiv1plugins), [`GET /api/v1/series`](#get-apiv1series), [`GET /api/v1/series/{instance}/{name}`](#get-apiv1seriesinstancename), [`GET /api/v1/series/{instance}/{name}/versions`](#get-apiv1seriesinstancenameversions)
  - Bilanz: [`GET /api/v1/balance`](#get-apiv1balance), [`GET /api/v1/balance/now`](#get-apiv1balancenow), [`GET /api/v1/balance/assignment`](#get-apiv1balanceassignment), [`GET /api/v1/balance/closings`](#get-apiv1balanceclosings), [`GET /api/v1/balance/closings/{day}`](#get-apiv1balanceclosingsday)
  - Einrichten, ändern, entfernen: [`GET /api/v1/integrations`](#get-apiv1integrations), [`GET /api/v1/config/master`](#get-apiv1configmaster), [`PUT /api/v1/config/master`](#put-apiv1configmaster), [`GET /api/v1/config/timezones`](#get-apiv1configtimezones), [`GET /api/v1/setup/plugins`](#get-apiv1setupplugins), [`POST /api/v1/setup/test`](#post-apiv1setuptest), [`GET /api/v1/setup/resources`](#get-apiv1setupresources), [`POST /api/v1/setup/broker/test`](#post-apiv1setupbrokertest), [`POST /api/v1/setup/broker/listen`](#post-apiv1setupbrokerlisten), [`POST /api/v1/setup/multicast/listen`](#post-apiv1setupmulticastlisten), [`POST /api/v1/setup/bluetooth/search`](#post-apiv1setupbluetoothsearch), [`POST /api/v1/setup/profile-check`](#post-apiv1setupprofile-check), [`GET /api/v1/setup/catalog`](#get-apiv1setupcatalog), [`POST /api/v1/setup/check`](#post-apiv1setupcheck), [`POST /api/v1/integrations`](#post-apiv1integrations), [`GET /api/v1/integrations/{id}`](#get-apiv1integrationsid), [`PATCH /api/v1/integrations/{id}`](#patch-apiv1integrationsid), [`DELETE /api/v1/integrations/{id}`](#delete-apiv1integrationsid), [Einrichtungsassistent „Mein Gerät fehlt“: `/api/v1/setup/submission/…`](#einrichtungsassistent-mein-gerät-fehlt-apiv1setupsubmission)
  - Steuerung und Automationen: [`GET /api/v1/outputs`](#get-apiv1outputs), [`GET /api/v1/control`](#get-apiv1control), [`PUT /api/v1/control`](#put-apiv1control), [`GET /api/v1/automations`](#get-apiv1automations), [`GET /api/v1/automations/{id}`](#get-apiv1automationsid), [`PUT /api/v1/automations/{id}`](#put-apiv1automationsid), [`DELETE /api/v1/automations/{id}`](#delete-apiv1automationsid), [`PATCH /api/v1/automations/{id}`](#patch-apiv1automationsid)
  - Benachrichtigungen: [`GET /api/v1/notifications`](#get-apiv1notifications), [`PUT /api/v1/notifications`](#put-apiv1notifications), [`POST /api/v1/notifications/test`](#post-apiv1notificationstest), [`POST /api/v1/notifications/telegram/chats`](#post-apiv1notificationstelegramchats)
  - Exporte: [`GET /api/v1/exports`](#get-apiv1exports), [`PUT /api/v1/exports/selection`](#put-apiv1exportsselection)
  - Sicherung: [`GET /api/v1/backups`](#get-apiv1backups), [`POST /api/v1/backups`](#post-apiv1backups), [`PUT /api/v1/backups/settings`](#put-apiv1backupssettings), [`POST /api/v1/backups/remote/scan`](#post-apiv1backupsremotescan), [`POST /api/v1/backups/remote/test`](#post-apiv1backupsremotetest), [`POST /api/v1/backups/remote/copy`](#post-apiv1backupsremotecopy), [`GET /api/v1/backups/{name}`](#get-apiv1backupsname)
  - Ereignisse: [`GET /api/v1/events`](#get-apiv1events)
- [Ereignisstrom](#ereignisstrom)

## Grundsätze

- **Überwiegend lesend.** Die Datenendpunkte antworten auf `GET` (und, wie bei Starlette üblich, auf `HEAD`). Ändern lassen sich nur die in dieser Referenz beschriebenen Dinge, darunter Anmeldung und Benutzer, die Konfiguration (Stammdaten, Geräte, Exporte, Freigaben, Hauptschalter) und Befehle. Eine Methode, die ein Pfad nicht annimmt, ergibt 405 `method_not_allowed`.
- **Anmeldung.** Ohne Benutzer (Auslieferungszustand) ist alles offen und nur lokal erreichbar. Sobald ein Benutzer existiert, verlangt jeder Endpunkt außer `GET /health`, `POST /auth/login`, `POST /auth/setup` und den Routen unter `/restore` (die ohnehin nur ohne Benutzer wirken) einen Bearer-Token (siehe „Anmeldung“ unten). Ohne gültiges Token: 401 `unauthorized` mit `WWW-Authenticate: Bearer`; mit zu schwacher Rolle: 403 `role_forbidden`. Ausnahme vom offenen Auslieferungszustand: `POST /commands`, `PUT /control` und ein `PATCH` mit `outputs` verlangen immer die Anmeldung eines `operator`, ohne Benutzer antworten sie mit 401.
- **Standardmäßig nur lokal.** Die Plattform lauscht auf `127.0.0.1:8470`. Eine andere Adresse (Netzbindung) wirkt nur mit mindestens einem Benutzer. Bei Loopback-Bindung prüft die API den `Host`-Kopf: erlaubt sind `localhost` und Loopback-IP-Adressen, mit oder ohne Port (`[::1]:8470` ist erlaubt). Jeder andere Wert ergibt 400 `host_not_allowed`. Das schützt davor, dass eine fremde Webseite im Browser des Benutzers die lokale API über einen umgebogenen Namen liest (DNS-Rebinding). Bei Netzbindung gilt `web.allowed_hosts` (leer: jeder Host).
- **Codes statt Texte.** Meldungen bestehen aus einem sprachneutralen `code`, `params` und einem englischen Ersatztext `message`. Die Oberfläche übersetzt anhand von `code` und `params`. Namen von Entitäten und Plugins kommen als Übersetzungsschlüssel (`name_key`) mit englischem Ersatz (`name_en`).
- **Dezimalwerte sind Zeichenketten.** Ein Messwert steht nie als JSON-Zahl, sondern als Zeichenkette (`"1234.50"`), weil JavaScript-Zahlen Doubles sind und die Plattform mit Dezimalarithmetik rechnet. Die Zeichenkette ist verlustfrei, auch die Anzahl der Nachkommastellen bleibt erhalten.
- **Zeiten sind UTC mit `Z`:** `2026-11-17T10:15:30.250000Z` (die Mikrosekunden entfallen, wenn sie 0 sind).
- **Keine Geheimnisse.** Antworten, Ereignisse und Logs enthalten nie den Wert einer Einstellung oder eines Geheimnisses, nie die Einstellungen eines Plugins und nie den Text einer Ausnahme, nur deren Typ. Bei einem ungültigen Anfrageparameter wird der Parametername zurückgegeben, nie der eingegebene Wert.
- **Lokal, ohne Internet.** Die API lädt nichts aus dem Internet (Ausnahmen: die Ortssuche `POST /system/geocode` und der Verbindungstest eines Internetdienstes) und liefert keine Dokumentationsseiten aus.
- Alle Antworten sind JSON in UTF-8 (`application/json`), der Ereignisstrom ist `text/event-stream`. Die Pfade beginnen mit `/api/v1`.

## Werte

Ein Zustand trägt den Wert zusammen mit seinem Typ:

| `value_type` | `value` |
| --- | --- |
| `decimal` | Zeichenkette, z. B. `"1234.50"` |
| `bool` | `true` oder `false` |
| `text` | Zeichenkette |
| `none` | `null` (kein Wert bekannt) |

Weitere Felder eines Zustands:

- `quality`: `valid`, `stale`, `implausible` oder `unavailable`.
- `flags`: sortierte Liste aus `time_uncertain`, `pending`, `restored` (zuletzt gespeicherter Wert aus der Zeit vor dem Start, bis ein neuer eintrifft), `substituted` (berechneter Wert, bei dem ein Ersatzwert eingesetzt oder ein Summand ausgelassen wurde).
- `measured_at`: Zeitpunkt der Messung; `received_at`: Zeitpunkt, an dem die Plattform den Wert erhielt.

## Fehlerhülle

Jeder Fehler hat dieselbe Form:

```json
{
  "error": {
    "code": "unknown_device",
    "params": { "uid": "nope" },
    "message": "There is no device with the id nope."
  }
}
```

| Status | `code` | `params` | Bedeutung |
| --- | --- | --- | --- |
| 400 | `host_not_allowed` | – | `Host`-Kopf ist nicht `localhost` oder eine Loopback-Adresse |
| 404 | `not_found` | – | Pfad existiert nicht |
| 404 | `unknown_device` | `uid` | kein Gerät mit dieser Kennung |
| 404 | `unknown_entity` | `entity_id` | keine Entität mit dieser Kennung |
| 4xx | `http_error` | `status` | jede andere Ablehnung durch den Server; der Antwortstatus ist der ursprüngliche Status (400 bis 499) |
| 405 | `method_not_allowed` | – | Methode ist weder `GET` noch `HEAD` |
| 422 | `invalid_parameter` | `name` | ein Anfrageparameter fehlt im erlaubten Bereich oder ist nicht lesbar |
| 413 | `body_too_large` | – | der Körper der Anfrage ist größer als 1 MiB (ausgenommen `PUT /api/v1/restore/file`) |
| 429 | `too_many_attempts` | `seconds` | zu viele Fehlversuche mit Passwort oder Einmalcode von dieser Adresse (Login, Ersteinrichtung, eigenes Passwort, Wiederherstellung); zehn auf einmal, danach einer alle 30 Sekunden, gelungene zählen nicht; Kopf `Retry-After` |
| 500 | `internal_error` | – | unbehandelter Fehler im Server; Einzelheiten stehen im Log (nur der Typ der Ausnahme) |
| 503 | `too_many_streams` | `limit` | es sind schon `web.max_streams` Ereignisströme offen |

## Sprache der Texte

Texte aus den Sprachdateien der Plugins (Namen, Beschreibungen, Formulare, Geräte- und Wertnamen) kommen in der Sprache der Plattform (`language`). Ein Client kann mit dem Kopf `X-UI-Language: de` oder `en` eine andere Sprache für diese eine Anfrage verlangen; jeder andere Wert wird überhört. `GET /api/v1/ui/start` nennt immer die Sprache der Plattform. Fehlercodes und Zahlen sind davon unberührt.

## Kodierung der Geräte-Kennung im Pfad

Die Kennung eines Geräts (`uid`) hat die Form `<Integration>:<Gerätekennung>`; beide Teile sind bereits prozentkodiert, damit Sonderzeichen nichts vermischen. So wird aus der Gerätekennung `10.0.0.5:502/a b` der Integration `example_device` die `uid`

```
example_device:10.0.0.5%3A502%2Fa%20b
```

Diese `uid` enthält also selbst Prozentzeichen. Wer sie in einen Pfad einsetzt, muss sie als Pfadsegment **noch einmal** kodieren, also auch `%` als `%25` und `/` als `%2F`. Der Browser-Aufruf `encodeURIComponent(uid)` leistet das; in Python ist es `urllib.parse.quote(uid, safe="")`:

```
GET /api/v1/devices/example_device%3A10.0.0.5%253A502%252Fa%2520b
```

Die Kennung einer Entität (`entity_id`, z. B. `sensor.outdoor_temperature`) besteht nur aus Kleinbuchstaben, Ziffern, Unterstrich und einem Punkt und braucht keine Kodierung. Die `uid` einer Entität (`<uid des Geräts>:<Messpunkt>`) taucht in Antworten auf, wird aber in keinem Pfad verwendet.

## Anmeldung

Ein Token wird als `Authorization: Bearer <token>` gesendet. Zwei Rollen: `viewer` (alle lesenden Endpunkte und das Ändern des eigenen Passworts) und `operator` (zusätzlich Benutzer und Token verwalten, Befehle absetzen und die Systemwerkzeuge nutzen). Fehler wie üblich in der Fehlerhülle; die Codes dieses Abschnitts: `unauthorized` (401), `role_forbidden` (403), `password_wrong` (403, das aktuelle Passwort stimmt nicht; bewusst nicht 401), `login_invalid` (401, gleiche Antwort für unbekannten Namen und falsches Passwort), `setup_code_invalid` (401), `setup_not_local` (403), `unknown_user`/`unknown_token` (404), `user_exists`/`last_operator`/`already_set_up` (409), `password_too_short`/`password_unchanged` (422), `invalid_parameter` (422, mit `name`), `busy`/`auth_unavailable` (503).

| Route | Rolle | Zweck |
| --- | --- | --- |
| `POST /api/v1/auth/login` `{name, password}` | offen | Antwort `{token, role, expires_at}` |
| `POST /api/v1/auth/logout` | viewer | widerruft das benutzte Token (204) |
| `GET /api/v1/auth/me` | viewer | `{name, role, token_id}` |
| `POST /api/v1/auth/password` | viewer | `{current, new}`: ändert das Passwort des eigenen Kontos (204). Das benutzte Token bleibt gültig, alle anderen Token des Benutzers enden. `password_wrong` 403 (das aktuelle Passwort stimmt nicht; bewusst nicht 401), `password_too_short` und `password_unchanged` 422, `role_forbidden` 403 für ein Token ohne Benutzer |
| `POST /api/v1/auth/setup` `{code, name, password}` | nur lokal, solange kein Benutzer existiert | erster Operator, 201 `{role}` |
| `GET /api/v1/auth/users` | operator | `{items: [{name, role, disabled, created_at}]}` |
| `POST /api/v1/auth/users` `{name, password, role}` | operator | 201 |
| `PATCH /api/v1/auth/users/{name}` `{role?, password?, disabled?}` | operator | 204; widerruft die Token des Benutzers |
| `DELETE /api/v1/auth/users/{name}` | operator | 204 |
| `GET /api/v1/auth/tokens` | operator | `{items: [{id, user, role, label, created_at, expires_at, last_used_at}]}` |
| `POST /api/v1/auth/tokens` `{role, label?, expires_in_days?}` | operator | 201, enthält **einmalig** `token` |
| `DELETE /api/v1/auth/tokens/{id}` | operator | 204 |

Ein Operator verwaltet nur Benutzer und Maschinentoken (ohne Benutzer); Passwörter und Token-Hashes erscheinen nie in einer Antwort. Es gibt keine Bremse gegen wiederholte falsche Anmeldungen (Heimnetz-Betrieb, siehe Betriebsanleitung).

## Befehle

Ein `operator` kann Sollwerte absetzen und den Verlauf lesen. Ein Befehl wird nur ausgeführt, wenn alle vier Schutzebenen offen sind: `control.active`, schreibbarer Punkt im verifizierten oder vom Gerät gemeldeten Profil, Freigabe des Ausgangs, zu dem der Punkt gehört, und die Rolle `operator` (Ablehnungsgrund `role_forbidden`; die Ebenen 1 bis 3 haben im Befehlskern Vorrang; über HTTP weist der Zugriffsschutz einen `viewer` schon vorher mit 403 ab). API-Befehle haben die Herkunft `user`; `actor` ist die Kennung des Tokens, das den Befehl abgesetzt hat.

| Route | Rolle | Zweck |
| --- | --- | --- |
| `POST /api/v1/commands` `{entity_id, setpoint, key?}` | operator | nimmt einen Befehl an; Query `?wait=<Sekunden>` (über 0 bis 30) wartet auf den Endzustand |
| `GET /api/v1/commands?limit=&state=&entity_id=` | viewer | `{items: [...]}`, neueste zuerst; `limit` Vorgabe 50, höchstens 500; `state` ist einer der Zustände des Befehlskerns |
| `GET /api/v1/commands/{id}` | viewer | ein Befehl |
| `GET /api/v1/commands/{id}/events` | viewer | `{items: [{at, state, reason}]}`, die Übergänge in Reihenfolge |
| `GET /api/v1/system/update` | viewer | der Stand der täglichen Versionsprüfung: `{current, latest, newer, checked_at, url, enabled}`; `latest` und `url` sind `null`, solange keine brauchbare Fassung gefunden wurde, `checked_at` (UTC) `null` vor der ersten gelungenen Antwort, `enabled` ist `updates.check` aus der Konfiguration |
| `GET /api/v1/system/ports` | operator | `{ports: [...]}` wie `--list-ports`, `busy` zeigt die Belegung (`resource:<id>`, `process`) |
| `POST /api/v1/system/listen` `{device, seconds?}` | operator | liest passiv mit Baudsuche wie `--listen` |

**Sollwert.** `setpoint` ist ein Dezimaltext (`"42.5"`) oder eine JSON-Zahl; eine Zahl wird als Text gelesen, nie als Gleitkommazahl. `NaN`, `Infinity`, Wahrheitswerte, Listen, Texte über 40 Zeichen und Beträge über 1e30 sind `invalid_parameter` (422). `key` (höchstens 128 Zeichen) verhindert Doppelungen. Er steht innerhalb des Fensters (`control.dedup_seconds`, Vorgabe 60 s) für einen Sollwert **eines** Werts: dieselbe Entität mit demselben Sollwert ist ein Duplikat (`duplicate_of`); ein anderer Sollwert oder eine andere Entität unter demselben `key` wird mit `conflict` abgelehnt. Ein Stopp geht an einem `key`, den eine andere Entität hält, nicht verloren: Er zählt dann wie ein Befehl ohne `key`, und der `key` bleibt bei jener Entität.

**Antwort.** Angenommen: 202 mit `{id, state, duplicate_of, reason, retry_after}`. Mit `?wait` steht dort der Endzustand, läuft die Wartezeit ab, der aktuelle Zwischenzustand (202); bricht der Aufrufer ab, läuft der Befehl unberührt weiter. Abgelehnt: 422 mit `error.code` gleich dem Grund (in dieser Prüfreihenfolge: `unknown_entity`, `control_off`, `point_not_writable`, `output_not_released`, `role_forbidden`, `invalid_setpoint`/`out_of_range`/`bad_step`, `confirmation_required` (nur für Befehle einer Automation an einen Ausgang, der vor dem Schalten nachfragt), `on_not_allowed`, `conflict`, `queue_full`, `too_soon`) und dem Objekt `command` (`id`, `state`, `reason`, `retry_after`); `too_soon` trägt zusätzlich `Retry-After` (Sekunden, aufgerundet). Ist die Befehlsverwaltung nicht verfügbar oder lässt sich das Protokoll gerade nicht lesen, antwortet 503 `commands_unavailable`; scheitert nach einer angenommenen Anforderung nur das Warten oder Nachlesen, bleibt es bei 202 mit dem Stand der Annahme (der Befehl läuft, ein erneutes Senden ist nicht nötig). Ohne Anmeldung (kein Benutzer angelegt) antwortet `POST /commands` mit 401 `unauthorized`.

**Neue Gründe.** `output_not_released`: der Ausgang ist nicht freigegeben. `on_not_allowed`: Einschalten (Sollwert 1 eines Werts vom Typ `switch`; einen anderen Sollwert nimmt ein Schalter nicht an) an einem Ausgang der Art `switch` oder `light` mit `attached: door` (die Helligkeit eines Lichts ist ausgenommen). `stopped`: ein Stopp hat den Befehl beendet; das ist kein Ablehnungsgrund mit 422, sondern steht an einem angenommenen Befehl, entweder als `failed` (nicht geschrieben; bei einem Befehl, den ein Stopp noch während der Annahme überholt hat, schon in der 202-Antwort) oder als `unconfirmed` (er wartete auf Bestätigung, als der Stopp gesendet wurde). `not_checkable`: Abgleichergebnis eines Knopfs mit unbekanntem Ausgang, ein Ereignis unter `/commands/{id}/events`; der Zustand bleibt `unknown`.

**Gründe nach der Annahme.** Hauptschalter, Freigabe und Stopp werden vor dem Speichern als `sent` und noch einmal vor dem Schreiben geprüft. Ein angenommener Befehl kann deshalb als `failed` enden mit `control_off`, `output_not_released`, `on_not_allowed`, `stopped` oder `too_soon`, in den Ereignissen auch nach `sent`; dann wurde nichts geschrieben. Weitere Gründe von `failed` sind unter anderem `cancelled` (der Aufrufer brach ab, während der Befehl gespeichert wurde; gesendet wurde nichts, ein gleichzeitiger Wiederholer sieht ihn zunächst als `queued`), `restart`, `commands_unavailable`, `internal_error` (ein unerwarteter Fehler vor der Übergabe an das Gerät; gesendet wurde nichts), `no_executor`, `device_unavailable`, `point_not_writable`, `write_refused` oder der Code des Plugins. Das Shelly-Plugin liefert `relay_on` (Auslösen bei eingeschaltetem Relais), `state_unknown` (der Zustand vor dem Auslösen ist nicht als Ein oder Aus lesbar) und `write_deadline` (die Frist von 10 s lief ab, bevor die Anfrage gesendet war); in diesen Fällen wurde nichts gesendet. Die Weboberfläche hat für sie eigene Texte; die Fehlermeldung der API nennt weiter nur den Code. `unconfirmed` trägt unter anderem `timeout`, `executor_error`, `no_readback`, `superseded` (ein neuer Befehl an denselben Ausgang wurde gesendet) oder `stopped`. Eine schreibende Anfrage des Shelly-Plugins wird nie wiederholt, auch nicht nach einem Verbindungsabbruch: Der Befehl endet `unconfirmed`, und ein Schreibvorgang, der nach dem Senden die 10 s des Plugins überschreitet, `unconfirmed` mit `timeout`.

**Stopp und Knöpfe.** Ein Stopp wird nie mit `too_soon` oder `queue_full` abgelehnt und setzt keinen Mindestabstand. Wartet schon ein Stopp desselben Ausgangs, ist ein weiterer ein Duplikat (202 mit `duplicate_of`). Mindestabstände gelten je Ausgang und je Gerät. Ein Knopf (Typ `button`) nimmt nur den Sollwert 1; er ist `confirmed`, sobald das Plugin ohne Fehler geschrieben hat, was nur die Annahme durch das Gerät bedeutet.

**Befehl lesen.** `{id, key, entity_id, setpoint, origin, actor, state, reason, readback, duplicates, created_at}`; `setpoint` und `readback` sind Dezimaltext, `actor` ist `null` bei Befehlen aus der Plattform selbst. Eine unbekannte oder zu große Kennung ist 404 `not_found`, eine ungültige (keine Ziffern) 422; ein zu großes `limit` wird auf 500 begrenzt.

**Schnittstellen.** `listen` nimmt nur ein Gerät aus der Liste `ports` (Name oder Pfad), lehnt einen Anschluss ab, den eine konfigurierte Ressource nutzt (409 `port_configured`), läuft nur einmal gleichzeitig (409 `listen_busy`) und ist begrenzt: `seconds` (Vorgabe 4) je Einstellung; für jede der 6 Einstellungen kommen 3 s für Öffnen und Schließen dazu, die Summe darf 120 s nicht überschreiten (also `seconds` höchstens 17), sonst `invalid_parameter`. Weitere Codes: `unknown_port` und `port_denied` (der Dienst darf den Anschluss nicht lesen und schreiben) (422), `resource_unavailable` (503), `timeout` (504), `tools_unavailable` (503). Einen Verbindungstest einer bereits konfigurierten Instanz gibt es über die API nicht; dafür dient `confluxius --probe`.

`health.commands.submitted` zählt die angenommenen Aufrufe getrennt nach `api` (mit Aufrufer) und `internal`.

## Endpunkte

### `GET /api/v1/health`

Zustand der Plattform. Der Endpunkt antwortet auch im Diagnosemodus.

```json
{
  "status": "ok",
  "mode": "normal",
  "version": "0.1.0",
  "plugin_api_version": "0.2.0",
  "started_at": "2026-11-17T09:00:00Z",
  "uptime_seconds": 4530.2,
  "groups": {
    "loop-monitor": "running",
    "system": "running",
    "state": "running",
    "plugin-host": "running",
    "resources": "running",
    "scheduler": "running",
    "web": "running"
  },
  "loop": { "lag_p99_ms": 1.2, "lag_max_ms": 8.4, "lag_max_at": "2026-11-17T09:00:02Z", "lag_samples": 300 },
  "database": { "failed_writes": 0, "bytes": 245760 },
  "config_problems": [],
  "statistics": {
    "rows": 1340,
    "entities": 67,
    "errors": 0,
    "dropped": 0,
    "retried": 0,
    "dropped_parts": 0
  },
  "backup": {
    "enabled": true,
    "state": "ok",
    "running": false,
    "last_success": "2026-11-22T03:30:04Z",
    "last_error": null,
    "last_duration_seconds": 3.2
  },
  "commands": {
    "available": true,
    "recovered": {"failed": 0, "unknown": 0},
    "states": {},
    "rejections": {},
    "unknown": 0,
    "oldest_open": null,
    "control": {"active": false, "allowed_outputs": 0, "locked_outputs": 0, "legacy_devices": 0, "executor": true}
  },
  "series": {
    "available": true,
    "keys": 2,
    "versions_written": 5,
    "unchanged": 41,
    "publish_errors": 0,
    "cleaned": 0,
    "last_cleanup": null
  },
  "history": {
    "written": 12840,
    "filtered": 40211,
    "dropped": 0,
    "pending": 37,
    "unknown_entity": 0,
    "deleted_expired": 0,
    "deleted_for_size": 0,
    "size_limit_hits": 0,
    "size_limit_unreachable": 0,
    "last_run": 1795262400
  },
  "config_version": {
    "active_revision": 3,
    "activated_at": "2026-11-21T12:00:00Z",
    "loaded_revision": 2,
    "drafts": 1,
    "restart_required": true
  }
}
```

- `status`: `ok`; `degraded` (eine Gruppe ist ausgefallen oder eine Plugin-Instanz steht in `failed`, `rejected`, `config_invalid` oder `retrying`); `diagnose` (Diagnosemodus); `starting` (die Betriebsart steht noch nicht fest).
- `mode`: `normal`, `diagnose` oder `null` (beim Start).
- `groups`: Zustand jeder Gruppe der Plattform: `idle`, `running`, `failed` oder `stopped`. Die Gruppe `web` erscheint, wenn die Status-API läuft; `plugin-host`, `resources` (Ressourcen der Adapter) und `scheduler` (Intervall-Scheduler der Lesegruppen) nur im Normalmodus; `resources` und `scheduler` nur, wenn ihre Komponente läuft. Die Gruppe `state` ist immer enthalten; im Diagnosemodus wird sie nie gestartet und steht auf `idle`.
- `loop`: Verzögerung der Ereignisschleife in Millisekunden. `lag_max_ms` ist die größte seit dem Start, `lag_max_at` ihre Uhrzeit (UTC, `null` ohne Messung). Liegt sie gleich nach `started_at`, stammt sie vom Start.
- `database`: `null`, solange keine Datenbank offen ist (Diagnosemodus); `bytes` kann fehlen, wenn die Größe nicht lesbar ist.
- `config_problems`: Befunde der Konfigurationsprüfung, jeweils wie ein Problem (siehe unten). Leer bei gültiger Konfiguration. Ein Befund aus einer Konfigurationsversion nennt als `file` die Version, zum Beispiel `version 3`, und hat keine `line`.
- `statistics`: Zähler der Stundenstatistik, `null` im Diagnosemodus und mit `storage.statistics.enabled: false`. `rows` in der Datenbank zusammengeführte Teilzeilen, `entities` verfolgte Entitäten, `errors` abgefangene Fehler (Zahlen am Rand des Dezimalbereichs, negative Zählerwerte, Fehler beim Übergeben; das Log nennt den Typ; SQLite-Fehler zeigt `database.failed_writes`), `dropped` verworfene Ereignisse (Warteschlange voll), `retried` Schreibaufträge, die nach einem SQLite-Fehler zurückgehaltene Teilzeilen mitnahmen, `dropped_parts` aufgegebene Teilzeilen (mehr als 2000 zurückgehalten).
- `history`: Zähler der Rohhistorie, `null` im Diagnosemodus und mit `storage.history.enabled: false`. `written` an die Datenbank übergebene Zeilen (ein Fehler dort zeigt `database.failed_writes`), `filtered` von der Speicherstrategie nicht gespeicherte Zustände, `dropped` verworfene Werte (Warteschlange oder Puffer voll), `pending` noch nicht geschriebene Werte, `unknown_entity` Zustände einer Entität, die die Registry nicht kennt, `errors` abgefangene Fehler im Schreiber (das Log nennt den Typ), `deleted_expired` wegen der Frist und `deleted_for_size` wegen der Größengrenze gelöschte Zeilen, `size_limit_hits` wie oft die Größengrenze überschritten war, `size_limit_unreachable` wie oft sie nicht erreichbar war, weil die Rohwerte des letzten Tages bleiben, `last_run` Zeitpunkt der letzten Bereinigung (Sekunden seit 1970, 0: noch keine).
- `backup`: Stand der Sicherung, nie ihr Ordner: `enabled`, `state` (wie bei `GET /api/v1/backups`), `running`, `last_success` (auch nach einem Neustart, aus den vorhandenen Dateien), `last_error` (Art des letzten Fehlschlags oder `null`), `last_duration_seconds` (`null` bis zum ersten Lauf seit dem Start). `null` im Diagnosemodus.
- `commands`: Stand des Befehlskerns, aus dem Speicher gelesen; `null` mit `control.enabled: false`. `available` ist `false`, wenn `commands.db` nicht geöffnet werden konnte (der Kern ist dann aus). `recovered` zählt, was der Start des Kerns aus dem Protokoll geholt hat: `failed` Befehle, die nie gesendet wurden, `unknown` Befehle, bei denen unklar ist, ob das Gerät sie übernommen hat. `states` und `rejections` zählen Befehle seit dem Prozessstart je Zustand und je Ablehnungsgrund (`out_of_range`, `too_soon`, `conflict`, …), `unknown` die Befehle mit unbekanntem Ausgang in der Datei, die noch nicht abgeglichen sind (die Zahl fällt, sobald der Abgleich einen Befehl markiert hat), `oldest_open` den Anlagezeitpunkt (UTC) des ältesten noch offenen Befehls oder `null`. `control` zeigt den Schreibschutz: `active` der Hauptschalter, wie er gerade gilt (ohne Neustart änderbar); `allowed_outputs` die Zahl der gespeicherten Freigaben: Einstellungen mit `allowed: true` und einem bekannten `attached`, auch von Geräten, die gerade nicht bekannt sind, und auch eine, deren `attached` nicht zur Art des Ausgangs passt (der Ausgang bleibt dann gesperrt); `locked_outputs` die Zahl derer mit `allowed: true`, bei denen `attached` fehlt oder unbekannt ist; entzogene Freigaben zählen in keiner der beiden; `legacy_devices` die Zahl der Einträge in `control.devices`, die nichts mehr freigeben; `executor` ob ein Ausführer verbunden ist (im Normalbetrieb mit Befehlskern, unabhängig von `active`). Ohne verbundenen Kern (Diagnosemodus) sind `active` `false` und beide Zahlen 0. Die früheren Felder `released_devices` und `unknown_devices` gibt es nicht mehr.
- `auth`: Stand der Anmeldung. `available` ist `false`, wenn `auth.db` nicht geöffnet werden konnte; `users` und `tokens` zählen Benutzer und gültige Token; `setup_pending` ist `true`, solange kein Benutzer existiert und ein Einmalcode bereitliegt; `enforcing` ist `true`, sobald die Anmeldung gilt; `network_binding` ist `true`, wenn die API auf einer Nicht-Loopback-Adresse lauscht; `binding_fallback` ist `true`, wenn `web.host` eine Netzadresse nennt, aber mangels Benutzer oder wegen eines unbrauchbaren Zertifikats nur `127.0.0.1` gebunden wurde; `setup_mode` ist `true`, solange die Ersteinrichtung aus dem Heimnetz offen ist (`web.setup_from_network`; dann antworten alle Routen außer denen der Einrichtung mit 403 `setup_only`); `tls` ist `true`, wenn die API HTTPS spricht, `tls_fallback`, wenn sie es sollte, aber kein Zertifikat zu haben war. Ohne Anmeldung (bei `enforcing`) liefert `GET /health` nur `status` und `auth`.
- `config_version`: Stand der Konfigurationsversionen, ohne Datenbankabfrage aus dem Speicher gelesen. `active_revision` ist die aktive Version (`null`, solange keine aktiviert wurde), `activated_at` ihr Aktivierungszeitpunkt (UTC), `loaded_revision` die Version, mit der die laufende Plattform gestartet ist (`null`: nur die YAML-Datei), `drafts` die Zahl der Entwürfe. `restart_required` ist `true`, wenn die aktive Version nicht die geladene ist: Eine Aktivierung wirkt erst nach einem Neustart. Das ganze Feld ist `null`, wenn es keinen Versionsspeicher gibt (Diagnosemodus oder `config.db` nicht zu öffnen).

Ein **Problem** hat die Form:

```json
{
  "code": "web_host_not_local",
  "params": {},
  "message": "The web interface may only listen on this computer until login is available.",
  "path": ["web", "host"],
  "file": "confluxius.yaml",
  "line": 12
}
```

`path`, `file` und `line` fehlen, wenn sie nicht zutreffen.

### `GET /api/v1/devices`

Alle Geräte der Registry in der Form `{"items": [...], "group_order": [...]}`. `group_order` nennt die Gerätearten (Plugin-Namen) in der Reihenfolge, die der Benutzer für die Geräteliste gewählt hat (`device_order` in [`GET /api/v1/config/master`](#get-apiv1configmaster)); Arten, die dort fehlen, folgen dahinter, eine leere Liste heißt: keine eigene Reihenfolge. `items` ist davon unabhängig sortiert. Jedes Gerät nennt zusätzlich `instance` (die konfigurierte Instanz, zu der es gehört, auch solange das Gerät schweigt; `null`, wenn keine bekannt ist) und `orphaned` (`true`, wenn das Gerät entfernt wurde oder alle seine Entitäten verwaist sind; die Daten bleiben). `display` sagt, welche Werte die Zeile des Geräts in der Geräteliste zeigt: `{"points": [...], "source": "plugin"|"config", "available": [...], "default": [...]}`. `points` sind Anzeigeeinträge in Reihenfolge der Zeile (Punktnamen des Geräts oder `sum:power`, die Summe der Leistung aller Entitäten mit Einheit W oder kW, in W), `source` ist `config`, wenn der Benutzer die Auswahl gespeichert hat (auch eine leere), sonst `plugin` (Vorgabe des Plugins, sonst die Grundregel: der erste Leistungswert, sonst der erste Energiewert). Einträge einer gespeicherten Auswahl, die das Gerät nicht mehr hat, fehlen in `points`. `available` nennt alle wählbaren Einträge, `default` die Einträge, die ohne gespeicherte Auswahl gelten (auch wenn eine gespeichert ist; so kann die Oberfläche das Zurücksetzen vor dem Speichern zeigen). `display` ist `null`, wenn keine laufende Instanz das Gerät besitzt; die Oberfläche wendet dann die Grundregel an.

### `GET /api/v1/devices/{uid}`

Ein Gerät, `uid` wie oben kodiert. Unbekannt: 404 `unknown_device`.

```json
{
  "uid": "example_device:10.0.0.5%3A502%2Fa%20b",
  "integration": "example_device",
  "device_key": "10.0.0.5:502/a b",
  "name": "Zaehler",
  "manufacturer": "Acme",
  "model": "M1",
  "firmware": "1.2",
  "instance": "zaehler_keller",
  "orphaned": false,
  "display": {
    "points": ["power"],
    "source": "plugin",
    "available": ["power", "energy"],
    "default": ["power"]
  }
}
```

`manufacturer`, `model` und `firmware` sind leere Zeichenketten, wenn sie unbekannt sind.

### `DELETE /api/v1/devices/{uid}`

Rolle `operator`, ohne Body. Nimmt ein Gerät, das zu keiner Instanz gehört (`instance` ist `null`), aus der Liste: Es ist danach `orphaned`, seine Daten bleiben. Meldet es sich wieder, erscheint es erneut. Antwort 200 `{"ok": true}`; unbekannt: 404 `unknown_device`; gehört es zu einer Instanz: 409 `device_has_setup` (`instance` nennt sie), dann diese über [`DELETE /api/v1/integrations/{id}`](#delete-apiv1integrationsid) entfernen.

### `GET /api/v1/devices/{uid}/diagnostics`

Der letzte Lauf jeder Lesegruppe eines Geräts, `{"items": [...]}`; `uid` wie oben kodiert. Unbekanntes Gerät: 404 `unknown_device`. Ein Gerät ohne Leseplan (ohne Profil, oder ein Plugin mit eigenem `run()`) oder dessen Gruppen noch nicht gelaufen sind: 200 mit leerer Liste. Gehalten wird nur der letzte Lauf je Gruppe, im Speicher.

```json
{
  "items": [
    {
      "group": "main",
      "started_at": "2026-11-19T09:00:05Z",
      "duration_seconds": 0.21,
      "error": null,
      "stats": { "runs": 120, "skipped": 0, "errors": 0, "expected_offline_failures": 0, "postprocess_errors": 0, "last_duration": 0.21, "last_error": null },
      "points": {
        "ac_power": {
          "raw": [500],
          "truncated": false,
          "steps": [
            { "stage": "decode", "value_type": "decimal", "value": "500" },
            { "stage": "invalid", "value_type": "decimal", "value": "500" },
            { "stage": "combine", "value_type": "decimal", "value": "5.00E+3" },
            { "stage": "plausible", "value_type": "decimal", "value": "5.00E+3" },
            { "stage": "normalize", "value_type": "decimal", "value": "5000" }
          ],
          "value_type": "decimal",
          "value": "5000",
          "quality": "valid",
          "reason": null
        }
      },
      "requests": [{ "key": "holding:40", "points": ["ac_power"], "result": "ok" }]
    }
  ]
}
```

- `requests`: die Abfragen des Laufs in der Reihenfolge des Lesens (nach einem abgebrochenen Lauf beginnt der nächste hinter der ausgefallenen Abfrage), je mit Schlüssel des Lesers, erfragten Punkten und Ergebnis: `ok`, `empty` (nichts zu diesen Punkten), `split` (geteilt, die Teile folgen), der Code des Kommunikationsfehlers, `reader_failed` oder `not_tried` (Lauf vorher abgebrochen). Leer bei Werten, die ein Plugin selbst empfängt.
- `error`: Code des Fehlers, der den Lauf beendet hat (zum Beispiel `response_timeout` oder `reader_failed`), sonst `null`. Ausnahmetext steht nie in der Antwort.
- `stats`: Zähler der Gruppe seit dem Start; `last_duration` und `last_error` gehören zum letzten Lauf.
- `raw`: der Rohwert, wie ihn der Adapter lieferte: Liste (Register oder Bits), Hex-Text (Bytes), Text, Zahl als Zeichenkette oder `null` (nicht gelesen). Höchstens 256 Zeichen oder Elemente; ist er länger, wird er gekürzt und `truncated` ist `true`.
- `steps`: Wert nach jeder durchlaufenen Stufe, in der Reihenfolge der Kette (im Beispiel `decode`, `invalid`, `combine`, `plausible`, `normalize` für ein Profil mit Hilfspunkt und Skalierung); `value` und `value_type` wie bei Zuständen. Zwischenwerte stehen in der Schreibweise der Dezimalrechnung, etwa `5.00E+3` nach `combine`; nur der Endwert ist ohne Exponent. `value`, `quality` und `reason` sind das Ergebnis der Kette.

### `GET /api/v1/devices/{uid}/raw-values`

Die Rohwerte des letzten Lesedurchlaufs für die Rückmeldung zum Geräteprofil, ohne das, was nicht hinausgehen soll. Unbekanntes Gerät: 404 `unknown_device`. Liest das Gerät keine Instanz mit Profil, ist die Antwort `{"kind": "none"}` oder, bei einem Gerät, das von selbst sendet (mitgelieferter Stromzähler), oder einer Fronius-Anlage, `{"kind": "message", "message": …}`; `message` ist `null`, solange seit dem Start kein gültiges Telegramm kam. Läuft die Instanz nicht, gehört ihr das Gerät nicht mehr und die Antwort ist `{"kind": "none"}`:

```json
{
  "kind": "message",
  "message": {
    "format": "sml", "telegram": "1b1b1b1b01010101…", "telegram_encoding": "hex", "size": 396,
    "values": [{ "code": "1-0:1.8.0*255", "raw": "123456", "scaler": -1, "unit": 30,
                 "point": "obis_1_0_1_8_0_255", "text": false, "sent": null }],
    "received_at": "2026-12-12T09:00:05Z", "dropped": 0, "failed": 0, "plugin_version": "1.0.0"
  }
}
```

Die Zählernummer fehlt: Einträge `0.0.x` und `96.1.x` sind nicht in `values`, im `telegram` sind sie und jeder andere Text außer der Firmware maskiert (gleiche Länge, gültige Prüfsummen). `raw` ist die gesendete Ganzzahl (Wert = `raw` × 10^`scaler`), bei Text `null` mit `text: true`; bei D0 nennt `sent` Zahl und Einheit, wie der Zähler sie geschrieben hat. Bei einer Fronius-Anlage ist `format` `solar_api`; `telegram` enthält die letzten Antworten der Solar API als Text, in dem nur bekannte technische Felder lesbar sind, `sent` das Feld und die Zahl, wie die Anlage sie geschrieben hat, und `failed` die Zahl der fehlgeschlagenen Abfragen. Fremde Plugins liefern nie eine `message`. Liest das Gerät eine Instanz mit Profil, gibt es einen Block je Instanz:

```json
{
  "kind": "profile",
  "blocks": [
    {
      "profile": "sunny_boy", "variant": "tcp", "addressing": "register",
      "defaults": { "byte_order": "big", "word_order": "big" },
      "groups": [{ "group": "main", "started_at": "2026-12-12T09:00:05Z", "error": null,
                   "requests": [{ "request": "holding:30775", "points": ["ac_power"], "result": "ok" }] }],
      "points": [{ "point": "ac_power", "group": "main", "role": "measured",
                   "address": { "table": "holding", "address": 30775, "width": 2 }, "decode": "s32",
                   "raw": [0, 4320], "raw_kind": "words", "truncated": false,
                   "decoded": "4320", "value": "4320", "unit": "W",
                   "quality": "valid", "reason": null, "refs": [] }],
      "withheld": 1
    }
  ]
}
```

- `role`: `measured`, `helper` (nur, wenn ein gezeigter Punkt darauf verweist), `computed` (Formel, ohne Rohwert) oder `postprocess` (vom Plugin nachbearbeitet).
- `raw_kind`: `words`, `bits`, `bytes`, `number`, `text`, `text_withheld` (Textpunkt, der Inhalt bleibt zu Hause) oder `none` (nicht gelesen).
- Der Seriennummer-Punkt des Profils fehlt ganz und zählt nur in `withheld`. Bei HTTP steht die Anfrage ohne Query und ohne Rechnernamen.
- `value`: der Endwert; bei einem unplausiblen Wert der Wert nach der letzten Stufe, nicht der alte gültige.
- Eine Gruppe, die seit dem Start noch nicht gelaufen ist, steht mit `started_at: null` da.

### `GET /api/v1/entities`

Alle Entitäten, `{"items": [...]}`. Der optionale Parameter `device` (die `uid` eines Geräts, als Anfrageparameter kodiert) schränkt auf ein Gerät ein; ein unbekanntes Gerät ergibt eine leere Liste.

### `GET /api/v1/entities/{entity_id}`

Eine Entität. Unbekannt: 404 `unknown_entity`.

```json
{
  "uid": "example_device:10.0.0.5%3A502%2Fa%20b:power",
  "entity_id": "sensor.power",
  "device_uid": "example_device:10.0.0.5%3A502%2Fa%20b",
  "point": "ac_power",
  "name": null,
  "name_key": "plugin.example_device.entity.power",
  "name_en": "Power",
  "entity_type": "sensor",
  "measurement_class": "power",
  "unit": "W",
  "value_behavior": "measurement",
  "sign_convention": "none",
  "role": "none",
  "role_source": "profile",
  "source_rank": 1,
  "orphaned": false,
  "enabled": true,
  "value_texts": {}
}
```

- `name`: eigener Name, den der Benutzer vergeben hat, sonst `null`. Anzeigen sollte die Oberfläche `name`, sonst die Übersetzung von `name_key`, sonst `name_en`.
- `entity_type`: `sensor`, `number`, `switch`, `select`, `button` oder `text`.
- `orphaned`: das Gerät meldet die Entität nicht mehr; `enabled`: vom Benutzer nicht abgeschaltet.
- `unit` ist `null` bei Entitäten ohne Einheit.
- `role` ist die wirksame Rolle, `role_source` ihre Herkunft: `profile` (Vorgabe des Plugins oder Profils) oder `config` (gesetzt in der Konfiguration, auch `none`).
- `value_texts`: Texte für die Codes eines Auswahlwerts (Code → Text) in der Sprache der Anfrage, aus den Sprachdateien des Plugins (`value.<punkt>.<code>`, sonst `value.<code>`); leer, wenn das Plugin keine hat. Gespeichert und exportiert wird immer der Code.

### `PUT /api/v1/entities/{entity_id}/name`

Rolle `operator`. Gibt einer Entität einen eigenen Namen (`name` bei `GET`), etwa „Leistung Süddach“. Körper `{"name": "<text>"}` oder `{"name": null}`. Der Text wird an beiden Enden von Leerraum befreit und darf danach höchstens 64 Zeichen lang sein und keine Steuerzeichen enthalten; leerer Text oder `null` entfernt den eigenen Namen, dann gilt wieder der Name aus dem Plugin oder Profil. Der Name gilt sofort, ohne Neustart eines Geräts: in der Oberfläche, bei Exporten mit Namen (Home Assistant sendet die Beschreibung der Entität neu) und in der Antwort. Die Entity-ID, der Verlauf und Verweise in Automationen oder berechneten Werten bleiben unverändert. Der Name steht in der Datenbank (also auch in der Sicherung), nicht in der Konfiguration; er bleibt, wenn das Gerät neu startet, sein Profil sich ändert oder die Entität verwaist und zurückkehrt. Erfolg 200 mit der Entität wie bei `GET`. Fehler: 404 `unknown_entity`, 422 `invalid_parameter` (`params.name` `name`) bei einem anderen Körper, einem Wert, der weder Text noch `null` ist, zu langem Text oder Steuerzeichen.

### `GET /api/v1/states`

Der letzte bekannte Zustand aller Entitäten, `{"items": [...]}`.

```json
{
  "items": [
    {
      "entity_uid": "example_device:10.0.0.5%3A502%2Fa%20b:power",
      "entity_id": "sensor.power",
      "value_type": "decimal",
      "value": "1234.50",
      "measured_at": "2026-11-17T10:15:30.250000Z",
      "received_at": "2026-11-17T10:15:30.250000Z",
      "quality": "valid",
      "flags": ["restored"]
    }
  ]
}
```

`entity_id` ist `null`, wenn die Entität nicht mehr in der Registry steht.

### `GET /api/v1/states/{entity_id}`

Der Zustand einer Entität in derselben Form wie ein Eintrag oben. Unbekannt: 404 `unknown_entity`. Ist die Entität bekannt, hat aber noch nie einen Wert geliefert, antwortet die API mit 200 und `{"entity_id": "sensor.power", "state": null}`.

### `GET /api/v1/history/{entity_id}`

Der Verlauf einer Entität. Der Endpunkt wählt selbst, ob die Rohwerte oder die Statistik antworten; `level` in der Antwort nennt die gewählte Stufe.

| Parameter | Bedeutung |
| --- | --- |
| `from` | Beginn (einschließlich), ISO 8601 **mit** Zeitzone, zum Beispiel `2026-11-21T00:00:00Z` oder `2026-11-21T01:00:00+01:00`. Vorgabe: 24 Stunden vor `to`. |
| `to` | Ende (ausschließlich), ebenso. Vorgabe: jetzt. |
| `max_points` | Höchstzahl der Punkte, 3 bis 5000, Vorgabe 1000. Bei `auto` auch die Höchstzahl der Perioden. |
| `resolution` | `auto` (Vorgabe), `raw` (immer Rohwerte) oder eine Statistikstufe `hour`, `day`, `month`, `year`. |

**Wahl bei `auto`**, in dieser Reihenfolge:

1. Schalter, Auswahl, Text und Sensoren ohne Einheit kommen immer aus den Rohwerten, also höchstens bis zur Rohfrist zurück. Für Wahrheits- und Textwerte gibt es keine Statistik; Sensoren ohne Einheit (zum Beispiel ein Statuscode) haben zwar eine, aber ihr Stundenmittel sagt selten etwas. Sie lässt sich mit einer ausdrücklichen Stufe oder über `/statistics` lesen.
2. Zeitraum höchstens 48 Stunden und `from` nicht älter als die Rohfrist der Entität (`raw_days` oder `keep_days` einer Regel; 5 Minuten Toleranz, weil der Server seine Uhr etwas später liest als der Aufrufer): Rohwerte.
3. Sonst die feinste Statistikstufe mit höchstens `max_points` Perioden. Gezählt wird mit den kürzesten Längen (Monat 28, Jahr 365 Tage) und bei Tag, Monat und Jahr mit einer Periode mehr, weil die erste Periode an `from` angeschnitten sein kann; so bleibt die Zahl der Punkte sicher unter der Grenze. Ein Zeitraum, der zum Teil vor der Rohfrist liegt, kommt ganz aus der Statistik; Rohwerte und Statistik werden nie gemischt.
4. Ist die Rohhistorie abgeschaltet, kommt auch ein kurzer Zeitraum aus der Statistik. Ist die Statistik abgeschaltet, kommt ein Zeitraum, den die Rohwerte nach Regel 2 nicht bedienen (über 48 Stunden oder zum Teil vor der Rohfrist), **nicht** aus den Rohwerten (das würde auf dem Pi 2 Sekunden kosten), sondern es antwortet 503 `statistics_unavailable`; mit `resolution=raw` lässt er sich trotzdem lesen.

Antwort der Rohstufe:

```json
{
  "entity_id": "sensor.sgi_1_ac_power",
  "level": "raw",
  "from": "2026-11-21T00:00:00Z",
  "to": "2026-11-21T12:00:00Z",
  "thinned": true,
  "returned": 666,
  "points": [
    { "t": "2026-11-21T00:00:03.250000Z", "value_type": "decimal", "value": "412.5", "quality": "valid" }
  ]
}
```

- Die Punkte sind nach Zeit sortiert, Werte wie bei den Zuständen (Zahlen als Text, siehe „Werte“).
- Gibt es mehr Rohwerte im Zeitraum als `max_points`, wird die Spanne der gefundenen Werte (nicht der angefragte Zeitraum) in gleich breite Fächer geteilt (`thinned: true`). Ein Fach behält von den gültigen Zahlen den kleinsten und den größten Wert (Spitzen bleiben sichtbar) und von allen anderen Punkten (Text, Wahrheitswerte, nicht verfügbar, schlechte Qualität) den letzten. Es gibt also höchstens drei Punkte je Fach; reine Zahlenreihen liefern etwa zwei Drittel von `max_points`, weil je Fach nur der kleinste und der größte Wert bleiben. Eine lange Abfrage liest in Seiten von 20 000 Zeilen, damit andere Schreibvorgänge dazwischen drankommen; sie dauert trotzdem so lange, wie das Lesen aller Rohzeilen des Zeitraums braucht.
- Eine Entität ohne gespeicherte Werte im Zeitraum liefert 200 mit leerer Liste.
- Antwortet eine Statistikstufe, hat die Antwort die Form von `GET /api/v1/statistics/{entity_id}` (`period`, `items`) und zusätzlich `level`, zum Beispiel `{"entity_id": "sensor.sgi_1_ac_power", "period": "day", "level": "day", "from": …, "to": …, "items": [ … ]}`. Zähler liefern dort den Zuwachs je Periode (`increase`), nicht den Zählerstand.
- Fehler: 404 `unknown_entity`; 422 `invalid_parameter` (unbekannte `resolution`, unlesbare oder zeitzonenlose Zeit, `from` nicht vor `to`, `max_points` außerhalb von 3 bis 5000, bei `auto` ein Zeitraum mit mehr Jahren als `max_points`, bei einer Statistikstufe, auch der von `auto` gewählten, zu viele Perioden oder mehr als 50 000 gespeicherte Stundenzeilen im Zeitraum wie bei `/statistics`; jede Stufe liest dieselben Stundenzeilen, eine gröbere hilft dann nicht, nur ein kürzerer Zeitraum); 503 `history_unavailable` (keine Rohhistorie bei `raw`, bei Schaltern, Auswahl, Text und Sensoren ohne Einheit unter `auto`, oder bei `auto`, wenn weder Rohhistorie noch Statistik da sind), 503 `statistics_unavailable` (keine Statistik für eine ausdrückliche Statistikstufe, auch wenn die Rohhistorie ebenfalls fehlt, oder bei `auto` für einen Zeitraum, den die Rohwerte nach Regel 2 nicht bedienen).

### `GET /api/v1/statistics/{entity_id}`

Die Statistik einer Entität je Stunde, Tag, Monat oder Jahr.

| Parameter | Bedeutung |
| --- | --- |
| `period` | `hour`, `day`, `month` oder `year`; Vorgabe `day`. |
| `from` | Beginn (einschließlich), ISO 8601 **mit** Zeitzone. Vorgabe: bei `hour` 48 Stunden, bei `day` 31 Tage, bei `month` 366 Tage vor `to`, bei `year` der Anfang der Aufzeichnung. |
| `to` | Ende (ausschließlich), ebenso. Vorgabe: jetzt. |

```json
{
  "entity_id": "sensor.sgi_1_ac_power",
  "period": "day",
  "from": "2026-11-19T23:00:00Z",
  "to": "2026-11-20T23:00:00Z",
  "items": [
    {
      "start": "2026-11-20",
      "hours": 24,
      "valid_seconds": 61200,
      "mean": "412.5",
      "minimum": "0",
      "maximum": "3120",
      "increase": null,
      "energy_positive": "7012.5",
      "energy_negative": "0"
    }
  ]
}
```

- `start` ist bei `hour` die UTC-Zeit des Stundenbeginns (`2026-11-20T10:00:00Z`), bei `day`, `month` und `year` das **lokale** Datum (`2026-11-20`, `2026-11`, `2026`), gebildet aus der Ortszeit, die bei jeder Stunde gespeichert ist; ein Tag hat so 23 oder 25 Stunden. `hours` ist die Zahl der Stundenzeilen der Periode, `valid_seconds` die Summe der Sekunden mit gültigem Wert (bei lückenlosen Daten `hours` mal 3600).
- `mean` ist nach `valid_seconds` gewichtet; `minimum` und `maximum` gelten über die Periode. Bei Zählern sind `mean`, `minimum` und `maximum` `null`, `increase` ist die Summe des Zuwachses. `energy_positive` und `energy_negative` gibt es nur bei Leistungen (Einheit mal Stunde, W → Wh). Fehlende Werte sind `null`, Zahlen stehen als Text.
- Höchstens 10 000 Perioden und höchstens 50 000 Stundenzeilen (fast sechs Jahre) je Abfrage; das Lesen und Zusammenfassen läuft im Datenbankthread. Beginnt der Zeitraum mitten in einer Periode (so auch die Vorgaben für `from`), ist die erste Periode angeschnitten und hat entsprechend weniger `hours`; wer ganze Tage will, setzt `from` auf die lokale Mitternacht in UTC.
- Fehler: 404 `unknown_entity`; 422 `invalid_parameter` (unbekannte `period`, unlesbare oder zeitzonenlose Zeit, `from` nicht vor `to`, zu viele Perioden oder Stundenzeilen); 503 `statistics_unavailable` (keine Statistik: Diagnosemodus oder abgeschaltet).

### `GET /api/v1/calendar`

Beginn und Ende eines Tages, Monats oder Jahres am Ort der Anlage, für Seiten, die Werte über die Zeit zeigen. Liest keine Datenbank.

| Parameter | Bedeutung |
| --- | --- |
| `span` | `day`, `month` oder `year`; Vorgabe `day`. |
| `date` | Ein lokaler Tag im gewünschten Zeitraum, `JJJJ-MM-TT`. Vorgabe: heute am Ort der Anlage. |

```json
{
  "span": "month", "date": "2026-12-01", "today": "2026-12-29", "zone": "Europe/Berlin",
  "start": "2026-11-30T23:00:00Z", "end": "2026-12-31T23:00:00Z",
  "parts": [ { "key": "2026-12-01", "start": "2026-11-30T23:00:00Z" } ]
}
```

- `date` ist der erste Tag des Zeitraums, `end` gehört nicht mehr dazu. Ohne Zeitzone in den Stammdaten gilt UTC.
- `parts` sind die Stunden des Tages, die Tage des Monats oder die Monate des Jahres. `key` ist derselbe Text wie `start` in `/statistics` (`2026-12-28T10:00:00Z`, `2026-12-28`, `2026-12`). Ein Tag hat 23, 24 oder 25 Stunden; in Zeitzonen mit halber Stunde Versatz zählen nur die vollen UTC-Stunden, die ganz im Tag liegen.
- Fehler: 422 `invalid_parameter` (unbekannte `span`, unlesbares Datum, vor dem 1.1.2000 oder nach heute); 503 `setup_unavailable`.

### `GET /api/v1/balance`

Die Energiebilanz je Periode, in kWh. Grundlage ist die Stundenstatistik; Rollen und Rechnung beschreibt die Betriebsanleitung („Bilanz“).

| Parameter | Bedeutung |
| --- | --- |
| `period` | `hour`, `day`, `month` oder `year`; Vorgabe `day`. |
| `from` | Beginn (einschließlich), ISO 8601 **mit** Zeitzone. Vorgabe wie bei `/statistics`, bei `year` aber fünf Jahre (5 × 366 Tage) vor `to`. |
| `to` | Ende (ausschließlich), ebenso. Vorgabe: jetzt. |

```json
{
  "period": "day",
  "from": "2026-11-19T23:00:00Z",
  "to": "2026-11-20T23:00:00Z",
  "items": [
    {
      "start": "2026-11-20",
      "hours": 24,
      "complete": false,
      "values": {
        "pv_production": {
          "energy_kwh": "7.012", "status": "complete", "origin": "measured",
          "missing_hours": 0, "first_missing": [], "catch_up_hours": [],
          "coverage": "1", "valid_share": "0.708", "reason": null
        },
        "grid_import": {
          "energy_kwh": "4.1", "status": "partial", "origin": "measured",
          "missing_hours": 2, "first_missing": ["2026-11-20T03:00:00Z", "2026-11-20T04:00:00Z"],
          "catch_up_hours": ["2026-11-20T05:00:00Z"],
          "coverage": "0.9166666666666666666666666667", "valid_share": "0.91", "reason": null
        },
        "grid_export": { "energy_kwh": "2.5", "status": "complete", "origin": "measured", "...": "..." },
        "battery_charge": { "energy_kwh": null, "status": "not_assigned", "origin": "measured", "...": "..." },
        "battery_discharge": { "energy_kwh": null, "status": "not_assigned", "origin": "measured", "...": "..." },
        "house_consumption": { "energy_kwh": "8.612", "status": "partial", "origin": "calculated", "...": "..." }
      },
      "kpis": {
        "self_consumption": { "value": "4.512", "reason": "partial" },
        "self_consumption_rate": { "value": "0.643469", "reason": "partial" },
        "autarky": { "value": "0.523920", "reason": "partial" }
      }
    }
  ]
}
```

- `start` wie bei `/statistics`: bei `hour` die UTC-Zeit, sonst das lokale Datum. Jede Stunde des Zeitraums gehört zu einer Periode, auch ohne Zeilen; `hours` ist die Zahl der Stunden der Periode (23 oder 25 am Tag der Zeitumstellung).
- Je Größe (`pv_production`, `grid_import`, `grid_export`, `battery_charge`, `battery_discharge`, `house_consumption`): `energy_kwh` als Text; `status` `complete`, `partial` (Stunden fehlen, Summe über die übrigen), `not_computable` (keine Stunde berechenbar) oder `not_assigned` (keine Entität hat die Rolle); `origin` `measured` oder `calculated` (Hausverbrauch ohne eigene Entität); `missing_hours` und die ersten (höchstens fünf) fehlenden Stunden in UTC; `catch_up_hours`: Stunden, in denen ein Zähler den Zuwachs einer Lücke nachholt; `coverage`: Anteil der Stunden mit allen Zeilen; `valid_share`: gültige Zeit im Verhältnis zur Periode (`null` bei berechneten Werten); `reason`: `location_missing` (fehlende Erzeugungsstunden ohne Standort) oder `missing_roles`.
- `complete` ist wahr, wenn Erzeugung, Bezug, Einspeisung, Hausverbrauch und jede zugeordnete Batteriegröße `complete` sind.
- `kpis`: `self_consumption` (kWh), `self_consumption_rate` und `autarky` (Anteil 0 bis 1, sechs Nachkommastellen). `reason`: `partial` (über weniger Stunden als die Periode gerechnet), `not_computable`, `no_production`, `no_consumption`.
- Fehler: 422 `invalid_parameter` (unbekannte `period`, unlesbare oder zeitzonenlose Zeit, `from` nicht vor `to`, mehr als 10 000 Perioden oder mehr als 50 000 Stunden im Zeitraum); 503 `statistics_unavailable`.

### `GET /api/v1/battery-candidates`

Alle Messwerte, die in einer Batteriegruppe für einen Akku oder den Shunt stehen können: Ladezustände in Prozent, ohne die der Batteriegruppen selbst. Lesen dürfen es alle angemeldeten Benutzer.

`{"items": [{"soc", "name", "remaining", "capacity", "power", "value", "capacity_value"}]}`: `soc`, `remaining`, `capacity` und `power` (Leistung mit der Richtung „Laden positiv“) sind Entitäts-UIDs, die letzten drei leer, wenn das Gerät sie nicht meldet. `value` und `capacity_value` sind die Werte von jetzt als Text oder `null`.

### `GET /api/v1/battery-groups/{instance}`

Die Ansicht einer [Batteriegruppe](../admin/batteriegruppe.md). Lesen dürfen es alle angemeldeten Benutzer. Zahlen stehen als Text, was fehlt, ist `null`.

- `name`, `soc` (%), `remaining` und `capacity` (Ah) der ganzen Gruppe
- `reference`: `{name, value}` des Shunts oder `null` ohne Vergleich; `deviation`: Shunt minus Akkus in Prozentpunkten
- `level`: `ok`, `hint` oder `warning`, `level_since`: Zeitpunkt des letzten Wechsels
- `gaps`: was die Rechnung aufhält, je Eintrag `name` (`null`: Gerät nicht mehr vorhanden), `gap` (`missing`, `invalid`, `old`, `implausible`) und `since`
- `batteries`: je Akku `name`, `soc`, `remaining`, `capacity`, `capacity_typed` (eingetragen statt gemeldet), `cell_delta` (V) und `measured_at`
- Fehler: 404 `not_found` (keine Batteriegruppe mit dieser Kennung); 503 `setup_unavailable`

### `GET /api/v1/storages`

Der Speicher der Anlage, wie ihn die Seite „Auswertung“ für jetzt zeigt. Lesen dürfen es alle angemeldeten Benutzer. Zahlen stehen als Text, was fehlt, ist `null`. Die Statistik braucht es nicht.

```json
{
  "items": [
    {
      "entity_id": "sensor.bank_soc", "name": "Victron-Speicher", "soc": "68.0", "power_w": "850",
      "remaining": "272.00", "capacity": "400.00", "measured_at": "2026-12-28T13:04:30+00:00",
      "group": {
        "instance": "bank", "level": "warning", "level_since": "2026-12-28T12:35:00+00:00",
        "reference_name": "SmartShunt", "reference": "81.0"
      }
    }
  ],
  "candidates": 0, "suggest_group": false, "counted": true
}
```

- `items`: die Ladezustände mit der Rolle `battery_level`, sonst die Batteriegruppen, sonst der einzige Ladezustand. Zusammengerechnet wird nie.
- `power_w` ist beim Laden positiv; `remaining` und `capacity` in Ah; `group` nur bei einer Batteriegruppe.
- `candidates`: Zahl der Ladezustände, wenn sich nicht entscheiden lässt, welcher der Speicher ist (`items` ist dann leer), sonst 0. `suggest_group`: Mehrere davon sind einzelne Akkus.
- `counted` ist falsch, wenn ein Speicher eine Leistung meldet, aber keine Entität Laden oder Entladen an die Bilanz liefert.
- Fehler: 503 `setup_unavailable`

### `GET /api/v1/storages/curve`

Der Ladezustand derselben Speicher über einen lokalen Tag. `date` (`JJJJ-MM-TT`): Vorgabe heute am Ort der Anlage.

`{"date", "zone", "start", "items": [{"entity_id", "name", "slot_seconds", "values", "lowest", "highest"}]}`

- `values`: ganze Prozent je Schritt ab `start`, `null` bei weniger als der halben Zeit mit gültigen Werten; leer, wenn es für den Tag nichts gibt. `slot_seconds` ist 900 (aus Rohwerten) oder 3600 (aus der Statistik, wenn die Rohwerte gelöscht sind).
- `lowest` und `highest`: `{"value", "at"}`, `at` ist der Beginn des ersten Schritts mit diesem Wert, oder `null`.
- Fehler: 422 `invalid_parameter` (unlesbares Datum, Datum in der Zukunft oder vor 2000); 503 `setup_unavailable`

### `GET /api/v1/balance/view`

Eine Ansicht der Seite „Auswertung“: ein lokaler Tag, Monat oder ein lokales Jahr mit Summe, Reihe, Tageskurve, Beitrag je Gerät und Hinweisen. Lesen dürfen es alle angemeldeten Benutzer.

| Parameter | Bedeutung |
| --- | --- |
| `span` | `day`, `month` oder `year`; Vorgabe `day`. |
| `date` | Ein lokaler Tag im gewünschten Zeitraum, `JJJJ-MM-TT`. Vorgabe: heute am Ort der Anlage. |

```json
{
  "span": "day", "date": "2026-12-27", "today": "2026-12-27", "zone": "Europe/Berlin",
  "start": "2026-12-26T23:00:00Z", "until": "2026-12-27T13:00:00Z",
  "first_day": "2026-11-21",
  "plausible": true,
  "total": { "start": "2026-12-27", "hours": 14, "values": { "...": "..." }, "kpis": { "...": "..." } },
  "items": [ { "start": "2026-12-26T23:00:00Z", "hours": 1, "...": "..." } ],
  "compared": { "pv_production": "7.8", "grid_import": "19.8", "grid_export": "6", "house_consumption": "21.6" },
  "curve": { "slot_seconds": 900, "values": { "pv_production": ["0", "0", null, "412"] } },
  "sources": [
    {
      "quantity": "grid_export", "device_uid": "meter:1EMH…", "entity_id": "sensor.netz_obis_1_0_2_8_0_255",
      "kind": "counter", "energy_kwh": "6", "whole_kwh": true
    }
  ],
  "hints": [ { "code": "coarse_meter", "params": {} } ]
}
```

- `date` ist der erste Tag der Ansicht, `today` der heutige Tag am Ort der Anlage (`location.timezone`, sonst UTC). Gezählt werden nur volle Stunden: `until` ist die letzte volle Stunde oder das Ende des Zeitraums. `first_day` ist der erste Tag mit Daten (`null` ohne Daten); Stunden davor gelten nicht als fehlend.
- `total` und jeder Eintrag von `items` haben die Form eines Eintrags von `/balance`; `items` sind Stunden, Tage oder Monate. `total` ist `null`, solange es keine volle Stunde gibt.
- Anders als `/balance` zählt diese Antwort die Lücke eines Zählers und die Stunde, die ihren Zuwachs nachholt, als einen Block: für alle Größen, wenn ihn alle kennen, sonst für keine berechnete. `until` rückt erst weiter, wenn die Stunde vollständig gespeichert ist (`flush_seconds` und 30 s).
- `compared`: Summen nur über die Stunden, in denen Erzeugung, Netz und Akku alle bekannt sind, samt dem daraus folgenden Verbrauch; nur diese Zahlen lassen sich gegeneinander aufrechnen (leer: keine solche Stunde).
- `curve` gibt es nur bei `day` und nur, solange Rohwerte des Tages gespeichert sind: Mittel über 15 Minuten in W ab `start`, `null` bei weniger als der halben Zeit mit gültigen Werten. Enthalten sind nur Größen, deren Geräte alle eine Leistung melden.
- `sources`: was jedes Gerät beiträgt (`energy_kwh` `null`: zählt mit, hat aber keine Werte). `whole_kwh`: Der Zähler bewegt sich nur in ganzen Kilowattstunden.
- `hints`, das Wichtigste zuerst: `missing_role` {`quantity`}, `not_measured_then` {`quantity`}, `export_exceeds` {`export`, `available`, `tolerance`} (mehr eingespeist als erzeugt und entladen), `negative_house` {`house`, `tolerance`}, `coarse_meter`, `location_missing`, `missing_hours` {`hours`}, `catch_up` {`hours`}. Zahlen stehen als Text in kWh. Bei `export_exceeds` und `negative_house` ist `plausible` falsch: Eigenverbrauch und Autarkie sind dann nicht brauchbar.
- Fertige Ansichten bleiben im Arbeitsspeicher: abgeschlossene Zeiträume, bis sich Zuordnung, Standort oder Statistik ändern, das laufende Jahr 15 Minuten, Monat und Tag 60 Sekunden.
- Fehler: 422 `invalid_parameter` (unbekannter `span`, unlesbares Datum, Datum in der Zukunft oder vor 2000); 503 `statistics_unavailable`.

### `GET /api/v1/balance/now`

Die Momentanbilanz aus den aktuellen Zuständen, in W.

```json
{
  "complete": false,
  "values": {
    "pv_production": { "power_w": "2140", "status": "valid", "origin": "measured" },
    "grid_import": { "power_w": null, "status": "not_available", "origin": "measured" },
    "grid_export": { "power_w": null, "status": "not_available", "origin": "measured" },
    "battery_charge": { "power_w": null, "status": "not_assigned", "origin": "measured" },
    "battery_discharge": { "power_w": null, "status": "not_assigned", "origin": "measured" },
    "house_consumption": { "power_w": null, "status": "not_computable", "origin": "calculated" }
  }
}
```

- `status`: `valid`; `not_computable` (eine zugeordnete Entität hat keinen gültigen Zustand); `not_available` (ein Gerät der Größe liefert nur Zähler, keine Leistung, zum Beispiel ein Netzzähler ohne 16.7.0); `not_assigned`.
- Je Gerät zählt die beste Leistung der Größe, auch wenn für die Energie ein Zähler desselben Geräts zählt. `grid_power` liefert Bezug (positiv) und Einspeisung (Betrag des negativen Werts).
- Fehler: 503 `statistics_unavailable` (ohne Statistik gibt es auch keine Momentanbilanz).

### `GET /api/v1/balance/assignment`

Welche Entität welche Größe liefert, und was die Bilanz unvollständig macht.

```json
{
  "missing_roles": ["grid_export"],
  "quantities": {
    "pv_production": [
      {
        "entity_id": "sensor.sgi_1_ac_power", "device_uid": "schueco_inverter:SN4711",
        "integration": "sgi", "role": "pv_production", "role_source": "profile",
        "kind": "power", "unit": "W"
      }
    ],
    "grid_import": [ { "entity_id": "sensor.netz_obis_1_0_1_8_0_255", "...": "..." } ],
    "grid_export": [],
    "battery_charge": [],
    "battery_discharge": [],
    "house_consumption": []
  },
  "findings": [
    { "code": "possible_double_count", "entity_id": "sensor.hybrid_pv", "device_uid": "…", "detail": "battery_charge,battery_discharge" },
    { "code": "role_rejected", "integration": "netz", "device_key": "…", "point": "obis_1_0_16_7_0_255", "reason": "role_class_mismatch" }
  ]
}
```

- `kind`: `counter` oder `power`; `integration`: die Instanz, die das Gerät in diesem Lauf angemeldet hat (`null`, solange keine).
- Befunde: `unit_unconvertible` (Einheit nicht nach kWh umrechenbar, die Entität zählt nicht), `possible_double_count` (Hinweis), `role_rejected` mit `reason` `role_class_mismatch` oder `sign_convention_mismatch`, `role_point_unknown`, `role_device_unknown` (Rolle für ein Gerät, das die Integration nicht angemeldet hat; `point` ist leer), `source_not_present` (`entity_id`, `device_uid`: das Gerät hat in diesem Lauf keine Integration angemeldet).
- Fehler: 503 `statistics_unavailable`.

### `GET /api/v1/balance/closings`

Die festgeschriebenen Tagesabschlüsse der Energiebilanz (siehe „Tagesabschlüsse“ in der Betriebsanleitung), `{"items": [...]}`, nach Tag und Version aufsteigend. Sie liegen in `closings.db` und sind auch bei abgeschalteter Statistik lesbar (dann entstehen keine neuen).

Parameter: `from` und `to` (Tage `YYYY-MM-DD`, Ortstage; Vorgabe: die letzten 30 Tage bis heute), `versions=latest|all` (Vorgabe `latest`: je Tag die neueste Version), `format=json|csv` (Vorgabe `json`). Höchstens 3660 Tage.

```json
{
  "items": [
    {
      "day": "2026-11-20", "version": 2, "latest": true,
      "closed_at": "2026-11-21T09:10:00Z", "reason": "late_data", "zone": "Europe/Berlin",
      "start": "2026-11-19T23:00:00Z", "end": "2026-11-20T23:00:00Z",
      "roles": { "pv_production": ["sensor.sgi_1_ac_power"], "grid_import": ["sensor.netz_bezug"] },
      "hours": 24, "complete": true,
      "values": { "pv_production": { "energy_kwh": "24.500000000", "status": "complete", "...": "..." } },
      "kpis": { "autarky": { "value": "0.5", "reason": null } }
    }
  ]
}
```

- `reason`: `closed` (Version 1), `late_data` (das Ergebnis des Tages hat sich durch nachgelieferte Werte geändert), `roles_changed` (die Rollenzuordnung hat sich geändert). `latest` ist wahr bei der neuesten Version des Tages.
- `roles` nennt je Größe die Entitäten, die in diese Version eingingen. `hours`, `complete`, `values` und `kpis` haben die Form eines Eintrags von `/api/v1/balance` mit `period=day`.
- `format=csv`: UTF-8, Komma, Punkt als Dezimaltrenner, Kopfzeile englisch, eine Zeile je Tag und Version; Antwort `text/csv` mit `Content-Disposition: attachment; filename="closings.csv"`. Spalten: `day,version,closed_at,reason,complete,hours`, je Größe `<größe>_kwh` und `<größe>_status`, dann `self_consumption`, `self_consumption_reason`, `self_consumption_rate`, `self_consumption_rate_reason`, `autarky`, `autarky_reason`. Zeilenende `\r\n`; Zahlen ohne Exponent (`0.000000000`), Kennzahlen können negativ sein; ein fehlender Wert ist eine leere Zelle; die Rollen stehen nicht im CSV.
- Fehler: 422 bei ungültigen Parametern (`from` nach `to`, mehr als 3660 Tage, kein Datum der Form `YYYY-MM-DD` (auch keine Wochendaten), unbekanntes Format), 503 `closings_unavailable` ohne `closings.db`.

### `GET /api/v1/balance/closings/{day}`

Ein Tag. Parameter: `version=<n>|latest|all` (Vorgabe `latest`), `format=json|csv`. Antwort JSON: ein Eintrag wie oben, bei `version=all` `{"items": [...]}` mit allen Versionen. Fehler: 404 `unknown_closing` (Tag oder Version unbekannt), 422 (kein Datum, `version` kleiner als 1 oder kein Wort/Zahl), 503 `closings_unavailable`.

### `GET /api/v1/plugins`

Alle gefundenen Plugins, `{"items": [...]}`, auch abgelehnte.

```json
{
  "id": "example_service",
  "version": "0.1.0",
  "kind": "service",
  "name_key": "plugin.example_service.name",
  "name_en": "Example service",
  "accepted": true,
  "problems": [],
  "warnings": []
}
```

`name_key` ist eine Zeichenkette oder `null` (Plugin ohne lesbares Manifest); dann ist auch `name_en` `null`. `kind` ist `protocol`, `device`, `service` oder `export`. `problems` und `warnings` sind Problemobjekte; ein abgelehntes Plugin hat `accepted: false` und mindestens ein Problem. Ist das Manifest nicht lesbar, sind `version` und `kind` leere Zeichenketten.

### `GET /api/v1/integrations`

Alle konfigurierten Instanzen, `{"items": [...]}`.

```json
{
  "id": "wetter_garten",
  "plugin": "example_service",
  "state": "retrying",
  "attempts": 2,
  "next_retry_in": 10.0,
  "problem": {
    "code": "setup_timeout",
    "params": { "seconds": "30" },
    "message": "Setup did not finish within 30 s."
  },
  "issues": [],
  "counters": {},
  "editable": true,
  "feedback": null,
  "attachment": "unknown",
  "link": null,
  "title": "",
  "expects_device": true,
  "profile_file": "",
  "profile_newer": false,
  "profile_check_state": "not_required",
  "value_problems": []
}
```

`feedback` sagt, worüber eine Rückmeldung zu dieser Instanz berichtet: `profile` (das Profil, mit dem sie liest, geprüft oder nicht), `message` (ein mitgeliefertes Plugin, das sein Gerät selbst empfängt) oder `null`. `attachment` sagt, wie das Gerät angeschlossen ist: `serial` (Ressource `serial` oder `serial_stream`), `network` (`tcp`, `http`, `mqtt`, `multicast`), `bluetooth` oder `unknown` (ohne Ressource). `link` nennt die Einstellungen dieses Anschlusses für einen Bericht: immer `adapter` (das Protokoll), bei einer seriellen Leitung `baudrate`, `bytesize`, `parity` und `stopbits`, bei `tcp` und `http` den `port`, dazu `address`, wenn die Geräteadresse eine Zahl mit höchstens drei Stellen ist. Netzwerkadresse und Gerätepfad stehen nie darin; ohne Ressource ist `link` `null`. `profile_file` nennt die Profildatei des Geräts unterhalb des Konfigurationsverzeichnisses (leer: das Gerät hat keine), `profile_newer` ist `true`, wenn sich das Profil des Plugins seit dem Anlegen der Datei geändert hat. `profile_check_state` ist `not_required`, `confirmed`, `firmware_changed`, `unconfirmed` oder `modified` (die Datei wurde geändert: gelesen ohne Bestätigung, nie geschrieben).

`value_problems` ist nur bei berechneten Werten (Plugin `computed`) gefüllt, auch für Geräte aus der YAML-Datei: je betroffenem Wert `{point, code, message}` (Meldung in der Sprache der Plattform), warum er kein Ergebnis hat oder nie eines haben wird: `source_missing` (eine Quelle gibt es nicht (mehr); auch wenn der Wert mit Ersatzwert oder `sum()` weiter ein Ergebnis liefert), `cycle`, `resetting_inputs`, `counter_replacement` (der Ersatzwert wird nicht verwendet), `formula_invalid`, `unknown_name`, `duplicate_input`, `no_inputs`, `unknown_entry`, `unit_not_allowed`, `behavior_needs_counter`, `failed`. Eine Quelle, die nur gerade keinen Wert hat, steht nicht darin. Die Kennzeichnung eines unvollständigen Ergebnisses ist das Flag `substituted` des Zustands.

`title` ist der Name, den der Benutzer dem Gerät gegeben hat (sonst leer). `expects_device` ist `true` bei Geräten und Diensten: Hat eine solche Instanz noch kein Gerät in `/api/v1/devices`, hat es noch nie geantwortet; die Geräteliste zeigt sie trotzdem.

`editable` ist `true`, wenn die Instanz in der aktiven Konfigurationsversion steht und sich über `PATCH`/`DELETE` ändern oder entfernen lässt; Instanzen, die nur in der YAML-Datei stehen, sind `false`.

`state` ist einer von `rejected`, `config_invalid`, `starting`, `running`, `retrying`, `failed`, `stopped`. `next_retry_in` (Sekunden) und `problem` sind `null`, wenn nichts ansteht. `issues` listet Fehler in den Einstellungen der Instanz; der `path` ist relativ zu den Einstellungen der Instanz, nie wird ein Wert genannt. `counters` enthält die Zähler einer laufenden Instanz, sofern ihr Plugin welche führt (sonst `{}`); der Exporter `mqtt_export` meldet `sent`, `coalesced`, `dropped`, `send_errors` und `pending`. `homeassistant_mqtt` meldet dieselben und dazu `descriptions` (gesendete Beschreibungen) und `unavailable` (als nicht verfügbar gemeldete Entitäten).

### `GET /api/v1/logs`

Die letzten Einträge des Log-Ringpuffers (siehe `logging.ring_buffer_size`).

| Parameter | Bereich | Vorgabe | Bedeutung |
| --- | --- | --- | --- |
| `after` | 0 bis 2^63 − 1 | 0 | nur Einträge mit größerer laufender Nummer `seq` |
| `limit` | 1 bis 2000 | 200 | höchstens so viele Einträge (die neuesten) |
| `level` | `DEBUG`, `INFO`, `WARNING`, `ERROR` | `DEBUG` | Mindeststufe |

Ein Wert außerhalb des Bereichs oder eine Zahl, die sich nicht lesen lässt, ergibt 422 `invalid_parameter` mit dem Namen des Parameters.

```json
{
  "items": [
    {
      "seq": 41,
      "time": "2026-11-17T10:15:30.250000Z",
      "level": "INFO",
      "logger": "confluxius.app",
      "message": "platform ready (mode=normal)"
    }
  ],
  "last_seq": 41
}
```

Die Einträge sind nach `seq` aufsteigend sortiert. `last_seq` ist die höchste Nummer im Puffer, unabhängig von den Filtern; mit `after=<last_seq>` holt man später nur Neues. Der Text `message` ist englisch.

Wurde beim Eintrag eine Ausnahme protokolliert, hat er zusätzlich das Feld `exception`: eine Zeichenkette aus dem Typnamen der Ausnahme, einem Zeilenumbruch und den bereinigten Stapelrahmen (Datei, Zeile, Funktion, Quelltextzeile). Der Text der Ausnahme steht nie darin.

```json
{
  "seq": 42,
  "time": "2026-11-17T10:16:02.100000Z",
  "level": "ERROR",
  "logger": "confluxius.app",
  "message": "cannot stop group web: RuntimeError",
  "exception": "RuntimeError\n  File \"/opt/confluxius/app.py\", line 6, in <module>\n    try: _stop_web()\n         ^^^^^^^^^^^\n  File \"/opt/confluxius/app.py\", line 5, in _stop_web\n    raise RuntimeError(\"...\")"
}
```

### `GET /api/v1/series`

Die Reihen (Preise, Prognosen), die Dienste veröffentlicht haben, je Schlüssel die jüngste Version. Alle Routen dieses Abschnitts verlangen die Rolle `viewer` und sind rein lesend; veröffentlicht wird nur durch Plugins (Plugin-API 0.14.0). Ein Schlüssel hat die Form `<Instanzkennung>/<name>`, etwa `awattar/price`.

```json
{
  "items": [
    {
      "key": "awattar/price",
      "version": 2,
      "created_at": "2026-11-23T13:00:00Z",
      "resolution_seconds": 3600,
      "unit": "ct/kWh",
      "point_count": 24,
      "first": "2026-11-23T14:00:00Z",
      "last": "2026-11-24T13:00:00Z",
      "versions": 2
    }
  ]
}
```

`first` und `last` sind die Anfänge des ersten und des letzten Punkts (ein Punkt gilt von seinem Anfang bis zur Auflösung später). `versions` ist die Zahl der gespeicherten Versionen; ältere räumt die Plattform nach `storage.series.keep_days` (Vorgabe 90 Tage) auf, die jüngste Version bleibt immer. Eine neue Version entsteht nur, wenn sich Punkte, Auflösung oder Einheit ändern. Ist der Speicher abgeschaltet oder gestört, antworten alle drei Routen mit 503 `series_unavailable`. Im Block `series` von `GET /health` steht dann `null` (abgeschaltet mit `storage.series.enabled: false`) oder `{"available": false}` (`series.db` ließ sich nicht öffnen).

### `GET /api/v1/series/{instance}/{name}`

Eine Version mit ihren Punkten; ohne Angabe die jüngste.

```json
{
  "key": "awattar/price",
  "version": 2,
  "created_at": "2026-11-23T13:00:00Z",
  "resolution_seconds": 3600,
  "unit": "ct/kWh",
  "points": [{"start": "2026-11-23T14:00:00Z", "value": "12.50"}]
}
```

Parameter (alle zusammen mit der Anmeldung wie jede Leseroute):

| Parameter | Bedeutung |
| --- | --- |
| `version` | eine bestimmte Version (ganze Zahl); eine unbekannte Version ist 404 `series_not_found` |
| `as_of` | der Stand zu diesem Zeitpunkt: die Version mit der neuesten Erstellzeit nicht nach dem Zeitpunkt (ISO-8601 mit Zone, am einfachsten `…Z`; ein Pluszeichen im Zeitzonenversatz darf als `%2B` kodiert sein; ein Leerzeichen an dieser Stelle, zu dem ein unkodiertes `+` in der Query wird, gilt als `+`); die Zeit wird auf ganze Sekunden verglichen, denn auch die Erstellzeit einer Version ist auf ganze Sekunden gespeichert (`as_of` mit Sekundenbruchteilen findet daher unter Umständen eine Version, die bis zu einer Sekunde später entstand); davor gab es noch keine Version: 404 |
| `from`, `to` | nur Punkte mit Anfang in `[from, to)` (ISO-8601 mit Zone); `from` nach `to` ist 422 |

`version` und `as_of` zugleich sind 422 `invalid_parameter` (`name: as_of`); eine Zeit ohne Zone oder ein Text, der keine Zeit ist, ebenso. Werte sind Dezimaltext. Ein unbekannter Schlüssel und ein Schlüssel, der nicht dem Muster entspricht (`instance` Kleinbuchstaben, Ziffern und Unterstrich; `name` höchstens 64 Zeichen), sind 404 `series_not_found`.

### `GET /api/v1/series/{instance}/{name}/versions`

Die gespeicherten Versionen eines Schlüssels, neueste zuerst: `{items: [{key, version, created_at, resolution_seconds, unit, point_count, first, last}]}`. `limit` (Vorgabe 50, höchstens 500; ein größerer Wert wird auf 500 begrenzt, 0 und Nichtzahlen sind 422). Ein unbekannter Schlüssel ist 404.

### `GET /api/v1/ui/start`

Öffentlich, ohne Anmeldung. Liefert, was die Oberfläche vor der Anmeldung braucht: `{language, language_explicit, setup_pending, setup_local, version, restart_available, install_kind}`, dazu, nur für Anfragen vom Rechner selbst und nur solange `setup_pending` gilt, `restore: {confirmed, failed, applied}` (eine bestätigte Wiederherstellung wartet auf den Neustart; Grund des letzten Fehlschlags oder `null`; `applied`: eine Sicherung ohne Benutzer wurde eingespielt). `language` ist die Sprache der Plattform (ohne gespeicherte Wahl die Systemsprache), `language_explicit` ist `true`, wenn sie gespeichert wurde (ein `language` in der YAML-Datei wird ignoriert), und `false`, wenn es nur die Vorgabe ist (dann darf eine Oberfläche der Sprache des Browsers folgen; die Weboberfläche tut das), `setup_pending` heißt „es gibt noch keinen Benutzer“, `setup_local` „diese Anfrage darf die Ersteinrichtung machen“ (vom Rechner selbst, oder bei `web.setup_from_network` aus dem Heimnetz). `restart_available` heißt „die Plattform läuft als Dienst und startet nach einem Neustart-Aufruf wieder“ (siehe `POST /api/v1/system/restart`). `install_kind` sagt, wie die Plattform eingerichtet ist: `service` (systemd, aktualisieren mit `confluxius-update`), `container` (Docker-Image, aktualisieren durch ein neues Image) oder `other` (aus den Quellen). Mehr gibt der Endpunkt nicht preis.

### Wiederherstellen in der Ersteinrichtung: `/api/v1/restore`

Eine Sicherungsdatei einspielen, solange es keinen Benutzer gibt. Alle Routen verlangen, dass die Anfrage vom Rechner selbst kommt (oder, mit `web.setup_from_network`, aus dem Heimnetz; sonst 403 `setup_not_local`), und den Einmalcode im Kopf `X-Setup-Code` (sonst 401 `setup_code_invalid`); er steht nie in der Adresse. Sobald ein Benutzer existiert: 409 `already_set_up`. Im Diagnosemodus 503 `restore_unavailable`.

| Route | Zweck |
| --- | --- |
| `GET /api/v1/restore` | `{state, problem, info, restart_available}` |
| `PUT /api/v1/restore/file` | Die Datei als Körper (`application/octet-stream`, bis 4 GB), 201. Ersetzt eine frühere. |
| `POST /api/v1/restore/check` `{password}` | Prüft im Hintergrund, 202. Das Passwort wird nicht gespeichert. |
| `POST /api/v1/restore/confirm` | Merkt das Geprüfte zum Einspielen vor, 202 `{restarting}`. Bei `true` beendet sich die Plattform und der Dienst startet sie neu, bei `false` muss man das selbst tun. |
| `DELETE /api/v1/restore` | Verwirft Hochgeladenes, Prüfung und Vormerkung, 204. Hat das Einspielen schon begonnen und ist nicht beendet, 409 `restore_unfinished`. |

`state`: `idle`, `uploading`, `uploaded`, `checking`, `checked`, `confirmed`. `problem` nennt, warum die letzte Prüfung abgelehnt hat: `password_wrong` (die Datei bleibt, nur das Passwort erneut schicken), `not_a_backup`, `version_too_new`, `schema_too_new`, `no_space`, `damaged`, `restore_failed`. `info` (bei `checked` und `confirmed`): `{created, version, databases, missing, configuration, secrets, operators}`. Fehler: 409 `restore_busy`, 409 `restore_nothing`, 409 `restore_unfinished`, 413 `too_large`, 507 `no_space`, 500 `restore_failed` (die Bestätigung ließ sich nicht speichern), 400 `upload_interrupted`, 422 `invalid_parameter`. Während eine bestätigte Wiederherstellung wartet, lehnt `POST /auth/setup` mit 409 `restore_pending` ab.

### `GET /api/v1/config/master`

Rolle `viewer`. Die Stammdaten: `{revision, restart_required, sections: {name, language, location, device_order}}`. Jeder Abschnitt ist `{value, source, editable}`; `source` ist `yaml` oder `ui`, `editable` ist `false`, wenn der Abschnitt in der YAML-Datei steht. `location` ist `{latitude, longitude, elevation, timezone}`. `device_order` ist die Reihenfolge der Gerätearten in der Geräteliste, eine Liste von Plugin-Namen (leer: keine eigene). `revision` ist die Nummer der aktiven Konfigurationsversion (`null`, solange es keine gibt).

### `PUT /api/v1/config/master`

Rolle `operator`. Körper `{base_revision, values}`; `values` enthält mindestens einen der Abschnitte `name`, `language`, `location`, `device_order` (höchstens 256 Plugin-Namen, jeder einmal; `[]` setzt die Reihenfolge zurück). Die Plattform legt eine neue Konfigurationsversion an und aktiviert sie; Name, Sprache, Standort und Reihenfolge **gelten sofort** (Antwort `restart_required: false`). Plugins, die den Standort der Anlage nutzen, werden dafür kurz neu gestartet. `restart_required` ist `true`, wenn schon vorher eine andere Änderung auf einen Neustart gewartet hat oder die Übernahme gescheitert ist (im Log `master_data_not_applied`). Scheitert erst danach der Neustart der Plugins im Hintergrund, steht `plugins did not take over the new location` im Log, und die Plattform meldet ab dann „Neustart nötig“. Fehler: 409 `stale_revision` (die Version ist inzwischen eine andere, `params.active` nennt sie), 409 `section_owned_by_yaml`, 422 `invalid` (mit `issues: [{path, code, params, message, hint}]`, etwa `location_incomplete`, `timezone_unknown`), 422 `invalid_parameter` (falsche Form), 503 `config_unavailable`.

### `GET /api/v1/config/timezones`

Rolle `viewer`. `{items: [Name, ...]}`, die gültigen IANA-Zeitzonen.

### `GET /api/v1/setup/plugins`

Rolle `viewer`. Die Einrichtungsformulare der Plugins, die der Assistent einrichten kann (Geräte und Dienste), in der Sprache der Plattform: `{items: [{id, kind, category, name, description, setup, form, suggested_roles, profiles}]}`. `kind` ist `device` oder `service`. `setup` ist die Deklaration des Plugins: `{attachment: {kinds, adapter, defaults, shared, default_port, tls, auth, tcp_modes: [{key, adapter, serial_bus, label, default_port}], presets: [{key, label, host, port, tls}], multicast?: {group, port}}, steps}`; `kinds` sind `none`, `serial_stream`, `serial`, `network`, `tcp`, `multicast` und `bluetooth` (bei Exportzielen `broker` oder `server`, siehe unten), `steps` die Schritte des Assistenten in der Reihenfolge des Plugins (`profile`, `connection`, `detect`, `address`, `test`, `name`, `form:<schlüssel>`; `summary` hängt die Oberfläche an). Plugins ohne gültige Deklaration stehen nicht in der Liste (der Grund steht einmal im Log). `form` ist eine Liste von Schritten `{key, title, fields}`; jedes Feld ist `{name, kind, required, default, minimum, maximum, choices, label, help, secret, visible_when}` (Felder vom Typ `object` tragen `fields`, vom Typ `list` ein `item`). `suggested_roles` ordnet Messpunkten eine Rolle vor (etwa `grid_import`), leer, wenn das Plugin nichts vorschlägt.

Mit `?kind=export` liefert dieselbe Anfrage statt dessen die **Exportziele**, die sich über die Plattform anlegen lassen (derzeit `mqtt_export`, `homeassistant_mqtt` und `influxdb_export`); ohne den Parameter stehen sie nie in der Liste. Bei den beiden MQTT-Zielen ist `setup.attachment.kinds` `["broker"]` und `default_port` 1883, bei `influxdb_export` `["server"]` und 8086. Die Felder der MQTT-Ziele verteilen sich auf die Formularschritte `target` (`base_topic`) und `advanced`; `include` und `exclude` gehören zu keinem Schritt. Jeder andere Wert von `kind` ist 422 `invalid_parameter` mit `params.name` `kind`.

### `POST /api/v1/setup/test`

Rolle `operator`. Der Verbindungstest des Gerätewizards. Körper `{plugin, resource: {kind, device, adapter?, baudrate?, bytesize?, parity?, stopbits?}, settings, profile?, variant?, address?}` für lokale serielle Anschlüsse oder `{plugin, resource: {kind: "http", host, port?, username?, password?}, settings}` für ein Netzwerkgerät, `{plugin, resource: {kind: "tcp", host, port?, mode}, settings, profile?, variant?, address?}` für Modbus und Ähnliches über das Netzwerk (`mode` ist der Schlüssel einer Betriebsart aus `tcp_modes`), oder `{plugin, preset, settings}` für die Voreinstellung eines Dienstes (dann ohne `resource`). Mit `resource: {id}` fragt der Test über die **bestehende Verbindung** dieser Kennung (`tcp` oder seriell), die ein laufendes Gerät benutzt: Er öffnet keine eigene, und seine Fehler zählen nicht gegen das laufende Gerät. Ist sie gerade nicht offen, ist `problem` `unreachable`; eine unbekannte oder zum Plugin nicht passende Kennung ist 422 `invalid_parameter`. Eine getippte Netzwerkadresse muss im Heimnetz liegen (private IPv4-Bereiche, link-local, unique-local IPv6); Loopback, öffentliche Adressen, `localhost`, Zonen (`%`) und der eigene Webport der Plattform auf einer ihrer eigenen Adressen (jeder Netzwerkschnittstelle, IPv4 wie IPv6) werden abgelehnt (422 `address_not_allowed`, `unsupported_host`, `own_port`; `unreachable`, wenn der Name nicht auflösbar ist), die Verbindung geht an die eine geprüfte Adresse. Voreinstellungen des Plugins werden nicht geprüft. Die Antwort nennt `problem`: `null` nach einem gelungenen Test, bei Geräten sonst `auth_required`, `auth_failed`, `timeout`, `unreachable`, `not_a_device` (auch, wenn das Gerät jedes Register ablehnt) oder `solar_api_disabled` (Fronius), bei Diensten `unauthorized`, `location_not_found`, `location_required`, `appid_required`, `location_invalid`, `rate_limited` oder `service_unavailable`. Serielle Anschlüsse: (`kind` `serial` oder `serial_stream`), `device` muss ein von `GET /system/ports` gemeldeter Anschluss sein. Der Test liest das Gerät einmal wie `--probe`, aber auf einer Wegwerf-Konfiguration mit leerem Datenverzeichnis: nichts davon gelangt in die Konfiguration, die Datenbank oder die Historie der Plattform. Antwort `{ok, problem, state, exit_code, device, identity, entities, items, link}`; `link` nennt die Einstellungen des Anschlusses wie bei [`GET /api/v1/integrations`](#get-apiv1integrations) (es fehlt, wenn die mitbenutzte Verbindung nicht offen ist); `entities` nennt je Messpunkt `{point, value, quality, unit, entity_type, name_text, value_texts, role_default, role_suggested}`; `name_text` und `value_texts` (Code → Text) sind in der Sprache des Benutzers, ein Punkt ohne Beschreibung im Profil heißt nach seinem Schlüssel und hat keine Texte. Die Zeilen eines `profile_check` tragen dieselben `name_text` und `value_texts`. Fehler: 409 `setup_busy` (es läuft schon ein Test oder Mitlesen; beide teilen sich die Anschlüsse), 409 `port_busy` (eine laufende Ressource benutzt den Anschluss), 422 `unknown_port`, `port_denied` (der Dienst darf den Anschluss nicht lesen und schreiben), `unknown_plugin`, `invalid_parameter`, 502 `test_failed`, 504 `timeout`. Ein Gerät, das nicht antwortet, ist **kein** Fehler des Aufrufs: Die Antwort hat dann `ok: false`.

**Broker eines Exportziels.** Körper `{plugin, resource: {kind: "mqtt", host, port?, username?, password?}}` und sonst nichts; `port` fehlt: 1883. Für die Adresse gelten dieselben Regeln wie oben, mit einer Ausnahme für jeden Broker (Exportziel wie Empfangen): `localhost` und `127.0.0.1` sind erlaubt, nur nicht der Webport der Plattform. Die Plattform verbindet, meldet sich an und meldet sich wieder ab; **sie veröffentlicht nichts** und setzt keinen Last Will. TLS gibt es noch nicht. Antwort `{ok, problem}`; `problem` ist `null` oder `unreachable` (keine Verbindung), `auth_required` (der Broker verlangt eine Anmeldung, es wurde keine angegeben), `auth_failed` (die Anmeldung wurde abgelehnt), `refused` (der Broker lehnt aus einem anderen Grund ab) oder `not_a_broker` (unter der Adresse antwortet kein MQTT-Broker). Ein Passwort ohne Benutzername und jeder weitere Schlüssel sind 422 `invalid_parameter`; 409 `setup_busy` wie beim Gerätetest, 502 `test_failed` (kein Protokolladapter). Benutzername und Passwort werden weder gespeichert noch zurückgegeben oder protokolliert.

**Server eines Exportziels (InfluxDB).** Für ein Plugin mit der Anschlussart `server` ist der Körper genau `{plugin, resource: {kind: "http", host, port?}, settings}`; `port` fehlt: die Vorgabe des Plugins (InfluxDB: 8086). Für die Adresse gelten dieselben Regeln wie oben, und die Verbindung geht an die eine geprüfte Adresse (der `Host`-Kopf nennt den eingetippten Namen). Zugangsdaten stehen in `settings`, nie in `resource`; TLS gibt es noch nicht. `include`, `exclude` und jeder weitere Schlüssel sind 422 `invalid_parameter`. Von Einstellungen, die wegen `visible_when` nicht gelten (die Felder der anderen InfluxDB-Version), wird nichts benutzt. Den Test führt das Plugin aus; **es werden keine Werte geschrieben** (InfluxDB: eine leere Schreibanfrage). Antwort `{ok, problem}`; `problem` ist `null`, `unreachable` (keine oder keine rechtzeitige Antwort), `auth_required` (der Server verlangt eine Anmeldung, es wurde keine angegeben), `auth_failed` (die Anmeldung wurde abgelehnt; auch, wenn die falsche InfluxDB-Version gewählt ist), `not_allowed` (angemeldet, aber ohne Recht zu schreiben), `unknown_target` (Datenbank, Aufbewahrungsregel, Organisation oder Bucket gibt es nicht) oder `not_recognized` (die Antwort lässt sich keiner InfluxDB-Antwort zuordnen; eine Ursache wird nur genannt, wenn die Antwort einen Kopf `X-Influxdb-…` trägt). Passen die Einstellungen nicht zum Schema, wird nichts gesendet: `{ok: false, problem: "invalid_settings", issues}`, `issues` wie beim Anlegen (`path` `["integrations", 0, "settings", feld]`, `code`, `params`, `message`, `hint`; ohne eingegebene Werte). Fehler wie beim Broker; 503 `setup_unavailable`, wenn kein HTTP-Adapter geladen ist. Passwort und Token werden weder gespeichert noch zurückgegeben oder protokolliert.

### `GET /api/v1/setup/resources`

Rolle `operator`. Die vorhandenen Verbindungen, soweit der Assistent sie vergleicht, um eine mitzubenutzen: `{items: [...]}`, ohne Zugangsdaten.

- Ohne Parameter die `tcp`-Verbindungen: `{id, host, port, adapter, serial_bus}`.
- `?kind=http` die `http`-Verbindungen: `{id, host, port, adapter, tls}`.
- `?kind=bluetooth` die Bluetooth-Funkmodule: `{id, device}`.
- `?taken=<Kennung>` die belegten Adressen an dieser Verbindung: `{address, id, title}`, `id` und `title` nennen das Gerät. Geräte aus der YAML-Datei zählen mit; eine unbekannte Kennung ergibt eine leere Liste.

### `POST /api/v1/setup/broker/test`

Rolle `operator`. Meldet sich an dem Broker an, von dem ein MQTT-Gerät lesen soll, und wieder ab; veröffentlicht wird nichts. Körper genau `{resource: {kind: "mqtt", host, port?, username?, password?}}`. Adressregeln, Antwort `{ok, problem}` und Fehler wie unter „Broker eines Exportziels“ bei [`POST /api/v1/setup/test`](#post-apiv1setuptest).

### `POST /api/v1/setup/broker/listen`

Rolle `operator`. Hört zehn Sekunden auf einem Themenfilter mit; nichts wird veröffentlicht oder gespeichert. Körper genau `{filter, resource}` (ein eingetippter Broker, wie oben) oder `{filter, id}` (der Broker eines laufenden MQTT-Geräts mit dieser Instanzkennung). `filter` hat höchstens 256 Zeichen.

Antwort `{ok, problem, topics, truncated}`; `truncated` ist `true`, wenn nicht alles Gehörte aufgenommen wurde. Je Thema `{topic, retained, text, type, fields}`: `text` ist der Anfang der Nachricht (höchstens 128 Zeichen, `null`, wenn sie kein lesbarer Text ist), `type` `number` oder `text`, bei JSON `null`; `fields` nennt dann die Felder, aus denen sich ein Wert nehmen lässt (höchstens 50). Fehler: 409 `setup_busy`, 422 `invalid_filter`, `invalid_parameter` und die der Adressprüfung, 404 `not_found` (kein laufendes Gerät mit dieser Kennung), 502 `test_failed`.

### `POST /api/v1/setup/multicast/listen`

Rolle `operator`. Hört fünf Sekunden auf der Multicast-Gruppe eines Plugins mit (Anschlussart `multicast`, etwa SMA Energy Meter) und fragt bei jedem Datagramm die Funktion `identify` des Plugins, wer es gesendet hat. Die Plattform sendet nichts und speichert nichts; der Anschluss wird mit einer laufenden Verbindung geteilt, die dadurch nicht gestört wird. Körper genau `{plugin}`.

Antwort `{items: [{address, label, summary, taken_by}], heard, truncated}`: je erkanntem Absender ein Eintrag (jede Adresse einmal, mit der jüngsten Zusammenfassung, nach Adresse sortiert), `taken_by` ist der Name des Geräts, das diese Adresse schon benutzt (sonst leer), `truncated` ist `true`, wenn mehr als 50 Absender gehört wurden (gezeigt werden 50 der zuerst gehörten, nach Adresse sortiert), `heard` die Zahl aller empfangenen Datagramme (bei `0` kommt nichts an: Multicast am Gerät, Netzwerkschnittstelle des Rechners oder VM prüfen). Fehler: 409 `setup_busy`, 422 `unknown_plugin`, `invalid_parameter` (auch: das Plugin richtet kein Multicast-Gerät ein), 502 `test_failed` (der Anschluss lässt sich nicht öffnen; die Fehlernummer steht im Log).

Der Verbindungstest [`POST /api/v1/setup/test`](#post-apiv1setuptest) nimmt für ein solches Gerät `resource: {kind: "multicast"}` (Gruppe und Port gibt das Plugin vor) oder `resource: {id}` einer vorhandenen Multicast-Verbindung. Beim Anlegen eines Geräts ist `resource: {id, kind: "multicast", group, port, interface?}` erlaubt.

### `POST /api/v1/setup/bluetooth/search`

Rolle `operator`. Sucht zehn Sekunden nach Bluetooth-Geräten in Reichweite, die das Plugin an ihrem Namen erkennt (Anschlussart `bluetooth`, etwa „Batterie über Bluetooth“). Benutzt eine laufende Verbindung dasselbe Funkmodul, wechseln sich beide ab; die Antwort kann dann bis zu 40 Sekunden dauern. Körper genau `{plugin}`.

Antwort `{items: [{address, name, label, profile, signal, taken_by}], others}`: `address` ist die Bluetooth-Adresse, `name` der Name, den das Gerät sendet, `label` Hersteller und Modell, `profile` das passende Profil, `signal` `good` (ab −65 dBm), `fair` (ab −80 dBm) oder `weak`, `taken_by` der Name des Geräts, das diese Adresse schon benutzt (sonst leer). Die stärksten stehen zuerst, höchstens 50. `others` zählt die übrigen Geräte in Reichweite; ihre Namen und Adressen gibt die Plattform nicht aus. Ein Gerät, das gerade mit einem anderen Programm verbunden ist, sendet keinen Namen und fehlt.

Fehler: 409 `setup_busy`, 422 `unknown_plugin`, `invalid_parameter` (auch: das Plugin richtet kein Bluetooth-Gerät ein), 503 `bluetooth_missing` (kein Funkmodul), `bluetooth_service` (der Dienst BlueZ läuft nicht), `bluetooth_off` (ausgeschaltet), `bluetooth_denied` (keine Berechtigung).

Der Verbindungstest [`POST /api/v1/setup/test`](#post-apiv1setuptest) nimmt für ein solches Gerät `resource: {kind: "bluetooth"}` oder `resource: {id}` einer vorhandenen Bluetooth-Verbindung, dazu `address` als Bluetooth-Adresse. `problem` kann zusätzlich `device_not_found`, `connect_failed` oder einer der vier Codes oben sein. Beim Anlegen eines Geräts ist `resource: {id, kind: "bluetooth", device?}` erlaubt; den Adapter setzt die Plattform.

### `POST /api/v1/setup/profile-check`

Rolle `operator`. Stellt die Bestätigung eines ungeprüften Profils an einem Gerät aus; gespeichert wird hier nichts. Körper genau `{plugin, profile, variant, compared, model, firmware}`; `compared` ist die nicht leere Liste der verglichenen Messpunkte ohne Doppelte, alle aus der Variante des Profils. Antwort `{profile_check: {profile, variant, content_hash, model, firmware, confirmed_at, compared}}`; Prüfsumme und Zeit setzt der Server. Diesen Eintrag gibt der Aufrufer beim Anlegen (`integration.profile_check`) oder Ändern (`changes.profile_check`) mit. Fehler: 422 `unknown_plugin`, `invalid_parameter` (auch bei einem Profil, das keine Bestätigung braucht).

### `GET /api/v1/setup/catalog`

Rolle `viewer`. Was sich bei einem berechneten Wert wählen lässt: `{measurement_classes: [{key, units, counter}], units}`. `units: null` bei einer Art heißt: jede Einheit oder keine. `counter` sagt, ob die Art ein Zählerstand sein kann. 503 `setup_unavailable`.

### `POST /api/v1/setup/check`

Rolle `operator`. Prüft den Entwurf eines berechneten Geräts und liefert eine Vorschau. **Ändert nichts.** Körper `{plugin: "computed", id, settings: {values: [...]}}`, `id` ist die Kennung der Instanz (auch einer noch nicht angelegten). Verglichen wird mit dem Eintrag dieser Kennung in der aktiven Konfigurationsversion.

```json
{
  "revision": 49,
  "uids": { "pv": "computed:werte:pv" },
  "findings": [
    { "severity": "hint", "code": "unused_input", "index": 0, "field": "inputs",
      "input": 1, "params": { "name": "b" }, "message": "…", "hint": "…" }
  ],
  "previews": {
    "pv": { "value": "2.23", "incomplete": false, "reason": null }
  }
}
```

`severity` ist `error` (Speichern wird abgelehnt) oder `hint`. `index` ist die Position in `values`, `field` das betroffene Feld, `input` die Position in `inputs`; was nicht passt, ist `null`. Fehler: `formula_invalid` (`params.position`), `unknown_name`, `duplicate_input`, `no_inputs`, `no_values`, `duplicate_key`, `unit_not_allowed`, `unknown_entry`, `behavior_needs_counter`, `cycle` (`params.values`), `resetting_inputs`, `counter_replacement`, `locked` (Art, Einheit oder Zählerart eines gespeicherten Werts geändert, den die Plattform schon angelegt hat), `key_used` (die Kennung eines neuen Werts war für dieses Gerät schon vergeben). Hinweise: `unused_input`, `mixed_units`, `source_missing`, `breaks_other`, `read_by_other`. Passt der Entwurf nicht zum Schema des Plugins, kommen nur dessen Befunde (etwa `required`) und `previews` ist leer.

`previews` nennt je Wertkennung, was er jetzt ergäbe. `value` ist Text wie bei den Zuständen oder `null`; `reason` ist dann `{code, names, message}` mit `waiting` (die genannten Eingänge haben keinen Wert), `source_missing`, `no_result`, `failed` oder dem Fehlercode. Werte, die aufeinander aufbauen, werden mit den Entwurfswerten berechnet. `uids` sind die Quellkennungen, unter denen Werte desselben Entwurfs einander lesen.

Fehler: 422 `unknown_plugin`, `invalid_parameter`; 409 `from_yaml` (Gerät aus der YAML-Datei), `id_taken` (die Kennung gehört einem anderen Plugin); 503 `not_available` und `setup_unavailable`. Prüfungen laufen nacheinander, mit Pausen dazwischen, die mit ihrer Dauer wachsen: Eine Oberfläche prüft erst, wenn die Eingabe kurz ruht, und hat höchstens eine Anfrage offen.

Beim Speichern (`POST`/`PATCH /api/v1/integrations`) gelten dieselben Fehler: 422 `invalid`, `issues[].path` zeigt auf die Stelle (`["integrations", i, "settings", "values", index, field, input]`).

### `POST /api/v1/integrations`

Rolle `operator`. Legt ein Gerät an, **ohne Neustart**. Körper `{base_revision, integration: {id, plugin, settings?, profile?, variant?, entities?, enabled?, connection: {resource, address?}}, resource?: {id, kind, device, adapter?, baudrate?, bytesize?, parity?, stopbits?}}`. Ohne `resource` nutzt die Instanz eine vorhandene Ressource (zweiter Wechselrichter am selben Bus). Benutzt dort schon ein anderes Gerät dieselbe `address`, ist das 422 `invalid` mit dem Befund `address_taken` (`params`: `address`, `device`) am Pfad `["integrations", i, "connection", "address"]`; dasselbe gilt, wenn ein `PATCH` die Adresse ändert. Die Plattform prüft die gesamte Konfiguration, legt eine neue Version an und aktiviert sie, öffnet die Ressource und startet die Instanz. Scheitert der Start, wird alles zurückgenommen (Antwort mit `rolled_back: true`).

Erfolg 201: `{ok: true, state, revision, restart_required}`; `restart_required` ist nur dann `true`, wenn schon vorher eine andere Änderung auf den Neustart wartete. Fehler: 409 `stale_revision` (`params.active`), 409 `id_taken`, 409 `resource_busy`, 422 `invalid` (mit `issues`), 422 `invalid_parameter`, 502 `start_failed`, `resource_unavailable`, `device_profile_invalid` und `device_profile_unwritable` (die Profildatei des Geräts; zurückgenommen, `params.cause`), 503 `config_unavailable` und `not_available`. Das Antwortgerüst der Fehler bleibt `{error: {code, params, message}}`; `issues` und `rolled_back` kommen hinzu. Geheimnisse stehen in keiner Antwort.

**Ein Exportziel anlegen.** Derselbe Aufruf, mit eigener Broker-Verbindung je Ziel:

```json
{
  "base_revision": 12,
  "integration": {
    "id": "keller",
    "plugin": "mqtt_export",
    "title": "Broker im Keller",
    "connection": { "resource": "keller_broker" },
    "settings": { "base_topic": "haus/keller" },
    "export_selection": {
      "new_devices": false,
      "devices": { "computed:testwerte": "all" }
    }
  },
  "resource": {
    "id": "keller_broker", "kind": "mqtt", "host": "192.168.1.10", "port": 1883,
    "username": "confluxius", "password": "…"
  }
}
```

`export_selection` ist Pflicht und braucht `new_devices`; `devices` darf nur bekannte Geräte nennen. Die Plattform ergänzt für jedes weitere bekannte Gerät einen Eintrag nach dem Schalter (`"all"` oder `"none"`). Die Verbindung nimmt nur `id`, `kind`, `host`, `port`, `username` und `password`; Adapter, Status-Thema (`<base_topic>/status`) und Client-Kennung setzt die Plattform. Das Passwort steht danach nur in `secrets.yaml`; die Version enthält den Verweis. Wird nichts angelegt, bleibt dort auch keine Zeile zurück. Die Adresse wird wie beim Test geprüft (422 `address_not_allowed`, `unsupported_host`, `own_port`, `unreachable`; 503 `setup_unavailable`). Angelegt wird **ohne** vorherigen Test: Stimmt die Anmeldung nicht, entsteht das Ziel trotzdem, und die Liste zeigt es als nicht verbunden.

**Ein Ziel an einem HTTP-Server anlegen (InfluxDB).** Derselbe Aufruf für ein Plugin mit der Anschlussart `server`:

```json
{
  "base_revision": 13,
  "integration": {
    "id": "influx",
    "plugin": "influxdb_export",
    "title": "InfluxDB im Keller",
    "connection": { "resource": "influx_server" },
    "settings": { "version": 2, "org": "zuhause", "bucket": "confluxius", "token": "…" },
    "export_selection": { "new_devices": true }
  },
  "resource": { "id": "influx_server", "kind": "http", "host": "192.168.1.10", "port": 8086 }
}
```

`export_selection` wie oben. Die Verbindung nimmt nur `id`, `kind` (`http`), `host` und `port`; Zugangsdaten stehen in `settings`, TLS gibt es nur über die YAML-Datei. Adapter, Port (ohne Angabe die Vorgabe des Plugins), die Zahl der Verbindungen (2) und `connection.address` (die Kennung des Ziels) setzt die Plattform. `include` und `exclude` sind 422 `invalid_parameter`. Von Einstellungen, die wegen `visible_when` nicht gelten, wird nichts gespeichert. Falsche Einstellungen sind 422 `invalid` mit `issues` am Feld; Token und Passwort stehen danach nur in `secrets.yaml`.

**Zweites Ziel am selben Server.** Benutzt die aktive Version schon eine Verbindung zu demselben Host und Port (Groß- und Kleinschreibung und ein Punkt am Ende zählen nicht), die nur Ziele dieser Anschlussart benutzen, ohne TLS und eigene Anmeldung ist und mindestens zwei Verbindungen hat, **wird sie mitbenutzt**: Es entsteht keine neue, und `connection.resource` des neuen Ziels zeigt auf sie. Sonst ist es 409 `resource_busy` (dort hängt ein Gerät, oder die Verbindung steht nur in der YAML-Datei). Ist die mitgeschickte Verbindungskennung schon vergeben, nimmt die Plattform die nächste freie (`influx_server_2`). Mit dem letzten Ziel verschwindet auch die Verbindung, außer etwas anderes (etwa ein Eintrag der YAML-Datei) läuft noch auf ihr; dann bleibt sie in der Version. Das gilt ebenso beim Entfernen eines Geräts. `PATCH` mit `address` ist für ein solches Ziel 422 `invalid_parameter`.

Fehler zusätzlich: 422 `invalid_parameter` mit `params.name` `resource` (Form der Verbindung; keine neue Verbindung der Art `mqtt`; `connection.resource` nennt eine andere; ein Gerät bringt eine Broker-Verbindung mit), `integration.export_selection` (fehlt, hat eine falsche Form oder steht bei einem Gerät), `integration.export_selection.devices` (unbekanntes Gerät), `integration.plugin` (ein Export-Plugin, das sich nicht so einrichten lässt), `integration.settings.include` oder `…exclude` (diese Listen gibt es nur in der YAML-Datei). Die Einstellungen eines neuen Ziels werden vor dem Speichern gegen das Formular des Plugins geprüft: Ein Wert, der nicht passt (etwa ein Basisthema mit `/` am Ende oder mit `+` oder `#`), ist 422 `invalid` mit einem Befund am Pfad `["integrations", i, "settings", <Feld>]`. Läge das Status-Thema `<base_topic>/status` auf einem Thema, auf dem Home Assistant selbst spricht (`homeassistant/status`, bei einem Ziel `homeassistant_mqtt` auch sein `birth_topic` und `<discovery_prefix>/status`), ist es der Befund `base_topic_reserved` am Feld `base_topic`. Benutzt am selben Broker schon ein Ziel dasselbe Basisthema, ist die Antwort 422 `invalid` mit dem Befund `base_topic_taken` am Pfad `["integrations", i, "settings", "base_topic"]`.

### `GET /api/v1/integrations/{id}`

Rolle `viewer`. Was ein Dialog von einer Instanz aus der aktiven Konfigurationsversion zeigen und ändern darf: `{id, revision, plugin, title, address, entities, availability, display, device_keys, settings, secrets_set}` (`revision` ist die Version, bei der die Angaben gelesen wurden: der `base_revision` einer folgenden Änderung, damit eine Änderung von anderer Stelle als `stale_revision` auffällt) (`address` die Busadresse oder `null`, `entities` die Überschreibungen, zum Beispiel Rollen, `availability` der gespeicherte Block oder `{}`). `display` ist die gespeicherte Auswahl der angezeigten Werte je Geräteschlüssel (`{<device_key>: [<token>, …]}`; ohne Eintrag gilt die Voreinstellung), `device_keys` die Geräteschlüssel der Geräte, die die laufende Instanz bisher angelegt hat (nur für diese lässt sich `changes.display` setzen). `settings` sind die gespeicherten Einstellungen der Instanz ohne die Felder, die das Schema der Integration als Geheimnis führt, und ohne jeden Verweis `{"$secret": …}`; `secrets_set` nennt sortiert die Namen der Geheimnisfelder, die einen Wert oder Verweis haben (nie den Wert). Ist das Schema der Integration nicht bekannt, sind beide leer, damit kein mögliches Geheimnis herausgegeben wird. Unbekannt oder nur in der YAML-Datei: 404 `not_found`.

### `GET /api/v1/exports`

Rolle `viewer`. Die Exportziele: `{revision, items: [{id, plugin, title, editable, selection, file_filter, state, counters, connection, delivery}]}`, nach `id` sortiert. `revision` ist die aktive Konfigurationsversion, also die `base_revision` einer folgenden Änderung. `editable` ist `false` für Ziele, die nur in der YAML-Datei stehen. `selection` ist der gespeicherte Block `export_selection` (`{new_devices, devices?: {<device_uid>: "all" | "none" | [<Messpunkt>, …]}}`) oder `null`: dann filtert die Plattform nichts. Ein Gerät ohne Eintrag folgt `new_devices`. `file_filter` ist `true`, wenn `include` oder `exclude` des Ziels etwas nennen; sie schränken zusätzlich ein. Einstellungen und Geheimnisse stehen nicht in der Antwort. 503 `config_unavailable`.

`state` ist der Zustand der Instanz wie unter `/api/v1/integrations` (`null`, wenn sie nicht läuft, etwa nach einer Änderung, die auf den Neustart wartet), `counters` ihre Zähler (sonst `{}`). `connection` ist `{peer, connected}` oder `null` ohne laufende Broker-Verbindung: `peer` ist Host oder `host:port` (der Standardport fehlt), `connected` ist erst `true`, wenn der Broker die Anmeldung angenommen hat, und wieder `false`, wenn die Verbindung abbricht. Benutzername und Passwort stehen nicht darin.

`delivery` ist `null`, außer bei einem Ziel, das **aus der Historie** sendet (InfluxDB); dort ist `connection` immer `null`. Den Eintrag gibt es auch, solange das Ziel nicht läuft (etwa bis zum Neustart): Dann ist `state` `null`, `peer` leer und `never_recorded` leer. Ein Eintrag, dessen Plugin nicht gefunden wird, steht gar nicht in der Liste. Sonst: `{state, cause, last_success, backlog_age_seconds, gap, peer, never_recorded, never_recorded_total}`.

- `state`: `null`, wenn die Instanz nichts über sich sagt (sie läuft nicht; das ist nicht `ok`), sonst `starting` (noch nichts geschrieben, kein Fehler), `ok`, `unreachable`, `login_refused`, `unknown_target`, `too_large`, `rejected`, `all_refused`, `history_off`, `resource_credentials` oder `unknown` (etwas, das die Plattform nicht kennt).
- `cause`: ein kurzer Code (`[a-z0-9_]`, höchstens 40 Zeichen) oder leer. Antworttexte des Servers stehen nie darin.
- `last_success`: Zeit des letzten angenommenen Pakets (ISO 8601 mit Zeitzone) oder `null`; nach einem Neustart leer, bis wieder etwas geschrieben ist.
- `backlog_age_seconds`: Alter der ältesten noch nicht angenommenen Daten in Sekunden oder `null` ohne Rückstand.
- `gap`: `[von, bis]` eines Zeitraums, den die Historie schon gelöscht hatte, bevor er gesendet war, oder `null`.
- `peer`: Adresse des Servers wie bei `connection.peer`.
- `never_recorded`: höchstens 50 Werte `{uid, name}`, nach Name sortiert, die das Ziel bekäme, die die Historie aber nach ihren Regeln nie speichert (`strategy: never`) und die deshalb nie ankommen; `never_recorded_total` ist die Gesamtzahl. Abgewählte, abgeschaltete und entfernte Werte fehlen; ist die Historie aus, ist die Liste leer (dann sagt es `state`).

### `GET /api/v1/outputs`

Rolle `viewer`. Die Ausgänge aller Geräte, mit `?device=<uid>` nur die eines Geräts (eine unbekannte Kennung ergibt eine leere Liste): `{control_active, items: [...]}`, sortiert nach `instance`, `device_key`, `key`. Aufgeführt sind die Ausgänge, die die Plattform gerade kennt (jeweils unter der Instanz, der das Gerät gehört), und dazu gespeicherte Einstellungen, zu denen sie keinen Ausgang kennt.

```json
{
  "device_uid": "shelly:abc123",
  "device_key": "abc123",
  "instance": "shelly_hof",
  "key": "relay_0",
  "kind": "switch",
  "editable": true,
  "attached_choices": ["light", "socket", "door", "other"],
  "settings": {"allowed": true, "attached": "door", "confirm": true, "name": "Garagentor"},
  "withdrawn": false,
  "blocked": null,
  "values": [
    {"entity_id": "switch.beispiel_relais", "point": "relay_0", "entity_type": "switch", "action": "state", "writable": true},
    {"entity_id": "button.beispiel_relais_ausloesen", "point": "relay_0_pulse", "entity_type": "button", "action": "pulse", "writable": true}
  ]
}
```

- `kind`: `switch`, `light`, `roller` oder `value`; `null` bei einer Einstellung ohne bekannten Ausgang. Dann sind `values` und `attached_choices` leer.
- `device_uid` ist `null`, wenn zu einer Einstellung ohne bekannten Ausgang das Plugin der Instanz nicht bekannt ist; ein solcher Eintrag fällt bei `?device=` weg.
- `editable`: `true`, wenn die Instanz in der aktiven Konfigurationsversion steht (Geräte aus der YAML-Datei: `false`).
- `settings`: die geltende Einstellung; ohne Eintrag `allowed: false`, `attached: null`, `confirm: false`, `name: ""`. `confirm` ist ein Hinweis für Oberflächen, die API fragt nicht nach.
- `withdrawn`: Die Plattform hat die Freigabe zurückgenommen, weil der Ausgang bei einer Erkennung fehlte oder weil die Freigabe ohne `layout: 2` stammt (siehe die Betriebsanleitung); `settings.allowed` ist dann `false`. Speichern der Einstellung hebt den Vermerk auf.
- `blocked`: der erste Grund, der das Bedienen verhindert, oder `null`: `control_off`, `output_not_released` (auch bei unpassendem `attached`) oder `device_unavailable` (die Instanz läuft nicht, oder das Plugin kann nicht schreiben). Ob das Gerät gerade antwortet, sagt das Feld nicht.
- `values`: die aktiven Werte des Ausgangs. `action` ist die Aufgabe, die das Plugin dem Wert gibt (`state`, `level`, `position`, `up`, `down`, `stop`, `pulse`) oder `null`; `writable` entspricht für alle Werte eines Ausgangs der Prüfung „Instanz läuft und kann schreiben“. Das Shelly-Plugin nennt Aufgaben: ein Relais hat `relay_0` (`state`) und `relay_0_pulse` (`pulse`), ein Rollladen Position, `…_open`, `…_close` und `…_stop`. Jeder Wert nennt außerdem `limits`: `{minimum, maximum, step, values, unit}`, die Grenzen des Schreibpunkts aus dem Profil. Zahlen stehen als Text (`"5000"`), `step` ist `null` ohne Schrittweite, `values` listet die erlaubten Werte, wenn es Lücken gibt (leer: jeder Schritt zwischen den Grenzen), `unit` ist die Einheit des Werts oder `null`. Die Plattform prüft einen Sollwert gegen diese Grenzen und lehnt ihn sonst ab (`out_of_range`, `bad_value`, `bad_step`). Die Kennung `layout` der Freigabe (siehe Betriebsanleitung) erscheint hier nicht; `PATCH` setzt sie beim Speichern selbst. Eine Freigabe ohne sie (etwa aus einer sehr alten Sicherung) ist `allowed: false` mit `withdrawn: true`.

### `GET /api/v1/control`

Rolle `viewer`. Der Hauptschalter: `{active, source, editable, revision, unsaved_off}`. `active` ist der geltende Stand. `source` ist `yaml` (ein Abschnitt `control` steht in der YAML-Datei, es gilt der Stand beim Start), `version` (die aktive Konfigurationsversion nennt `control.active`) oder `default`. `editable` ist `false` bei `yaml`. `revision` ist die aktive Konfigurationsversion (`null`: noch keine), also die `base_revision` einer Änderung. `unsaved_off` ist `true`, wenn die Steuerung durch ein Ausschalten aus ist und die gespeicherte Konfiguration nicht ausdrücklich `active: false` sagt oder sich nicht lesen lässt; ein Neustart schaltet wieder ein, wenn dort `true` steht. 503 `config_unavailable` ohne Konfigurationsversionen (zum Beispiel im Diagnosemodus).

### `PUT /api/v1/control`

Rolle `operator`, **immer** mit Anmeldung (401 `unauthorized`, 403 `role_forbidden`). Körper genau `{base_revision, active}`; `base_revision` muss genannt werden und ist `null`, solange es keine Version gibt. Die Änderung wird als Konfigurationsversion gespeichert und gilt sofort, ohne Neustart; eine schon wartende Änderung bleibt wartend. Erfolg 200 `{ok: true, state: null, revision, restart_required}`.

**Ausschalten** wirkt mit dem Aufruf, noch vor dem Speichern, und `base_revision` hält es nicht auf (sie muss nur die richtige Form haben). Lässt es sich nicht speichern, bleibt die Steuerung aus, und die Fehlerantwort trägt zusätzlich `control_off_unsaved: true` (auch bei 500 `internal_error` und 503 `config_unavailable`); ein Neustart kann dann wieder einschalten (siehe `unsaved_off`). Die Antwort sagt nicht, ob die Notfallkopie der Version geschrieben wurde. **Einschalten** gilt erst, wenn es gespeichert ist; kam inzwischen ein Ausschalten, bleibt die Steuerung trotz `ok` aus. Nach einer Fehlerantwort auf ein Einschalten den Stand mit `GET` prüfen.

Fehler: 422 `invalid_parameter` mit `params.name` `body`, `base_revision` oder `active`; 409 `section_owned_by_yaml` (der Schalter gehört der YAML-Datei, in beide Richtungen; es wird nichts geändert); 409 `stale_revision` (`params.active`); 422 `invalid` (mit `issues`); 422 `load_not_feasible`; 503 `config_unavailable`.

### `GET /api/v1/automations`

Rolle `viewer`. Die Regeln des Abschnitts `automations` mit dem Stand der Maschine: `{revision, from_yaml, items: [{rule, status}]}`. `rule` steht wie gespeichert da. `status` ist `null`, wenn die Maschine die Regel nicht kennt, sonst `{id, enabled, last_fired, result, reason, fired, incomplete}`: `last_fired` ist ein Zeitpunkt oder `null`, `result` `ok`, `partial`, `failed`, `skipped` oder `null`, `reason` zum Beispiel `disabled`, `control_off`, `incomplete`, `too_soon`, `running`, `condition_false`, `value_unavailable` oder der Grund eines abgelehnten Befehls, `fired` zählt die Ausführungen seit dem Start, `incomplete` nennt `entity_unknown`, `output_unknown` und `broker_unknown`. Gründe einer Nachricht: `notifications_off`, `message_too_soon`, `message_failed`, `broker_unavailable`, `mqtt_topic_invalid`. `from_yaml` ist `true`, wenn der Abschnitt in der YAML-Datei steht. `targets` sagt, wohin Aktionen Nachrichten schicken können: `{notify_available, brokers: [{id, connected}]}` (Benachrichtigungen eingeschaltet; Broker-Ressourcen mit Verbindungsstand). Aktionen einer Regel sind `{output: {…}}`, `{notify: {title?, text}}` oder `{mqtt: {resource, topic, payload?, retain?, qos?}}` (Aufbau: `docs/admin/automationen.md`). 503 `config_unavailable` ohne Konfigurationsversionen.

### `GET /api/v1/automations/{id}`

Rolle `viewer`. Ein Eintrag wie in der Liste, dazu `revision` und `from_yaml`; 404 `not_found`.

### `PUT /api/v1/automations/{id}`

Rolle `operator`, immer mit Anmeldung. Körper genau `{base_revision, rule}`; die Kennung der Regel muss die im Pfad sein (sonst 422 `invalid_parameter`, `params.name` `id`). Legt die Regel an oder ersetzt sie; die ganze Liste wird geprüft, bevor etwas gespeichert wird (422 `invalid_parameter`, `params.name` der Pfad des Fehlers wie `0.trigger`). Die Änderung gilt sofort. Erfolg 200 `{ok, state: null, revision, restart_required}`. Fehler: 409 `stale_revision`, 409 `section_owned_by_yaml`, 422 `invalid`, 503 `config_unavailable`.

### `DELETE /api/v1/automations/{id}`

Wie `PUT`, Körper genau `{base_revision}`; 404 `not_found`, wenn es die Regel nicht gibt.

### `PATCH /api/v1/automations/{id}`

Wie `PUT`, Körper genau `{base_revision, enabled}` (Wahrheitswert); schaltet die Regel ein oder aus. 404 `not_found`, wenn es sie nicht gibt.

### `GET /api/v1/notifications`

Rolle `viewer`. Die Benachrichtigungen bei Ausfall: `{revision, from_yaml, enabled, after_minutes, backup, location_set, channel, ntfy, telegram, devices, outages, delivery}`.

- `channel` ist `ntfy` oder `telegram`: der Weg, über den Meldungen gehen.
- `ntfy` ist `{server, topic, topic_set, token_set}`. Das Thema wirkt wie ein Passwort: `topic` steht nur für einen `operator` da, sonst `null`. Das Token steht in keiner Antwort.
- `telegram` ist `{token_set, chat_id, chat_set, chat_name}`. `chat_id` steht nur für einen `operator` da, sonst `null`; `chat_set` sagt jedem, ob ein Chat gewählt ist; das Token steht in keiner Antwort.
- `devices` nennt die Geräte, die sich überwachen lassen: `{id, name, watched, limited, night}`. `limited` ist `true`, wenn nur der Ausfall des Brokers erkannt wird. `night` ist `{asked, answer, own_times, editable}`: `asked` heißt, dass das Gerät Solarstrom erzeugt und nachts schweigen kann, `answer` ist die gespeicherte Antwort oder `null`, `own_times` nennt eigene Minuten in der Konfiguration, `editable` ist `false` bei Geräten aus der YAML-Datei.
- `outages` sind die offenen Ausfälle überwachter Geräte: `{id, name, since, reported}`; `reported` ist `false`, solange die Wartezeit läuft.
- `delivery` ist `{waiting, dropped, last_delivered, problem}`; `problem` ist `null` oder der Code des letzten Fehlers (`notifications_unreachable`, `notifications_busy`, `notifications_refused`, `notifications_rejected`, `notifications_address_not_allowed`; bei Telegram auch `notifications_token_invalid`, `notifications_chat_missing`, `notifications_chat_blocked`, `notifications_chat_moved`, `notifications_bot_in_use`).

503 `config_unavailable` ohne Konfigurationsversionen und im Diagnosemodus.

### `PUT /api/v1/notifications`

Rolle `operator`. Körper genau `{base_revision, settings}` mit `settings` `{enabled, after_minutes, backup?, devices, channel?, ntfy?: {server, topic?, token?}, telegram?: {token?, chat_id?, chat_name?}}`. `backup` (Vorgabe `true`): auch melden, wenn eine Sicherung fehlschlägt, und wenn sie danach wieder klappt. Ein nicht genannter Block bleibt, wie er gespeichert ist, ebenso ein nicht genannter `channel`. Ein nicht genanntes `topic` oder `token` bleibt, wie es ist; `token: null` entfernt es. Bei `telegram` bleibt ohne `chat_id` der gespeicherte Chat samt Namen; `chat_id` darf Text oder eine ganze Zahl sein. Mit `channel: telegram` und `enabled: true` sind Token und `chat_id` Pflicht (422 `notifications_telegram_incomplete`, `params.field` `telegram.token` oder `telegram.chat_id`); ein gesetztes Token prüft die Plattform mit `getMe` (422 `notifications_token_invalid`). Ein überwachtes Gerät, das gerade abgeschaltet ist und darum nicht in `devices` des Lesens steht, bleibt überwacht; ein entferntes Gerät fällt heraus. Wechselt der Server, gilt das alte Token nicht weiter. Thema und Token legt die Plattform in die Geheimnisdatei. Die Änderung gilt sofort. Erfolg 200 `{ok, state: null, revision, restart_required}`. Fehler: 409 `stale_revision`, 409 `section_owned_by_yaml`, 422 `invalid_parameter` (`params.name` zum Beispiel `devices` oder `ntfy.server`), 422 `notifications_address_not_allowed` (`http://` außerhalb des Heimnetzes), 503 `secret_store_unavailable`, 503 `config_unavailable`.

### `POST /api/v1/notifications/test`

Rolle `operator`. Schickt eine Testmeldung. Körper `{channel, ntfy?: {…}, telegram?: {…}}` wie bei `PUT`, oder in der früheren Form genau `{ntfy: {server, topic?, token?}}`; was fehlt, kommt aus den gespeicherten Einstellungen. 200 `{ok: true}` heißt: Der Dienst hat sie angenommen, nicht, dass sie auf einem Handy ankam. Fehler: 422 `invalid_parameter`, 422 `notifications_address_not_allowed`, 422 `notifications_token_invalid`, `notifications_chat_missing`, `notifications_chat_blocked` oder `notifications_chat_moved`, 409 `notifications_bot_in_use`, 429 `notifications_test_limited` (höchstens eine alle 10 Sekunden), 502 mit einem der übrigen Codes von `delivery.problem`.

### `POST /api/v1/notifications/telegram/chats`

Rolle `operator`. Sucht die Chats, die dem Telegram-Bot zuletzt geschrieben haben. Körper `{token?}`: das eingetippte Token, ohne es das gespeicherte. Die Plattform fragt `getMe` und `getUpdates` ohne `offset`; sie bestätigt keine Nachricht, ein anderes Programm am selben Bot verliert also nichts. 200 `{bot: {username, name}, chats: [{id, type, name}]}`, neuester Chat zuerst, `type` ist `private`, `group` oder `supergroup` (Kanäle nicht). Ein Chat, dessen letzte Nachricht sagt, dass der Bot ihn verlassen hat oder blockiert wurde, fehlt. Telegram hält Nachrichten höchstens 24 Stunden vor; eine leere Liste ist kein Fehler. Fehler: 422 `invalid_parameter` (`params.name` `body` oder `token`), 422 `notifications_token_invalid` (auch ohne gespeichertes Token), 409 `notifications_bot_in_use` (ein Webhook oder ein anderes Programm fragt den Bot ab), 429 `notifications_test_limited` (höchstens eine Suche alle 10 Sekunden), 502 `notifications_unreachable`, `notifications_busy` oder `notifications_rejected`.

### `PUT /api/v1/exports/selection`

Rolle `operator`. Ändert, was ein oder mehrere Ziele bekommen, als **eine** Konfigurationsversion, ganz oder gar nicht, **ohne Neustart** einer Instanz. Körper `{base_revision, targets: {<id>: {new_devices?, devices?: {<device_uid>: "all" | "none" | [<Messpunkt>, …]}}}}`; je Ziel mindestens eines der beiden Felder. `devices` ändert nur die genannten Geräte. Eine leere Liste wird als `"none"` gespeichert. Hat ein Ziel noch keinen Block oder ändert sich sein Schalter, schreibt die Plattform für jedes bekannte Gerät ohne Eintrag den bisherigen Zustand fest, sodass der Schalter kein vorhandenes Gerät verschiebt; ein Ziel ohne Block sendete bisher alles, sein Schalter ist ohne Angabe `true`.

Erfolg 200 `{ok: true, revision, restart_required}`. Fehler: 404 `not_found`, 409 `from_yaml`, 409 `stale_revision` (`params.active`), 422 `invalid` (mit `issues`), 422 `invalid_parameter` mit `params.name` `body`, `base_revision` oder `targets` (Form), `targets.<id>` (kein Exportziel) oder `targets.<id>.devices` (eine Gerätekennung, die weder bekannt ist noch schon im Block steht), 503 `config_unavailable`.

### `PATCH /api/v1/integrations/{id}`

Rolle `operator`. Ändert ein Gerät **ohne Neustart der Plattform**; außer bei den unten genannten reinen Live-Änderungen wird die Instanz kurz angehalten und mit der neuen Einstellung gestartet, ihre Ressource bleibt offen, andere Geräte am selben Bus laufen weiter. Körper `{base_revision, changes}` mit `changes` aus `settings` (**nur die genannten Felder**, siehe unten), `address` (Busadresse), `entities` (ersetzt den Block, zum Beispiel die Rollen), `availability` (Teiländerung des Blocks, zum Beispiel `{"offline_at_night": true}`; nicht genannte Felder bleiben, ohne Standort 422 `invalid` mit `requires_location`) und `display` (`{<device_key>: [<token>, …] | null}`: die Werte, die die Zeile des Geräts in der Geräteliste zeigt, je Geräteschlüssel; ein Token ist der Name eines Messpunkts oder `sum:power`, höchstens 12 je Gerät; `null` entfernt die Auswahl, dann gilt wieder die Voreinstellung; die Liste ersetzt die bisherige Auswahl dieses Geräts, andere Geräte bleiben unberührt). **`changes.settings` ist eine Teiländerung `{<feld>: <wert> | null}`.** Felder, die nicht genannt sind, bleiben unverändert; ein Wert ersetzt den gespeicherten; `null` entfernt das Feld, dann gilt wieder die Vorgabe des Plugins. Die Einstellungen **nach** der Änderung müssen zum Formular des Plugins passen (Typ, Bereich, Pflichtfelder, Abhängigkeiten): sonst 422 `invalid` mit `issues` (Pfad `integrations.<n>.settings.<feld>`, Codes wie `required`, `wrong_type`, `too_large`), die bisherige Version bleibt aktiv; `null` auf ein Pflichtfeld ist darum abgelehnt. Die Antwort `GET` nennt in `settings` die aktuellen Werte, mit denen sich ein Formular füllen lässt. Ein Feld, das das Formular des Plugins nicht kennt, oder ein `settings`, das kein nicht leeres Objekt ist, lehnt die Plattform mit 422 `invalid_parameter` ab (`params.name` ist `changes.settings` oder `changes.settings.<feld>`). **Geheimnisfelder** (`secret`, zum Beispiel der Zugangsschlüssel eines Dienstes) lassen sich in `changes.settings` ebenfalls ändern: Ein nicht leerer Text ist der neue Wert; die Plattform legt ihn in die Geheimnisdatei und speichert in der Version nur einen Verweis. `null` entfernt den Verweis (bei einem Pflichtfeld lehnt die Prüfung das ab: 422 `invalid`, alles bleibt wie es war). Ein nicht genanntes Geheimnisfeld bleibt unverändert. Ein Wert, der kein nicht leerer Text ist (Zahl, leerer Text, Objekt), ist 422 `invalid_parameter` mit `params.name` `changes.settings.<feld>`. **Geheimnisse werden nie zurückgegeben**: ihr Wert steht nie in einer Antwort, einer Fehlermeldung, einer gespeicherten Version oder im Protokoll, auch nicht bei einer abgelehnten oder zurückgenommenen Änderung (die Version enthält nur den Verweis `{"$secret": <name>}`, das Protokoll höchstens den Namen eines Eintrags); eine Antwort nennt den Verweis nicht, `GET` nennt nur in `secrets_set`, welche Geheimnisfelder gesetzt sind. Der alte Eintrag der Geheimnisdatei wird erst nach erfolgreichem Neustart entfernt, und nur, wenn in der neuen Version keine Einstellung und keine Ressource mehr auf ihn verweist; ein Geheimnis, das eine andere Stelle noch nutzt, bleibt. **Die Plattform löscht nur Einträge, die sie selbst angelegt hat**, erkennbar am Namen `<Kennung der Instanz>_<Feld>` (mit `_<n>` nach einer Namensgleichheit). Einträge mit einem anderen Namen (zum Beispiel von Hand geschrieben) werden nie gelöscht, auch nicht beim Ersetzen, bei `null` oder beim Entfernen der Instanz. Einträge mit dem Namen `<Instanz>_<Feld>` gehören confluxius und werden entfernt, sobald die Instanz sie nicht mehr nutzt; die Plattform sieht dabei nur die aktive Version, nicht die YAML-Datei: solche Namen nicht aus der Konfigurationsdatei verwenden. Ein Wert eines Geheimnisfelds wird nicht gegen Muster oder Länge des Felds geprüft (nur ob ein Pflichtfeld gesetzt ist). Felder, die nach der Änderung nicht mehr gelten (`visible_when`, zum Beispiel die Koordinaten, wenn eine Ortsnummer eingetragen wird), entfernt die Plattform aus den gespeicherten Einstellungen; ein solches Feld, das die Änderung selbst setzt, lehnt sie weiter mit 422 `invalid` (`not_applicable`) ab. Misslingt die Änderung (Prüfung, Aktivierung, Anhalten oder Start), entfernt die Plattform die dabei neu geschriebenen Einträge und lässt die alten unberührt. Ist keine Geheimnisdatei verfügbar: 503 `secret_store_unavailable`; ist die Kennung der Instanz zu lang für einen Namen in der Geheimnisdatei: 422 `secret_name_invalid`; in beiden Fällen bleibt alles unverändert (ebenso, wenn die Geheimnisdatei beim Schreiben ausfällt: 503 `secret_store_unavailable`, bereits geschriebene Einträge werden wieder entfernt). Beim Entfernen einer Instanz entfernt die Plattform die Einträge, auf die ihre Geheimnisfelder verweisen, sofern keine andere Stelle darauf zeigt. Ist das Formular des Plugins nicht zu ermitteln (Plugin nicht verfügbar), antwortet die Plattform mit 422 `plugin_unknown`. Senden Sie in `changes.settings` nur die geänderten Felder; ein nicht mehr gewolltes Feld entfernen Sie mit `null`. `changes.exports` ändert in derselben Version, was Exportziele bekommen; Gestalt wie `targets` bei `PUT /api/v1/exports/selection`, mit denselben Fehlern (`params.name` ist bei falscher Form `changes.exports`). So speichert ein Dialog die Einstellungen eines Geräts und „Daten senden an“ zusammen. Muss die Instanz neu starten, übernehmen die Ziele die Auswahl erst nach geglücktem Start; scheitert er, ist auch sie zurückgenommen. Besteht `changes` **nur** aus `display` und `exports`, oder ist es `outputs` (siehe unten), wird keine Instanz angehalten oder neu gestartet: die neue Version wird gespeichert und aktiviert, die laufenden Instanzen übernehmen die Änderung sofort, `state` ist dann `null`. Eine solche Änderung wird zu Ende geführt, auch wenn der Aufrufer die Anfrage abbricht. Steht noch ein anderes Feld dabei (auch `settings`), läuft der Neustart wie oben, in einem einzigen Neustart gelten alle Änderungen. Ein Geräteschlüssel, den die Instanz nicht hat (siehe `device_keys` bei `GET`), oder eine falsche Form von `display` lehnt die Plattform mit 422 `invalid_parameter` und `params.name` `changes.display` ab. Jedes andere Feld (`plugin`, `profile`, `variant`, `connection`, ein Name …) lehnt die Plattform mit 422 `not_changeable` und `params.field` ab: Dann das Gerät entfernen und neu anlegen. Die ganze Konfiguration wird vorher geprüft. Erfolg 200 `{ok: true, state, revision, restart_required}`. Fehler: 404 `not_found`, 409 `stale_revision` (`params.active`), 409 `from_yaml` (steht nur in der YAML-Datei), 422 `invalid` (mit `issues`), 422 `load_not_feasible`, 422 `not_changeable`, 422 `invalid_parameter`, 422 `plugin_unknown`, 422 `secret_name_invalid`, 503 `secret_store_unavailable`, 502 `start_failed`/`stop_failed` (die vorherige Version ist wieder aktiv, `rolled_back: true`). Nach `stop_failed` startet die Plattform nichts neu (die Instanz kann noch laufen). Lässt sich die Instanz nach dem Zurücknehmen nicht wieder starten, steht `rolled_back: false` und `restart_required: true`: die Version ist zurück, ein Neustart behebt den Rest.

**Freigaben (`changes.outputs`).** `{<device_key>: {<Ausgang>: {allowed, attached?, confirm?, name?} | null}}` ändert die Einstellungen der genannten Ausgänge; andere bleiben. Ein `PATCH` mit `outputs` darf **nichts anderes** ändern (sonst 422 `invalid_parameter`, `params.name` `changes.outputs`) und verlangt **immer** die Anmeldung eines `operator` (401, 403), auch ohne angelegten Benutzer. Ein Eintrag **ersetzt** die gespeicherte Einstellung des Ausgangs ganz; `null` entfernt sie (der Ausgang ist dann gesperrt). `allowed` (Wahrheitswert) ist Pflicht. `attached` ist `light`, `socket`, `door`, `cover`, `other` oder `null`. `confirm` (Wahrheitswert) ist ohne Angabe nur bei `door` wahr. `name` ist ein Text; umgebende Leerzeichen werden entfernt, danach höchstens 80 Zeichen; ein leerer wird nicht gespeichert. Mit `allowed: true` muss die Plattform den Ausgang gerade kennen (das Gerät gehört dieser Instanz), und `attached` muss zu seiner Art passen (`switch`, `light`: `light`, `socket`, `door`, `other`; `roller`: `cover`, `door`, `other`; `value`: `other`). Mit `allowed: false` genügt es auch, dass für den Ausgang schon ein Eintrag gespeichert ist. Die erste Beanstandung lehnt alles ab: 422 `invalid_parameter` mit `params.name` `changes.outputs`, `changes.outputs.<device_key>.<Ausgang>` (unbekannter Ausgang oder falsche Form) oder mit angehängtem `.allowed`, `.attached`, `.confirm` oder `.name`. Das Speichern entfernt den Vermerk `withdrawn`; ein Entzug, der erst nach Beginn der Anfrage eingetreten ist, bleibt und wird danach gespeichert. Die Freigaben gelten mit der neuen Version sofort. Für Geräte aus der YAML-Datei: 409 `from_yaml`.

**Bei einem Exportziel** lassen sich `settings.base_topic`, `settings.include` und `settings.exclude` nicht ändern: 422 `not_changeable` mit `params.field` `changes.settings.<Name>`. Das Basisthema gehört über das Status-Thema zur Broker-Verbindung, und die Verbindung eines Ziels lässt sich noch nicht ändern: Dafür das Ziel entfernen und neu anlegen. Was ein Ziel bekommt, ändert `PUT /api/v1/exports/selection`.

### `DELETE /api/v1/integrations/{id}`

Rolle `operator`. Entfernt ein Gerät **ohne Neustart**. Körper `{base_revision}`. Die Instanz wird angehalten; ihre Ressource wird geschlossen, wenn keine andere Instanz sie benutzt (und nur, wenn die Konfigurationsversion sie enthält). **Die Daten bleiben:** Verlauf und Statistik bleiben erhalten, die Entitäten der Geräte der Instanz werden als verwaist markiert und zeigen keinen Wert mehr. Legt man das Gerät mit derselben Kennung wieder an, setzt der Verlauf fort. Erfolg 200 `{ok: true, revision, restart_required}`. Fehler wie bei `PATCH`.

**Ein Exportziel** wird mit demselben Aufruf entfernt, samt seiner Broker-Verbindung und der Passwortzeile, die die Plattform angelegt hat. Beim Empfänger wird nichts gelöscht: Gehaltene Werte und die Beschreibungen in Home Assistant bleiben liegen, das Status-Thema steht auf `offline`.

Hinweis: Entfernen lässt sich eine Instanz jederzeit, auch wenn ihr Gerät gerade nicht antwortet: Verwaist werden alle Geräte, die zu ihr gehören, auch solche, die sich seit dem Start nicht gemeldet haben. Hat eine Instanz noch nie Daten geliefert, gibt es kein Gerät und nichts zu verwaisen (ein Zähler legt seines mit dem ersten Telegramm an). Ein Gerät ohne Instanz entfernt [`DELETE /api/v1/devices/{uid}`](#delete-apiv1devicesuid).

### `GET /api/v1/backups`

Rolle `viewer`. Die Sicherung: `{state, running, enabled, last_success, last_error, next_run, same_device, target_kind, owner, folder, items, settings, settings_editable, revision, restart_required}`.

- `state`: `off` (die tägliche Sicherung ist aus; nach einem gescheiterten Lauf von Hand stattdessen `failed`), `target_unusable` (Ordner nicht vorhanden, nicht beschreibbar oder im Datenverzeichnis), `key_unreadable`, `waiting_for_password` (noch kein Sicherungsschlüssel), `failed` (der letzte Lauf, `last_error` nennt die Art), `ok`.
- `next_run`: nächster Lauf nach Plan (UTC), `null`, wenn die tägliche Sicherung aus ist. `same_device`: der Ordner liegt auf dem Datenträger der Daten. `target_kind`: wo der Ordner liegt, `network` (Netzlaufwerk wie SMB oder NFS), `other_device` (anderer Datenträger), `same_device` oder `unknown` (nicht vorhanden oder antwortet nicht innerhalb von zwei Sekunden).
- `remote`: die Kopie auf einen anderen Server (SFTP): `{available, settings: {enabled, host, port, user, folder, host_key, auth}, password_set, fingerprint, public_key, device_folder, active, running, last_copy, last_error}`. `available`: OpenSSH (`sftp`, `ssh-keyscan`) ist da, nur unter Linux. `active`: eingeschaltet und vollständig. `device_folder`: wohin die Dateien auf dem Server gehen, mit dem Ordner dieses Geräts. `last_error`: `copy_auth_failed`, `copy_host_key_changed`, `copy_unreachable`, `copy_folder_missing`, `copy_no_space` oder `copy_failed`. Für die Rolle `viewer` sind `host`, `user`, `folder` und `host_key` leer, `fingerprint`, `public_key` und `device_folder` `null`, `auth` ist `key` und `password_set` `false`. `auth`: Anmeldung mit `key` oder `password`; das Passwort selbst gibt die Schnittstelle nie heraus, nur mit `password_set`, ob eines gespeichert ist.
- `owner`: `{name, since}`, mit wessen Passwort sich die Dateien öffnen und seit wann; `null` ohne Schlüssel.
- `folder`: der Ordner; für die Rolle `viewer` `null`, ebenso ist `settings.target` dann leer.
- `items`: die Dateien `{name, size, created}`, neueste zuerst.
- `settings`: `{enabled, time, keep, target}`; `settings_editable` ist `false`, wenn der Abschnitt `storage` in der YAML-Datei steht. `revision` und `restart_required` wie bei `GET /config/master`.

Im Diagnosemodus 503 `backup_unavailable`; das gilt für alle vier Aufrufe.

### `POST /api/v1/backups`

Rolle `operator`. Startet eine Sicherung im Hintergrund, auch wenn die tägliche aus ist: 202 `{ok: true}`. Den Fortgang zeigt `GET /api/v1/backups` (`running`). Fehler: 409 `backup_running`, `backup_waiting_for_password`, `backup_target_unusable`, `backup_key_unreadable`.

### `PUT /api/v1/backups/settings`

Rolle `operator`. Körper `{base_revision, values}`; `values` enthält mindestens eines von `enabled`, `time` (`HH:MM`, Ortszeit), `keep` (Tage, 1 bis 365), `target` (leer: Standardordner, sonst ein vorhandener Ordner mit absolutem Pfad außerhalb des Datenverzeichnisses), `remote` (die Kopie per SFTP: `{enabled?, host?, port?, user?, folder?, host_key?, auth?, password?}`; nicht genannte Felder bleiben, wie sie gespeichert sind). `password` (höchstens 256 Zeichen) kommt nach `secrets.yaml`; leer oder nicht genannt bleibt das gespeicherte, aber nur bei gleichem `host`, `port` und `user`. Mit `auth: "key"` wird es gelöscht. Die Plattform legt eine neue Konfigurationsversion an und aktiviert sie; sie wirkt nach einem Neustart, `remote` allein gilt sofort (`restart_required` bleibt dann `false`, wenn sonst nichts wartet). `host` ist ein Name oder eine IP-Adresse, `user` beginnt nicht mit `-`, `folder` enthält weder `"`, `\`, `*`, `?`, `[`, `]` noch Steuerzeichen und beginnt nicht mit `-` (sftp liest diese Zeichen als Muster oder Option), `host_key` ist `<Typ> <Base64>` wie aus `scan`. Eingeschaltet braucht die Kopie `host`, `user` und `host_key`, mit `auth: "password"` auch ein Passwort. Fehler: 409 `stale_revision`, 409 `section_owned_by_yaml`, 422 `backup_target_inside_data`, `backup_target_missing`, `backup_remote_host_invalid`, `backup_remote_user_invalid`, `backup_remote_folder_invalid`, `backup_remote_host_key_invalid`, `backup_remote_port_invalid`, `backup_remote_incomplete`, `backup_remote_password_needed`, `backup_remote_password_invalid`, `invalid` (mit `issues`), `invalid_parameter`, 503 `config_unavailable`, `secret_store_unavailable`.

### `POST /api/v1/backups/remote/scan`

Rolle `operator`. Körper genau `{host, port}`. Fragt den Server nach seinem Schlüssel (`ssh-keyscan`, höchstens 20 Sekunden) und antwortet `{host_key, fingerprint}` mit dem stärksten Schlüssel (ed25519 vor ECDSA vor RSA) und seinem Fingerabdruck `SHA256:…`. Vertraut wird ihm erst, wenn er als `remote.host_key` gespeichert ist. Fehler: 409 `backup_copy_busy` (eine andere Prüfung läuft), 422 `backup_remote_host_invalid`, `copy_unreachable`, `backup_copy_unavailable`, `invalid_parameter`.

### `POST /api/v1/backups/remote/test`

Rolle `operator`. Körper `{host, port, user, folder?, host_key, auth?, password?}` wie getippt, nicht gespeichert. Ohne `password` gilt das gespeicherte, wenn `host`, `port` und `user` dieselben sind. Meldet sich an, legt den Ordner des Geräts an, schreibt eine Probedatei und löscht sie: 200 `{ok: true}`. Fehler: 409 `backup_copy_busy`, 422 mit der Fehlerart (`copy_auth_failed`, `copy_host_key_changed`, `copy_unreachable`, `copy_folder_missing`, `copy_no_space`, `copy_failed`) oder einem Fehler der Form wie bei `settings`.

### `POST /api/v1/backups/remote/copy`

Rolle `operator`. Kopiert die neueste Sicherung im Hintergrund auf den Server: 202 `{ok: true}`; den Fortgang zeigt `remote.running`. Fehler: 409 `backup_copy_off` (aus oder unvollständig), `backup_copy_running`, `backup_copy_nothing`.

### `GET /api/v1/backups/{name}`

Rolle `operator`. Die Datei als `application/octet-stream`; `name` muss einer aus `items` sein, sonst 404 `unknown_backup`. 409 `backup_unreadable`, wenn die Plattform die Datei nicht lesen darf (etwa nach einem Lauf der Kommandozeile unter einem anderen Konto). Das Token steht wie überall im Kopf `Authorization`, nie in der Adresse.

### `GET /api/v1/system`

Rolle `viewer`. Die Systemwerte der Übersicht, jeder Wert `null`, wenn er sich nicht lesen lässt: `{cpu_percent, cpu_freq_mhz, memory_total, memory_used, swap_total, swap_used, disk_total, disk_used, database_used, database_limit, sunrise, sunset}`. Größen in Byte; `swap_total` 0 heißt: kein Auslagerungsspeicher; `database_limit` 0 heißt: keine Grenze. `sunrise` und `sunset` sind die Zeiten von heute am Standort der Anlage als Text mit Ortszeit und Abstand zu UTC bis auf die Minute (`"2026-12-06T08:03+01:00"`), `null` ohne Standort sowie in Polartag und Polarnacht. Ohne Messwerte der Plattform antwortet die Route mit 503 `tools_unavailable`.

### Einrichtungsassistent „Mein Gerät fehlt“: `/api/v1/setup/submission/…`

Rolle `operator`. Entwürfe liegen nur im Arbeitsspeicher (höchstens vier, zwei Stunden; Beschreibung des Ablaufs: `docs/admin/geraet-einrichten.md`).

| Route | Zweck |
| --- | --- |
| `POST …/capture` `{draft, connection, label, readings, params}` | liest das Gerät einmal und legt die Aufnahme in einem Entwurf ab (`draft` `null` für einen neuen). `connection` ist `serial_listen`, `modbus_tcp`, `modbus_rtu`, `http`, `pi_query` oder `other`; bei `serial_listen` mit `params.settings` hört confluxius mit festen Leitungseinstellungen statt mit der Baudsuche. `pi_query` (Gerät mit PI-Protokoll) nimmt `params` `{device, baudrate}` (serielle Schnittstelle, 8N1) oder `{host, port}` (Netzwerkadapter, der die serielle Leitung durchreicht) und sendet nur eine feste Liste von Abfragebefehlen (PI30/PI16 `Q…`, PI17/PI18 `^P…`); jede Antwort steht als Hex in der Datei, Seriennummern unkenntlich. Antwort `{draft, snapshots, state, replaced}`; bis zu drei Aufnahmen je Entwurf (`too_many_snapshots`), eine Aufnahme dauert höchstens drei Minuten (`timeout`) |
| `POST …/check` `{connection, params}` | liest das Gerät einmal und behält nichts; Antwort `{ok: true}`. Für `serial_listen` und `other` wird nichts gefragt; bei `pi_query` nur die Protokollabfragen (`QPI`, `^P003PI`, `^P005PI`) |
| `POST …/preview` `{draft, facts, edits}` | baut den Text der Datei aus Entwurf und Angaben (`facts`: Hersteller, Modell, Firmware, Link, Anmerkung); die Oberfläche schickt leere `edits` und lässt die Person den Text ändern. Antwort `{filename, text, …}` |
| `DELETE …/{draft}` | verwirft den Entwurf (204) |

Die Antwort von `capture` ist `{draft, snapshots, state, replaced, suspect}`; `suspect` ist `true`, wenn eine serielle Aufnahme nach falschen Leitungseinstellungen aussieht: viele Rahmen- oder Paritätsfehler (mindestens 3 und mindestens 2 % der Bytes) oder großteils die Bytes 00 oder FF. Hört confluxius mit festen Leitungseinstellungen zu, enthält die Aufnahme in der Datei statt `hex` die Liste `pieces` (Zeichenketten `Sekunden: Bytes in Hex`, getrennt an Pausen von mindestens 3,5 Zeichen, mindestens 5 ms, bis zu 64 KB) dazu unter Linux `line_errors` (`frame`, `parity`, `break`: vom Treiber während der Aufnahme gezählt, fehlt, wo er nicht zählt) und gegebenenfalls `suspect` (`line_errors`, `zero_bytes` oder `ff_bytes`).

Bei Modbus enthält eine Aufnahme in der Datei `blocks` (gelesene Register zehn je Zeile; Fehlschläge mit `error` und `exception`, nach einem Verstummen des Geräts `error: "not_read"`), `sunspec_base` (Startadresse oder `null`) und `sunspec_search` (`found`, `not_found`, `no_room`, `stopped` oder `off`). Register werden nicht nach Seriennummern durchsucht; geleert werden nur Seriennummer und Netzwerkmodelle einer gefundenen SunSpec-Tabelle. Bereiche mit zusammen mehr als 2000 Registern lehnt `capture` mit `too_many_registers` ab; die SunSpec-Suche nutzt nur, was die Bereiche von den 2000 übrig lassen.

Fehler: `setup_busy` und `port_busy` (409, es läuft schon etwas oder die Schnittstelle ist belegt), `unknown_draft` (404), `connection_differs` (409), dazu die Gründe, aus denen sich ein Gerät nicht lesen ließ (422): `port_denied` (keine Rechte am Anschluss), `unreachable`, `no_answer`, `all_rejected` (das Gerät lehnt alle Anfragen ab), `login_refused` (Zugangsdaten abgelehnt) und `timeout` (504).

### `POST /api/v1/system/geocode`

Rolle `operator`; ohne Anmeldung 401, auch solange es keinen Benutzer gibt. Sucht Koordinaten zu einem Ortsnamen. Körper `{query, language}`, `query` mit höchstens 100 Zeichen, `language` `de` oder `en`. Der Server fragt dafür den Dienst Nominatim von OpenStreetMap im **Internet**; gleiche Suchen beantwortet er 24 Stunden lang aus dem Speicher. Antwort `{items: [{name, latitude, longitude}]}`, höchstens fünf Orte, Koordinaten auf vier Nachkommastellen. Fehler: 422 `invalid_parameter`, 404 `geocode_no_results`, 429 `geocode_rate_limited` (höchstens eine Anfrage pro Sekunde), 503 `geocode_unreachable` und `tools_unavailable`.

### `POST /api/v1/system/restart`

Rolle `operator`. Beendet die Plattform sauber; ein Dienst (`systemd` mit `Restart=always`, wie in `packaging/systemd/confluxius.service`) startet sie danach wieder. Die Antwort 202 `{"restarting": true}` geht **vor** dem Halt hinaus. Läuft die Plattform nicht als Dienst (erkannt an der Umgebungsvariablen `INVOCATION_ID`, die `systemd` setzt; eine Shell, die unter einer Benutzereinheit von `systemd` läuft, erbt sie und gilt dann fälschlich als Dienst: dort `env -u INVOCATION_ID` setzen), antwortet sie mit 409 `restart_not_supported` und läuft weiter, denn ein Halt würde sie nur beenden. `GET /api/v1/ui/start` meldet das vorab als `restart_available`.

### `GET /api/v1/events`

Der Ereignisstrom, siehe nächster Abschnitt.

## Ereignisstrom

`GET /api/v1/events` liefert Server-Sent Events (`text/event-stream`). Der Strom bleibt offen, bis der Client trennt oder die Plattform stoppt. Zeilen eines Ereignisses sind `event: <Name>` und `data: <JSON in einer Zeile>`, getrennt durch eine Leerzeile. Eine `HEAD`-Anfrage auf diesen Pfad antwortet mit 200 und den Kopfzeilen des Stroms, ohne Körper; sie belegt keinen Platz und öffnet keinen Strom. Es gibt höchstens `web.max_streams` (Vorgabe 4) Ströme gleichzeitig; für weitere antwortet der Server mit 503 `too_many_streams` und der gewöhnlichen JSON-Fehlerhülle.

Ablauf:

1. Zuerst `retry: 5000` (der Browser verbindet sich nach einem Abbruch nach 5 s neu), dann sofort das Ereignis `snapshot` mit allen aktuellen Zuständen.
2. Danach je Änderung ein Ereignis, siehe Tabelle.
3. Alle 15 Sekunden ohne Ereignis ein Kommentar `: keepalive`, damit Zwischenstellen die Verbindung nicht schließen. Clients ignorieren Kommentarzeilen (`EventSource` tut das von selbst).
4. Kann ein Client Ereignisse nicht schnell genug abnehmen (die Warteschlange fasst 1000 Ereignisse), verwirft die Plattform Ereignisse und sendet stattdessen erneut ein vollständiges `snapshot`. Ein `snapshot` ersetzt also immer alles, was der Client bisher über Zustände wusste. Nach einem `snapshot`, das nicht das erste des Stroms ist, sollte der Client außerdem `/api/v1/integrations` und `/api/v1/plugins` neu lesen: Ereignisse wie `source` und `plugin` können zwischen den verworfenen gewesen sein. Vor dem erneuten `snapshot` verwirft die Plattform die wartenden `state`-Ereignisse (der `snapshot` deckt sie ab); `source`, `plugin` und `group_failed` werden nach dem `snapshot` weiterhin zugestellt.
5. Beim Stoppen der Plattform folgt ein Ereignis `stopping`, dann endet der Strom.

| Ereignis | Daten |
| --- | --- |
| `snapshot` | `{"items": [Zustand, ...]}`, Einträge wie in `GET /api/v1/states` |
| `state` | ein Zustand wie in `GET /api/v1/states/{entity_id}` |
| `source` | `{"role": "grid_power", "entity_uid": "…"}`: die aktive Quelle einer Rolle hat gewechselt; `entity_uid` ist `null`, wenn keine Quelle mehr gültig ist |
| `plugin` | `{"instance": "wetter_garten", "plugin": "example_service", "state": "running", "code": null}`: eine Plugin-Instanz hat ihren Zustand gewechselt; `code` ist der Code des Problems oder `null` |
| `group_failed` | `{"group": "web", "error": "WebStartFailed"}`: eine Gruppe der Plattform ist ausgefallen; `error` ist nur der Typ der Ausnahme |
| `stopping` | `{}` |

Beispiel:

```
retry: 5000

event: snapshot
data: {"items":[{"entity_uid":"example_device:10.0.0.5%3A502%2Fa%20b:power","entity_id":"sensor.power","value_type":"decimal","value":"1234.50","measured_at":"2026-11-17T10:15:30.250000Z","received_at":"2026-11-17T10:15:30.250000Z","quality":"valid","flags":[]}]}

event: state
data: {"entity_uid":"example_device:10.0.0.5%3A502%2Fa%20b:power","entity_id":"sensor.power","value_type":"decimal","value":"1301.00","measured_at":"2026-11-17T10:15:35.250000Z","received_at":"2026-11-17T10:15:35.300000Z","quality":"valid","flags":[]}

: keepalive

event: plugin
data: {"instance":"wetter_garten","plugin":"example_service","state":"retrying","code":"setup_timeout"}

event: stopping
data: {}
```

### Empfohlener Ablauf im Browser

1. Den Strom öffnen: `const source = new EventSource("/api/v1/events")`.
2. Beim Ereignis `snapshot` die gesamte Zustandstabelle des Clients durch den Inhalt ersetzen (Schlüssel: `entity_uid`).
3. Beim Ereignis `state` den Eintrag mit passender `entity_uid` ersetzen. Werte mit `value_type: "decimal"` nicht in `Number` umwandeln, wenn Rechengenauigkeit zählt; für die Anzeige genügt das Runden zur Darstellung.
4. Die Ereignisse `plugin`, `source` und `group_failed` für Statusanzeigen verwenden; für Listen (`/plugins`, `/integrations`) bei Bedarf neu abrufen.
5. Beim Ereignis `stopping` den Strom schließen (`source.close()`) und mit Abstand neu verbinden, etwa nach 5 bis 10 Sekunden, mit wachsender Pause bei Misserfolg. Die Plattform steht nach einem Neustart erst nach einigen Sekunden wieder bereit; ein sofortiger Wiederverbindungsversuch scheitert meist und belastet nur.
6. Bei einem Verbindungsfehler (`source.onerror`) verbindet `EventSource` sich selbst neu (nach 5 s, wie `retry` es vorgibt). Der neue Strom beginnt wieder mit einem `snapshot`; der Client braucht keine Lücken zu reparieren.

Offene Ströme verbrauchen einen der `web.max_streams` Plätze. Die Oberfläche öffnet daher je Browser-Tab einen Strom und schließt ihn, wenn der Tab verschwindet.

Ohne Browser lässt sich der Strom mit `curl` ansehen:

```
curl -N http://127.0.0.1:8470/api/v1/events
```

# Steuerung und Befehle

Teil der Anleitung [Betrieb aus den Quellen](betrieb-aus-quellen.md), die Grundbetrieb, Konfiguration und Start beschreibt.

Die Plattform führt ein dauerhaftes Befehlsprotokoll und kann Geräte schalten und Werte setzen, wenn ihr Plugin das unterstützt (mitgeliefert: Shelly, Tasmota und bei Growatt MIC/MIN TL-X und S-Serie die Leistungsgrenze, siehe „Modbus-Geräte schreiben“). Im Auslieferungszustand ist die Steuerung aus (`control.active: false`, kein Ausgang freigegeben). Wer die Plattform betreibt, merkt vom Befehlskern nur die Datei `commands.db`, den Block `commands` in der Gesundheitsanzeige und diesen Abschnitt.

Was der Kern leistet (für spätere Stufen und für Prüfungen durch Tests):

- Jeder Befehl durchläuft feste Zustände: angefordert, geprüft, eingereiht, gesendet, bestätigt oder fehlgeschlagen, abgelehnt, dazu „Bestätigung ausstehend“, „gesendet, unbestätigt“ und „Zustand unbekannt“.
- Ein Sollwert wird gegen Grenzen und Schrittweite des Schreibpunkts geprüft, Schalter nehmen nur 0 und 1.
- Eine Kennung verhindert doppelte Befehle (Vorgabe 60 s). Eine Kennung steht für einen Sollwert **eines** Werts: dieselbe Kennung mit demselben Wert und Sollwert ist ein Duplikat; mit einem anderen Sollwert oder für einen anderen Wert ist sie ein Konflikt und wird abgelehnt. Ausnahme ist der Stopp: Hält gerade ein anderer Wert die Kennung, zählt er wie ein Befehl ohne Kennung, und die Kennung bleibt bei jenem Wert.
- Mindestabstände gelten je **Ausgang** (siehe unten) und je Gerät. Verlangt wird je Ausgang der Abstand des **neuen** Befehls, gemessen ab dem letzten gesendeten Befehl an irgendeinen Wert desselben Ausgangs; dazu kommt der Abstand je Gerät (`device_min_interval_seconds`). Auch ein noch wartender Befehl zählt. Ein zu früher Befehl wird mit `too_soon` abgelehnt, die Wiederholung ist Sache des Aufrufers. Ein Stopp braucht keinen Abstand und setzt selbst keinen.
- Wird ein Befehl gesendet, enden die auf Bestätigung wartenden Befehle **desselben Ausgangs** als „unbestätigt“ (Grund `superseded`, beim Stopp `stopped`).
- Der Befehl steht als „gesendet“ dauerhaft im Protokoll, **bevor** das Gerät angesprochen wird. Nach einem Absturz oder Neustart wird nichts erneut gesendet: Was nie gesendet wurde, wird `failed` (Grund `restart`), was gesendet sein könnte, wird `unknown`.

Die Einstellungen (Abschnitt `control` in `confluxius.yaml`, alle mit Vorgabe):

| Schlüssel | Vorgabe | Grenzen | Bedeutung |
| --- | --- | --- | --- |
| `enabled` | `true` | | schaltet den Kern (Protokoll, Wiederherstellung) ab; ändert nichts am Schreibschutz |
| `active` | `false` | | Hauptschalter für das Schreiben auf Geräte; aus: ein Befehl an einen bekannten Wert wird mit `control_off` abgelehnt |
| `devices` | `[]` | bis 256 Einträge | **ohne Wirkung**. Der Schlüssel wird noch angenommen, damit eine alte Datei nicht in den Diagnosemodus führt; er gibt nichts frei |
| `dedup_seconds` | 60 | 10–600 | Fenster, in dem dieselbe Kennung als doppelt gilt |
| `device_min_interval_seconds` | 2 | 0–3600 | Mindestabstand zwischen zwei Befehlen an dasselbe Gerät |
| `execute_timeout_seconds` | 30 | 1–300 | Zeitgrenze für das Ausführen eines Befehls |
| `queue_limit` | 16 | 1–256 | höchstens so viele wartende Befehle je Gerät |
| `keep_days` | 365 | 30–3650 | so lange bleiben abgeschlossene Befehle im Protokoll |
| `reconcile_seconds` | 300 | 10–86400 | Abstand des Abgleichs der Befehle mit unbekanntem Ausgang (`unknown`); der erste Lauf folgt 15 s nach dem Start |

## Die vier Schutzebenen

Ein Befehl erreicht ein Gerät nur, wenn **alle vier Ebenen** offen sind, jede mit eigenem Ablehnungsgrund:

1. **Hauptschalter** `control.active` (sonst `control_off`).
2. **Schreibpunkt:** Er steht im Geräteprofil, nach dem das Gerät gerade gelesen wird, dieses Profil ist **verifiziert** (`verified_document`, `field_tested`) oder **vom Gerät gemeldet** (`device_reported`, nur im Code gebaute Profile wie das des Shelly), die Instanz läuft und das Plugin kann schreiben (sonst `point_not_writable`). Ein unverifiziertes Profil hat keine Schreibpunkte, und eine Profildatei kann `device_reported` nicht behaupten.
3. **Freigabe des Ausgangs** (sonst `output_not_released`).
4. **Rolle** des Aufrufers: nur `operator` (sonst `role_forbidden`).

Geprüft wird bei der Annahme in der Reihenfolge `unknown_entity`, `control_off`, `point_not_writable`, `output_not_released`, `role_forbidden`, dann der Sollwert, dann `on_not_allowed`, dann Duplikat oder Konflikt, `queue_full` und `too_soon`.

Hauptschalter und Freigaben werden bei jeder Prüfung neu gelesen: bei der Annahme, bevor ein Befehl als „gesendet“ gespeichert wird, und noch einmal unmittelbar bevor das Plugin schreiben soll. Abschalten und Entziehen wirken damit ohne Neustart auch auf wartende Befehle (`failed` mit `control_off` bzw. `output_not_released`). **Einen Schreibvorgang, den das Plugin schon ausführt, hält das nicht zwingend auf.** Auch ein Befehl, der gerade übergeben wurde, kann noch beim Gerät ankommen.

`control.devices` ist entfallen. Steht es noch in der Konfiguration, gibt es **nichts** frei; die Plattform meldet beim Start `control_devices_obsolete` im Log und zählt die Einträge in `health.commands.control.legacy_devices`. Jeder Ausgang muss neu beim Gerät freigegeben werden.

## Ausgänge freigeben

Ein **Ausgang** ist das, was als eine Sache bedient wird, etwa ein Relais oder ein Rollladen. Welche Werte zu einem Ausgang gehören und welcher **Art** er ist (Schalter `switch`, Licht `light`, Rollladen `roller`, Einzelwert `value`), sagt das Plugin. Ein beschreibbarer Wert, zu dem das Plugin nichts sagt, bildet einen Ausgang für sich; Schlüssel ist dann sein Punktname.

**Stand des mitgelieferten Shelly-Plugins:** Es fasst die Werte eines Kanals zu einem Ausgang zusammen. Die Schlüssel sind `relay_N` (Generation 1), `switch_N` (Generation 2), `light_N`, `roller_N` (Generation 1) und `cover_N` (Generation 2); `N` ist die Nummer des Kanals.

| Ausgang | Art | Werte (Aufgabe) | Mögliche `attached` |
| --- | --- | --- | --- |
| `relay_N`, `switch_N` | `switch` | Ein/Aus (`state`); Auslösen `relay_N_pulse` bzw. `switch_N_pulse` (`pulse`, Knopf) | `light`, `socket`, `door`, `other` |
| `light_N` | `light` | Ein/Aus (`state`) und Helligkeit `light_N_brightness` (`level`, 1 bis 100); kein Auslösen | `light`, `socket`, `door`, `other` |
| `roller_N`, `cover_N` | `roller` | Position `roller_N_position` bzw. `cover_N_position` (`position`, 0 bis 100, nur bei kalibriertem Rollladen) und die Knöpfe `…_open`, `…_close`, `…_stop` (`up`, `down`, `stop`) | `cover`, `door`, `other` |

Auf, Ab und Stopp gibt es für jeden Rollladenkanal, der seinen Zustand meldet, **auch ohne Kalibrierung**; nur die Position braucht sie. Ein Shelly 2.5 im Rollladenbetrieb hat kein Relais und darum kein Auslösen. Das Auslösen gibt es nur bei Relais (Generation 1) und Schaltern (Generation 2), nicht beim Licht. Die Freigabe gilt dem Ausgang: Wer `relay_0` freigibt, gibt Ein/Aus **und** Auslösen frei, wer `roller_0` freigibt, Position, Auf, Ab und Stopp. Die früheren Schlüssel `light_N_brightness`, `roller_N_position` und `cover_N_position` sind keine Ausgänge mehr, sondern Werte von `light_N`, `roller_N` bzw. `cover_N`. Ein/Aus des Lichts gehört seit 1b zur Art `light` (vorher `switch`).

**Kennung `layout: 2`.** Wegen der Zuordnung nach Ausgängen zählt eine Freigabe in einer **Konfigurationsversion** (über die API gespeichert) nur noch, wenn der Eintrag `layout: 2` trägt. Die API setzt die Kennung bei jedem Speichern selbst; sie erscheint nicht in `GET /api/v1/outputs`, und `PATCH` verlangt sie nicht. Ein Eintrag mit `allowed: true` ohne `layout: 2` (zum Beispiel aus einer sehr alten, zurückgespielten Sicherung) gibt **nichts** frei: Der Ausgang ist gesperrt und erscheint als zurückgenommen (`withdrawn`). Dann **geben Sie den Ausgang einmal neu frei**; das Speichern der Einstellung genügt. Beim Start steht dazu je Ausgang `output_release_outdated` im Log. Die Kennung ist ein neuer Schlüssel im gespeicherten Eintrag: Eine ältere Programmversion lehnt ihn als unbekannt ab und startet im Diagnosemodus (siehe „Zurück auf eine ältere Programmversion“).

**YAML braucht die Kennung nicht.** Instanzen aus `confluxius.yaml` schreibt der Anwender selbst, und die Plattform ändert sie nie; dort gilt `allowed: true` wie bisher, auch ohne `layout`. Das heißt für Freigaben, die **vor 1b** in der YAML-Datei geschrieben wurden: Sie bleiben gültig und gelten mit 1b für den ganzen Ausgang. Eine Freigabe von `relay_N` oder `switch_N` erlaubt nun auch das Auslösen, eine von `light_N` auch die Helligkeit, und bei `light_N` mit `attached: door` ist „Ein“ nun **gesperrt** (`on_not_allowed`, wie bei einem Schalter; die Helligkeit bleibt erlaubt). Wer so betreibt, prüft die Datei nach dem Update und ändert `attached` oder nimmt die Freigabe zurück.

**Entfallene Schlüssel.** Gespeicherte Einträge unter `light_N_brightness`, `roller_N_position` und `cover_N_position` lassen sich nicht erneut freigeben (`invalid_parameter`), weil diese Werte zum Ausgang `light_N`, `roller_N` bzw. `cover_N` gehören. Geben Sie stattdessen `light_N`, `roller_N` bzw. `cover_N` frei und entfernen Sie den alten Eintrag mit `null`. Wer in der YAML-Datei noch einzelne Schlüssel dieser Art hat, verschiebt die Freigabe auf den gruppierten Schlüssel; `output_gone_yaml` steht bei jeder Erkennung im Log, bis das geschehen ist.

Die Einstellungen stehen im Eintrag der Integration beim Gerät:

```yaml
integrations:
  - id: shelly_hof
    plugin: shelly
    # settings und connection wie bisher
    devices:
      <device_key>:
        outputs:
          relay_0:
            allowed: true
            attached: door      # light | socket | door | cover | other
            confirm: true
            name: "Garagentor"
```

- **Ab Werk ist alles gesperrt.** Fehlt der Eintrag oder `allowed: true`, ist der Ausgang gesperrt; ein neu erkannter Ausgang ist nie von selbst schaltbar. Die Freigabe gilt dem ganzen Ausgang: Bekommt er später einen weiteren Wert, ist auch dieser bedienbar.
- **`attached`** (was angeschlossen ist) ist zum Erlauben nötig. Bei den Arten `switch` und `light`: `light`, `socket`, `door`, `other`; bei `roller`: `cover`, `door`, `other`; bei `value`: nur `other`.
- Steht `allowed: true` ohne `attached`, mit einem unbekannten oder mit einem zur Art nicht passenden Wert, ist **nur dieser Ausgang** gesperrt; die Plattform startet normal. Sie meldet das je Ausgang einmal je Lauf mit `attached_mismatch` im Log, sobald ein Befehl ihn prüft. Ein falscher Schlüssel in einem Eintrag (zum Beispiel `atached`) oder ein falscher Typ (`allowed: "ja"`, `attached: null`) ist dagegen ein Konfigurationsfehler (`output_invalid`) und führt in den Diagnosemodus.
- **Tor/Tür:** Bei `attached: door` an einem Ausgang der Art `switch` oder `light` lehnt die Plattform das Einschalten (Sollwert 1 des Ein/Aus-Werts) mit `on_not_allowed` ab; Ausschalten, Knöpfe und die Helligkeit eines Lichts bleiben erlaubt. Bei Rollläden und Werten gibt es diese Sperre nicht. Wer ein dauerhaftes Ein braucht, wählt `other`.
- **`confirm`** sagt, ob vor dem Schalten nachgefragt werden soll; ohne Angabe gilt es nur bei `door`. Es ist ein Hinweis für Bedienoberflächen: **Die API fragt nicht nach.**
- **`name`** ist optional (höchstens 80 Zeichen). Die Namen in Exporten ändern sich dadurch nicht.
- Die Einstellungen hängen am Geräteschlüssel (beim Shelly aus der MAC), nicht an der Adresse. Haben zwei Instanzen dasselbe Gerät angemeldet, gelten die Einstellungen der Instanz, der es gerade gehört. Mit dem Entfernen des Geräts verschwinden sie.

**Wo ändern:** Die Weboberfläche hat dafür den Schalter auf „Stammdaten“, den Abschnitt „Schalten“ im Dialog „Gerät bearbeiten“ und Bedienelemente in der Geräteliste (siehe `oberflaeche.md`, Abschnitt „Steuerung“). Geräte aus einer Konfigurationsversion ändert man auch über die API (`PATCH /api/v1/integrations/{id}` mit `changes.outputs`, siehe Status-API), ohne Neustart. `GET /api/v1/outputs` listet die Ausgänge mit Schlüssel, Art, Einstellung und Sperrgrund. Geräte aus `confluxius.yaml` stellt man nur in der Datei ein; ihre Freigaben gelten so, **wie die Datei beim Start gelesen wurde**, eine Änderung wirkt erst nach einem Neustart. Über die API erlauben lässt sich nur ein Ausgang, den das Gerät gerade kennt; ein gespeicherter lässt sich auch sonst sperren.

## Hauptschalter

Den Hauptschalter liest `GET /api/v1/control` und ändert `PUT /api/v1/control`. Die Änderung wird als eigene Konfigurationsversion gespeichert und gilt sofort, ohne „Neustart nötig“; eine schon vorher wartende Änderung bleibt wartend. Diese Änderung und das Ändern von Freigaben verlangen **immer** die Anmeldung eines `operator`, auch wenn noch kein Benutzer angelegt ist (dann antwortet die API mit 401).

**Quelle:** Steht ein Abschnitt `control` in `confluxius.yaml` (auch ohne `active`), gehört der Schalter der Datei. Die API zeigt ihn dann nur an und lehnt jede Änderung ab, auch das Ausschalten (409 `section_owned_by_yaml`). Es gilt der Stand beim Start; zum Abschalten ändert man die Datei und startet neu.

**Beides geht nicht:** Wurde der Schalter einmal über die API gespeichert, steht `control` in der Konfigurationsversion. Wird danach ein Abschnitt `control:` in die YAML-Datei geschrieben, auch nur mit `keep_days`, steht der Abschnitt in beiden Quellen (`section_owned_by_yaml`), und **der nächste Start führt in den Diagnosemodus**. Abhilfe: den Abschnitt wieder aus der Datei nehmen. Wer andere Einstellungen des Abschnitts ändern will, führt den ganzen Abschnitt samt `active` in der YAML-Datei und schaltet dort.

**Ausschalten wirkt immer sofort:** mit dem Aufruf, auch während eine andere Änderung läuft, und unabhängig von `base_revision` (ein veralteter Stand verhindert kein Ausschalten). Lässt es sich nicht speichern, bleibt die Steuerung trotzdem aus, auch ohne Konfigurationsversionen (503). Die Fehlerantwort trägt dann `control_off_unsaved: true`, und `GET /api/v1/control` meldet `unsaved_off: true`: Die Steuerung ist aus, aber die gespeicherte Konfiguration sagt das nicht ausdrücklich. **Ein Neustart schaltet dann wieder ein, wenn dort noch „an“ steht.** (`unsaved_off` erscheint auch, wenn dort gar nichts steht; dann bleibt sie nach dem Neustart aus.) Abhilfe: Ursache beheben und noch einmal ausschalten. Das gilt nicht für einen Schalter aus der YAML-Datei. Zwei Grenzen: Die Antwort sagt nicht, ob die Notfallkopie in `config-backup/` geschrieben wurde; scheiterte das (`config_backup_failed` im Log), kann die neueste Kopie noch „an“ enthalten. Und nach einer Fehlerantwort auf ein **Einschalten** prüft man den Stand mit `GET`, weil ein Fehler nach dem Speichern die Steuerung eingeschaltet lassen kann.

## Stopp

Ein Wert, den das Plugin als Stopp ausweist (ein Knopf), wird bevorzugt behandelt. Die vier Schutzebenen gelten auch für ihn. Er wird weder wegen Mindestabständen noch wegen voller Warteschlange abgelehnt, kommt an den Anfang der Warteschlange seines Geräts (hinter schon wartende Stopps) und beendet die noch nicht geschriebenen Befehle desselben Ausgangs, die vor ihm angenommen wurden (`failed`, `stopped`). Je Ausgang wartet höchstens ein Stopp; ein weiterer wird als Duplikat beantwortet. Ein angenommener Stopp wird auch dann ausgeführt, wenn der Aufrufer die Anfrage abbricht, sofern die Prüfungen vor dem Schreiben ihn noch zulassen und die Plattform läuft.

Ein laufender Schreibvorgang wird nicht abgebrochen. Der Stopp wartet deshalb auf den **gerade laufenden Schreibvorgang desselben Geräts** (auch an einem anderen Ausgang; Zeitgrenze `execute_timeout_seconds`, Vorgabe 30 s; **beim Shelly höchstens 10 s**, denn das Plugin gibt jedem Schreibvorgang eine eigene Frist von 10 s, siehe „Was geschrieben wird“) und auf vor ihm wartende Stopps anderer Ausgänge. Läuft auf der Verbindung gerade eine Abfrage, wartet der Schreibvorgang auch diese ab; weiteren wartenden Abfragen geht er vor, sofern das Plugin ihn als Steuerzugriff ausführt (so beim Shelly). Dazu kommt die Zeit für das Befehlsprotokoll.

**Der Stopp ist kein Not-Halt.** Er braucht das Netz, eine laufende Plattform, eingeschaltete Steuerung und die Freigabe des Ausgangs. **Das Abschalten der Steuerung oder das Entziehen einer Freigabe hält keinen fahrenden Rollladen an;** danach wird auch ein Stopp abgelehnt. Not-Halt und Endschalter gehören in die Installation, nicht in confluxius.

## Verschwundene Ausgänge

Zeigt eine erfolgreiche Erkennung eines Geräts einen erlaubten Ausgang nicht mehr (zum Beispiel nach einem Wechsel der Betriebsart von Relais auf Rollladen), **nimmt die Plattform die Freigabe zurück**: Er ist sofort gesperrt, und eine neue Konfigurationsversion speichert `allowed: false` mit `withdrawn: true` (Log `output_withdrawn`, in `GET /api/v1/outputs` als `withdrawn`). Taucht er später wieder auf, wird nichts von selbst freigegeben; auch das Zurücknehmen einer gescheiterten Änderung belebt die Freigabe nicht. Erneutes Speichern der Einstellung durch den Anwender hebt den Vermerk auf. Eine gescheiterte Erkennung entzieht nichts.

- **Jede** erfolgreiche Erkennung ohne den Ausgang entzieht die Freigabe **dauerhaft**, auch wenn die Ursache nur diesen einen Start betrifft: etwa ein Profil, das fehlt, oder ein Profil, das nicht verifiziert ist und darum keine Schreibpunkte hat (auch nach der Bestätigung am Gerät, siehe `allow_unverified_profiles`).
- Lässt sich der Entzug nicht speichern, steht `output_withdraw_not_saved` im Log. Der Ausgang bleibt dann nur **bis zum Neustart** gesperrt, sofern sich der Entzug nicht vorher doch speichern lässt (die nächste Erkennung des Geräts versucht es erneut). Nach einem Neustart gilt die gespeicherte Freigabe, bis eine Erkennung den Ausgang wieder nicht zeigt.
- Jedes betroffene Gerät erzeugt eine eigene Konfigurationsversion. Viele Entzüge verdrängen so ältere Versionen aus den aufbewahrten.
- Bei Geräten aus der **YAML-Datei** ändert die Plattform nichts: Sie meldet nur `output_gone_yaml`. Die Freigabe bleibt in der Datei, und taucht ein Ausgang unter demselben Schlüssel wieder auf, ist er wieder erlaubt. Entfernen Sie den Eintrag selbst.
- Die Plattform bemerkt nur, was sie erkennt (beim Start der Instanz oder wenn das Plugin sein Gerät im Betrieb neu meldet). Wechselt ein Gerät zweimal, bevor sie es neu erkennt, bleibt das unbemerkt. Eine geänderte Kalibrierung eines Shelly-Rollladens übernimmt die Plattform bei der nächsten Erkennung; die Freigabe des Rollladens bleibt dabei bestehen, nur die Position kommt hinzu oder fällt weg.
- Eine Änderung an Ausgängen, an der Anzeigeauswahl oder an der Exportauswahl wird zu Ende geführt, auch wenn der Aufrufer die Anfrage abbricht.

## Zurück auf eine ältere Programmversion

Eine ältere Version kennt `outputs` nicht, meldet einen Konfigurationsfehler und startet im **Diagnosemodus, also ohne jedes Gerät**, sobald die aktive Konfigurationsversion oder die YAML-Datei `outputs` enthält. Wer zurück will, braucht die **Sicherung von vor dem Update**; der alte Programmstand allein genügt nicht. Legen Sie sie vor dem Update an.

## Nur im Heimnetz

Wer steuern kann, kann Tore, Lasten und Rollläden bewegen. Die Netzbindung hat keine Bremse gegen das Erraten von Passwörtern: Betreiben Sie die Steuerung nur in einem vertrauenswürdigen Heimnetz und stellen Sie den Port nie ins Internet. Maschinentoken gehören zu keinem Benutzer; das Sperren eines Benutzers widerruft sie nicht, widerrufen Sie sie einzeln. Solange kein Benutzer angelegt ist, lassen sich Adresse und Einstellungen eines Geräts auf dem Rechner selbst ohne Anmeldung ändern, auch bei einem freigegebenen Gerät. Beim Shelly wandert die Freigabe dabei nicht auf ein anderes Gerät: Sie hängt an der MAC, und das Plugin prüft vor jedem Schreiben, ob unter der Adresse noch dieses Gerät antwortet.

## Was geschrieben wird

Das **Shelly-Plugin** (Generation 1 und 2) schreibt die Punkte, die es bei der Erkennung des Geräts findet: Relais und Schalter (0/1), Rollladenposition (0–100, nur kalibrierte Rollläden), Lichter und Dimmer (Ein/Aus und Helligkeit 1–100; Generation 1 nur Dimmer, Bulb, Duo und Vintage, nicht der RGBW2). Dazu kommen die Knöpfe Auslösen, Auf, Ab und Stopp dazu (Tabelle oben). Jeder Ausgang muss freigegeben sein. Schalter und Licht gelten nach 10 s als bestätigt (die Helligkeit mit zwei Prozent Toleranz), die Rollladenposition nach 120 s mit zwei Prozentpunkten Toleranz. Der Mindestabstand eines Befehls ist 2 s für Ein/Aus, 10 s für Rollladenposition, Auf und Ab, 5 s für das Auslösen und 0 für den Stopp; ein früherer Befehl wird mit `too_soon` abgelehnt (der Stopp nie). Zugangsdaten der Geräte stehen wie beim Lesen an der Ressource. Wechselrichter werden nicht beschrieben.

- **Auslösen** schaltet das Relais für 1 s ein; das Gerät schaltet danach selbst zurück, die Plattform sendet kein „Aus“. Vor dem Impuls liest das Plugin in derselben Verbindung den Zustand des Relais. Ist es eingeschaltet, endet der Befehl `failed` mit `relay_on`; lässt sich der Zustand nicht als Ein oder Aus lesen, mit `state_unknown`. In beiden Fällen wird nichts gesendet.
- **Auf, Ab und Stopp** gehen an den Rollladen, auch wenn er nicht kalibriert ist. Der Stopp ist kein Not-Halt (siehe „Stopp“).
- **Knöpfe lesen nichts zurück.** HTTP 200 des Geräts gilt als Ergebnis, der Befehl ist dann `confirmed`. Das heißt nur, dass das Gerät den Befehl angenommen hat, nicht, dass der Rollladen angekommen oder das Tor bewegt ist.
- **Eine Schreibanfrage wird nie wiederholt** (Plugin-Option `once`), auch nicht, wenn die Verbindung abbricht. Dann bleibt der Befehl `unconfirmed`, weil das Gerät ihn schon ausgeführt haben kann. Nur die Antwort auf eine 401-Aufforderung (Anmeldung) wird gesendet, ebenfalls nur einmal.
- **Frist von 10 s:** Das Plugin gibt jedem Schreibvorgang vom Aufruf an eine eigene Frist von 10 s, einschließlich des Wartens auf die Verbindung (etwa eine Abfrage, die gerade läuft). Läuft sie ab, bevor die Anfrage gesendet wurde, endet der Befehl `failed` mit `write_deadline` (nichts ist angekommen). Läuft sie danach ab, endet er `unconfirmed` mit `timeout`. Das Plugin kennt `execute_timeout_seconds` nicht, aber der Kern bricht den Schreibvorgang zu dieser Zeit ab: Ist der Wert kleiner als 10 s, endet der Befehl dann `unconfirmed` mit `timeout`, auch wenn noch nichts gesendet war, und das Plugin sendet danach nichts mehr.
- **Abschalten hält nichts an, was das Plugin schon ausführt.** Schaltet man die Steuerung ab oder zieht eine Freigabe zurück, während ein Schreibvorgang des Shelly-Plugins läuft oder auf die Verbindung wartet, kann er noch ankommen, beim Shelly höchstens 10 s lang. Danach wird nichts mehr gesendet.
- **Offene Punkte bis zum Feldtest.** Die Herstellerdokumentation sagt nicht alles ausdrücklich. Geschaltet wurden im Feldtest (November 2026) ein Shelly Plug (Generation 1) und ein Shelly 2.5 als Rollladen; einen Impuls für ein Tor hat noch kein echtes Gerät bekommen. Dass der Parameter `timer` (Generation 1) im Gerät abläuft und das Relais nach 1 s auch ohne die Plattform zurückschaltet, ist wahrscheinlich, steht aber nicht ausdrücklich in der Dokumentation. `go=open`, `close` und `stop` an einem nicht kalibrierten Rollladen der Generation 1 sind nur abgeleitet. Wie `timer` bzw. `toggle_after` mit den Geräteeinstellungen `auto_off` und `auto_on` zusammenspielen, ist nicht beschrieben. Diese drei Punkte gelten als **offen**, bis der Feldtest (nur mit ausdrücklicher Freigabe je Gerät) sie klärt.

Das **Tasmota-Plugin** schaltet die Relais (`Power<n> on|off`, Sollwert 0 oder 1); Dimmer, Rollläden und Farbe schreibt es nicht. Wie beim Shelly wird eine Schreibanfrage nie wiederholt.

Ein **Knopf** (Typ `button`, nur Sollwert 1) hat keinen Zustand: Schreibt das Plugin ohne Fehler, gilt der Befehl als `confirmed`. Das heißt nur, dass das Gerät ihn angenommen hat.

Befehle mit unbekanntem Ausgang (nach einem Absturz mitten im Senden) werden nie wiederholt. Der Abgleich liest den Wert, den das Gerät nach dem Start meldet, und markiert den Befehl als abgeglichen (`reconciled`, Ereignis `reconciled_match` bei Übereinstimmung innerhalb der Toleranz, sonst `reconciled_differs`); sein Zustand bleibt `unknown`, weil nicht belegbar ist, dass der Wert vom Befehl stammt. Ein Knopf hat keinen Wert zum Vergleichen: Er wird beim nächsten Abgleichlauf mit `not_checkable` abgeschlossen, auch bei ausgeschalteter Steuerung. Abgeglichene Zeilen werden wie abgeschlossene Befehle nach `keep_days` gelöscht. Alle anderen Befehle bleiben offen, solange ihr Schreibpunkt gesperrt ist (auch durch Hauptschalter oder fehlende Freigabe) oder die Entität keinen gültigen Wert hat.

Werte außerhalb der Grenzen sind Konfigurationsfehler; es wird nichts still korrigiert. Das Protokoll liegt in der eigenen Datei `commands.db` im Datenverzeichnis und wird nur angehängt: Datenbankauslöser verbieten das Ändern und Löschen abgeschlossener Befehle (Ausnahmen sind die beiden Übergänge der Wiederherstellung beim Start und das Aufräumen alter Zeilen). Jede Stunde werden abgeschlossene Befehle gelöscht, die älter als `keep_days` sind (höchstens 500 je Lauf); offene Befehle und solche mit unbekanntem Ausgang bleiben.

## Modbus-Geräte schreiben (Profilblock `write:`)

Ein Gerät, das über ein Profil gelesen wird (Wechselrichter, Zähler am Modbus), kann beschrieben werden, wenn sein **geprüftes** Profil an einem Punkt einen Block `write:` nennt. Mitgeliefert werden Schreibpunkte bisher nur für die **Leistungsgrenze** zweier Growatt-Klassen, MIC/MIN TL-X und S-Serie mit Firmware „G.“ (siehe [Leistungsgrenze](geraet-einrichten.md#leistungsgrenze)). Ihre Profile sind beim Lesen an echten Geräten geprüft, das Setzen der Leistungsgrenze hat ein Anwender an einem MIC 1000 und einem MIC 1500 bestätigt, an der S-Serie ist es noch nicht ausprobiert. Die Leistung folgt erst nach zwei bis drei Minuten. Was gilt:

- **Nur geprüfte Profile.** Es schreibt nur ein Profil mit der Prüfstufe `field_tested` oder `verified_document` (`device_reported` gibt es nur bei fest eingebauten Katalogen wie dem Shelly; eine Profildatei kann es nicht tragen). Ein ungeprüftes Profil, ein nur vom Anwender bestätigtes Gerät und ein lokal geändertes Profil (auch mit einer selbst ergänzten Zeile `write`) schreiben nie. Eine Bestätigung am Gerät gibt kein Schreibrecht.
- **Nie Geräteparameter.** Firmware, Netz- und Schutzparameter, Kommunikationsadresse, Baudrate, Uhrzeit und Werkseinstellungen bekommen keinen Schreibpunkt. Vorgesehen sind nur Zahlenwerte (zum Beispiel eine Wirkleistungsgrenze in %) und Umschalter mit festen, benannten Zuständen (zum Beispiel die Betriebsart).
- **Freigabe wie bei jedem Ausgang.** Hauptschalter, Freigabe je Ausgang, Grenzen und Mindestabstände des Befehlskerns gelten unverändert (siehe „Die vier Schutzebenen“).

Auszug aus einem Profil (Kopf mit `verification`, `defaults`, `variants` und die Adressen der Leseregister sind weggelassen):

```yaml
points:
  export_limit:
    entity: {name: entity.export_limit, entity_type: number, measurement_class: battery_level, unit: "%"}
    stages: {decode: {type: u16}}
    write:
      minimum: 0
      maximum: 100
      step: 1
      address: {address: 40200, table: holding}   # eigene Schreibadresse
      readback: export_limit                      # nötig, weil eine eigene Schreibadresse gesetzt ist; sonst wäre der Punkt nur schreibbar
      persistent: false
      tolerance: 0
      confirm_seconds: 30
      min_interval_seconds: 60
  work_mode:                                       # Umschalter mit benannten Zuständen
    entity: {name: entity.work_mode, entity_type: number, measurement_class: other, unit: null}
    stages: {decode: {type: u16}}
    write: {minimum: 0, maximum: 3, step: 1, values: [0, 1, 3], min_interval_seconds: 300, persistent: true}
```

| Feld | Bedeutung |
|---|---|
| `minimum`, `maximum`, `step` | Grenzen und Schrittweite des Sollwerts |
| `values` | optional: die erlaubten Rohwerte, wenn sie Lücken haben (0, 1, 3); alles andere wird abgelehnt (`write_values_outside` beim Laden, wenn ein Wert außerhalb der Grenzen oder des Schritts liegt) |
| `address` | optional: eigene Schreibadresse (`address`, `table` `holding` oder `coil`); fehlt sie, gilt die Leseadresse, und die muss dann ein Holding-Register oder eine Spule sein (`write_address_missing`) |
| `readback` | optional: der Punkt, der den geschriebenen Wert in derselben Größe und Einheit liefert (`readback_unit_mismatch`). Ohne ihn und bei verschiedenen Adressen gilt der Punkt als **nur schreibbar**: Der Befehl gilt als gesendet, nicht als bestätigt |
| `persistent` | `true` für ein Register, das das Gerät dauerhaft speichert (EEPROM); dann sind mindestens 300 s Pflicht (`write_interval_too_short`) |
| `tolerance` | Vorgabe 0: erlaubte Abweichung beim Rücklesen (und beim Vergleich „unverändert“) |
| `confirm_seconds` | Vorgabe 30: Frist bis zur Bestätigung |
| `min_interval_seconds` | **Pflicht** (`write_interval_missing`): der kürzeste Abstand zwischen zwei Befehlen an diesen Punkt |

Weitere Regeln beim Laden: Der Wert muss sich **exakt** im Register darstellen lassen (Vorzeichen, Bereich, Faktor; `write_not_representable`). Punkte mit `normalize`, `combine`, `formula`, `map` oder `postprocess` lassen sich nicht schreiben. Zur Laufzeit wird nie gerundet: Lässt sich ein Wert nicht exakt darstellen, wird nichts gesendet (`value_not_representable`). Für jeden erlaubten Zustand eines Umschalters brauchen die Sprachdateien des Plugins einen deutschen und einen englischen Text (`value.<punkt>.<code>`).

**Ablauf eines Befehls.** Der Wert wird geprüft (`bad_value`, `out_of_range`, `bad_step`, Abstand `too_soon`), in Registerdaten umgerechnet und in **einer** Verbindungstransaktion mit Vorrang vor dem Lesen gesendet; genau so viele Register, wie der Punkt breit ist. Zuvor liest confluxius den Rücklesepunkt frisch: Steht der Sollwert schon (innerhalb der `tolerance`) im Gerät, wird **nicht geschrieben**; der Befehl gilt als bestätigt, das Protokoll vermerkt „unverändert“ (`unchanged`), und er zählt trotzdem für `min_interval_seconds`. Antwortet das Gerät mit einer Modbus-Ausnahme, wird der Befehl mit `device_rejected_function`, `device_rejected_address` oder `device_rejected_value` abgelehnt; meldet die Gesundheitsprüfung das Gerät als gestört, mit `device_unhealthy`. Ein fehlgeschlagener Schreibvorgang hält das Lesen nicht an.

**EEPROM-Hinweis.** Manche Register (Betriebsart, Leistungsgrenze) speichert das Gerät dauerhaft in Flash oder EEPROM, und dieser Speicher verträgt nur eine begrenzte Zahl Schreibvorgänge. Deshalb ist `min_interval_seconds` Pflicht, bei `persistent: true` mindestens 300 s, und ein unveränderter Wert wird nicht erneut geschrieben. Schreiben Sie aus einer Automation trotzdem nie in Dauerschleife; eine Regel mit einem Auslöser auf einen Wert („bei negativem Strompreis Einspeisung auf 0 %“) schreibt nur beim Übergang.

**Automation.** Die Aktion `set` (siehe [Automationen](automationen.md)) setzt einen solchen Wert aus einer Regel; der Befehlsweg ist derselbe.

## Befehle über die API

Ein angemeldeter `operator` setzt Befehle über `POST /api/v1/commands` ab (Beschreibung im Status-API-Dokument). Ein Befehl braucht alle vier Schutzebenen (siehe oben). Ein Token mit der Rolle `viewer` kann Befehle nur lesen; ein Befehl von dort wird schon vom Zugriffsschutz mit 403 `role_forbidden` abgewiesen, und der Befehlskern prüft die Rolle noch einmal. Ohne angelegten Benutzer ist die API auf Loopback offen, aber `POST /commands` antwortet 401: Befehle gibt es nur mit Anmeldung (Einrichtung siehe „Anmeldung und Benutzer“ in [Betrieb aus den Quellen](betrieb-aus-quellen.md#anmeldung-und-benutzer)). Im Protokoll steht bei API-Befehlen in der Spalte `actor` die Kennung des Tokens; `commands.db` wird beim Öffnen bei Bedarf auf den aktuellen Aufbau gebracht.

Beispiel (Sollwert 40 für eine Entität, mit Wartezeit bis zum Endzustand):

```
curl -s -X POST "http://127.0.0.1:8470/api/v1/commands?wait=10" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"entity_id": "number.beispiel_ladegrenze", "setpoint": "40", "key": "abend-1"}'
```

Für ein eigenes Programm legen Sie unter „Konto“ → „Zugänge für andere Programme“ einen Zugang mit der Rolle „Bediener“ an. Er wird nur einmal angezeigt, gilt unbegrenzt und lässt sich einzeln widerrufen. Er darf alles, was ein Bediener darf; bewahren Sie ihn wie ein Passwort auf. Die `entity_id` nennt `GET /api/v1/outputs` unter `values`.

HTTP 202 heißt nur, dass der Befehl angenommen ist. Mit `?wait=30` steht der Endzustand in `state`: `confirmed` heißt, dass das Gerät den Wert übernommen hat. Den zurückgelesenen Wert zeigt `GET /api/v1/commands/<id>` als `readback`. Bei HTTP 422 steht der Grund in `error.code`; bei `too_soon` nennt `command.retry_after` die Sekunden bis zum nächsten möglichen Befehl.

Mit `GET /api/v1/system/ports` und `POST /api/v1/system/listen` lassen sich serielle Schnittstellen auflisten und passiv abhören, wie mit `--list-ports` und `--listen`; ein Anschluss, den eine Ressource nutzt, wird abgelehnt. Der Verbindungstest einer Instanz (`--probe`) ist über die API noch nicht möglich.

## Wenn `commands.db` nicht geöffnet werden kann

Der Befehlskern ist dann aus (Warnung im Log, `commands.available` ist `false`); Messen, Aufzeichnen und Lesen laufen weiter. Wie bei `closings.db` ersetzt die Plattform die Datei **nicht** durch eine leere und verschiebt sie nicht: Sie bleibt liegen, bis der Administrator handelt (aus einer Sicherung zurückspielen oder die Datei beiseite legen). Die Datei wird mit gesichert (siehe [Sicherung: technische Einzelheiten](sicherung-technik.md)); beim Zurückspielen einer älteren Sicherung ohne diese Datei wird eine vorhandene beiseite gelegt, und es beginnt ein leeres Protokoll.

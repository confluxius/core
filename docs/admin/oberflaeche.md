# Weboberfläche

Die Weboberfläche läuft im Browser und spricht mit der Status-API der Plattform. Sie ist Teil von confluxius und wird vom selben Prozess ausgeliefert, ein zweiter Dienst ist nicht nötig. Sie enthält Anmeldung, Ersteinrichtung, die Übersicht als Startseite, Stammdaten, die Geräteliste mit Live-Werten, den Assistenten zum Einrichten von Geräten (`docs/admin/geraet-einrichten.md`), den Editor für berechnete Werte, die Exporte, die Steuerung von Geräten (Hauptschalter, Freigaben, Bedienelemente), die Liste der Automationen, das Protokoll samt Befehlsprotokoll, Hell/Dunkel und Deutsch/Englisch.

## Aufrufen

Die Oberfläche liegt unter derselben Adresse wie die API, in der Vorgabe `http://127.0.0.1:8470/`. Für den Zugriff aus dem Hausnetz (dann unter `https://<Adresse>:8470/`, mit einem von confluxius erzeugten Zertifikat, vor dem der Browser einmal warnt) muss die Plattform auf einer Netzadresse lauschen und es muss ein Benutzer existieren (siehe „Zugriff vom Arbeitsplatz“ in `betrieb-aus-quellen.md`). Die Oberfläche braucht keine Verbindung ins Internet: Schriften und Skripte kommen vom eigenen Server.

**Rolle „viewer“ (nur lesend):** Wer so angemeldet ist, sieht alle Seiten, kann aber nichts ändern. Die Stammdaten und die Exportziele erscheinen gesperrt mit dem Hinweis auf den lesenden Zugriff; „Neu“, „Gerät bearbeiten“, „Werte bearbeiten“, „Entfernen“, „Daten senden an“, „Speichern“ und das Schalten fehlen. Die Seiten zum Hinzufügen und zum Bearbeiten berechneter Geräte leiten auf die Liste um. Der Server lehnt Änderungen dieser Rolle unabhängig davon ab.

## Hilfe

Der Knopf „Hilfe“ öffnet am Rand das Handbuch (dieselben Seiten wie `docs/admin/`, die der Build in die Oberfläche übernimmt). Das Fenster folgt der Seite, auf der Sie sind, und zeigt nur den dazu passenden Abschnitt samt Unterabschnitten, bei den Stammdaten also zusätzlich „Hell, Dunkel, Sprache“, nicht die ganze Seite des Handbuchs. Unter dem Abschnitt führt „Siehe auch“ zu verwandten Stellen, die darin verlinkt sind; „Ganze Seite: …“ zeigt die ganze Handbuchseite, „Nur den Abschnitt zeigen“ kehrt zurück. Ohne passenden Abschnitt zeigt das Fenster die Einleitung der Seite und ein Inhaltsverzeichnis. Das Handbuch gibt es nur auf Deutsch; Esc oder „Schließen“ schließt das Fenster.

## Ersteinrichtung

Haben Sie unter Linux den ersten Benutzer schon bei der Installation angelegt, melden Sie sich direkt an; die folgenden Schritte entfallen. Die Stammdaten pflegen Sie dann nach der Anmeldung.

1. Beim ersten Start ohne Benutzer legt confluxius die Datei `setup-code.txt` im Datenverzeichnis an. Sie enthält einen Einmalcode.
2. Öffnen Sie die Oberfläche **auf dem Rechner selbst** (`http://127.0.0.1:8470/`). Aus dem Netz verweigert die Plattform die Ersteinrichtung, außer Sie haben unter `web:` in `confluxius.yaml` `host: 0.0.0.0` und `setup_from_network: true` eingetragen (und neu gestartet): Dann geht die Einrichtung auch von einem PC im Heimnetz, unter `https://<Adresse des Geräts>:8470/`, ebenfalls mit dem Einmalcode. **Mit Docker** ist das voreingestellt, und der Einmalcode steht auch im Protokoll des Containers. Der Browser warnt dabei einmal vor dem Zertifikat, das confluxius selbst erzeugt; Einzelheiten und Folgen stehen in `betrieb-aus-quellen.md` unter „Netzbindung“.
3. Wählen Sie „Neu einrichten“ oder „Aus einer Sicherung wiederherstellen“ (siehe unten).
4. Schritt 1: Code aus der Datei, Benutzername und eigenes Passwort (mindestens 12 Zeichen).
5. Schritt 2: Stammdaten (siehe unten). Schritt 3 schließt die Einrichtung ab. Name, Sprache und Standort gelten sofort; ein Neustart ist dafür nicht nötig.

### Aus einer Sicherung wiederherstellen

1. Geben Sie den Einmalcode, die Sicherungsdatei (`.cfxbackup`, bis 4 GB) und das Passwort an, das beim Erstellen der Datei galt.
2. Die Datei wird hochgeladen und vollständig geprüft; bei großen Sicherungen auf kleinen Geräten dauert das einige Minuten. Bei falschem Passwort fragt die Seite nur das Passwort noch einmal.
3. Die Zusammenfassung zeigt Zeitpunkt, Programmversion, Bediener und enthaltene Teile. Hauptschalter und Ausgangsfreigaben kommen auf dem Stand der Sicherung zurück: Läuft das alte Gerät noch, können beide dieselben Geräte schalten.
4. „Jetzt wiederherstellen“: Als Dienst und mit Docker startet confluxius selbst neu, aus den Quellen beenden Sie confluxius und starten es neu. Danach melden Sie sich mit einem Benutzer aus der Sicherung an. Die Konfiguration der Sicherung gilt mit, auch Adresse und Port der Oberfläche.

Scheitert das Einspielen, läuft die Plattform wie zuvor, und die Ersteinrichtung nennt den Grund. Während der Prüfung braucht das Datenverzeichnis Platz für die Datei und das Doppelte ihres Inhalts, dazu 256 MB, die für die laufende Plattform frei bleiben.

## Anmelden

Name und Passwort, dazu „Angemeldet bleiben“. Ohne Haken gilt die Anmeldung nur, bis der Browser-Tab schließt, mit Haken bleibt sie bis zum Ablauf des Tokens (`auth.session_hours`) im Browser. Läuft das Token ab, kehrt die Oberfläche zur Anmeldung zurück und sagt, warum.

Die Sprache der Oberfläche ist die der Plattform (`language`, Deutsch oder Englisch), sobald Sie sie gewählt haben. Solange niemand die Sprache der Plattform gewählt hat, folgt die Oberfläche dem Browser: der ersten Sprache seiner Liste, die confluxius kennt (Deutsch oder Englisch), sonst Englisch. Die Sprache der Plattform wird unter „Stammdaten“ eingestellt; sie gilt nach dem Speichern sofort, in der Oberfläche wie im Server, ohne Neustart. Ohne gespeicherte Wahl gilt für die Plattform die Sprache des Geräts (Deutsch, wenn das Gerät auf Deutsch eingestellt ist, sonst Englisch); die Oberfläche richtet sich dann nach dem Browser. Die Meldungen der Plattform folgen der Sprache der Seite. Die Sprache steht nur in der Datenbank, nie in `confluxius.yaml`: Ein Eintrag `language` in der Datei wird ignoriert (die Plattform schreibt eine Warnung ins Protokoll), und das Feld ist nie gesperrt.

## Stammdaten

Unter „Stammdaten“ stellen Sie Name der Anlage (Pflichtfeld), Sprache der Plattform, Zeitzone und Standort (Breite, Länge, Höhe) ein. Breite und Länge gehören zusammen. Dezimalkomma ist erlaubt.

**Ort suchen.** Über den Feldern für Breite und Länge steht ein Suchfeld. Geben Sie einen Ortsnamen ein (bei Namen, die es mehrfach gibt, hilft die Postleitzahl) und drücken Sie „Koordinaten suchen“ (oder die Eingabetaste). Aus der Trefferliste übernehmen Sie einen Ort per Klick; Breite und Länge sind dann eingetragen, auf vier Nachkommastellen gerundet (etwa 10 m), und lassen sich wie gewohnt von Hand ändern. Die Eingabe von Hand bleibt immer möglich, auch ohne Internetzugang.

- **Was gesendet wird:** Nur der Suchtext und die Sprache gehen an den Suchdienst Nominatim von OpenStreetMap (`nominatim.openstreetmap.org`), dazu die Programmkennung `confluxius/<Version> (support@confluxius.com)`. Der Dienst sieht außerdem die Internetadresse Ihres Anschlusses. Der Server protokolliert den Suchtext nicht.
- **Wann:** Nur auf Ihren Klick, nie beim Tippen und nie beim Öffnen der Seite. Die Suche steht nur zur Verfügung, wenn Sie als Bediener angemeldet sind und der Standort nicht aus der YAML-Datei stammt.
- **Rücksicht auf den Dienst:** höchstens eine Anfrage pro Sekunde (sonst „Bitte warten Sie einen Moment“); gleiche Suchen werden 24 Stunden im Speicher gehalten. Ist der Dienst nicht erreichbar, sagt die Seite es und verweist auf die Handeingabe.
- **Quelle:** © OpenStreetMap-Mitwirkende (ODbL).

- Jede Speicherung legt eine neue **Konfigurationsversion** an und aktiviert sie. Name, Sprache und Standort **gelten sofort**: Abfragen nach Sonnenstand und Uhrzeit, Nachtregeln, Automationen, Statistik und Sicherungsplan folgen dem neuen Standort; Plugins, die den Standort der Anlage nutzen (etwa OpenWeatherMap ohne eigene Koordinaten), werden dafür kurz neu gestartet. Bereits gespeicherte Statistiken bleiben, wie sie sind; eine schon eingeplante Sicherung oder Aufräumaktion kann einmalig noch zur alten Uhrzeit laufen. Werte aus der YAML-Datei wirken erst nach einem Neustart.
- **Wartet eine Änderung auf einen Neustart**, steht auf jeder Seite oben eine farbige Leiste, die beim Scrollen sichtbar bleibt: als Dienst oder im Container mit dem Knopf „confluxius neu starten“, sonst mit dem Hinweis, wie Sie selbst neu starten.
- Steht ein Abschnitt in der YAML-Datei, gehört er der YAML-Datei. Die Oberfläche zeigt ihn dann schreibgeschützt mit dem Hinweis auf die Quelle.
- Haben zwei Browser dieselbe Version geöffnet und speichert einer, bekommt der andere beim Speichern die Meldung „Konfiguration wurde inzwischen geändert“. Die Eingaben bleiben stehen; „Neu laden“ holt den aktuellen Stand.

## Übersicht

Die Übersicht ist die Startseite nach der Anmeldung (`/uebersicht`). Unter der Einleitung steht, ob die laufende Version die neueste ist und wann zuletzt erfolgreich geprüft wurde (etwa „Version 0.11.0 ist aktuell · geprüft am 30.12., 15:10 Uhr“), sonst „Noch nicht auf neue Versionen geprüft“ oder „Die Prüfung auf neue Versionen ist abgeschaltet“. Gibt es eine neuere Version, steht dort stattdessen ein Hinweis mit dem passenden Befehl zum Kopieren: `sudo confluxius-update`, mit Docker `docker compose pull && docker compose up -d`. Darunter stehen Kacheln mit dem Zustand des Geräts, auf dem confluxius läuft; sie werden alle fünf Sekunden neu gelesen (`GET /api/v1/system`):

- **Prozessorlast**, **Taktrate**, **Arbeitsspeicher**, **Auslagerungsspeicher** („nicht eingerichtet“, wenn das System keinen hat), **Speicherplatz** des Datenverzeichnisses und **Datenbank** (Größe, bei gesetzter Grenze „von“ der Grenze). Wo es einen Anteil gibt, zeigt ein Balken ihn.
- **Sonnenaufgang** und **Sonnenuntergang** von heute als Uhrzeit („08:03 Uhr“) am Standort der Anlage, in der Ortszeit des Standorts und nicht der des Browsers. Ohne Standort in den Stammdaten oder in Polartag und Polarnacht steht dort „nicht verfügbar“.

Was sich nicht lesen lässt, zeigt „nicht verfügbar“, reißt die Verbindung zur Plattform ab, „Keine Verbindung“; alte Werte bleiben nie stehen. Darunter listet die Übersicht die Geräte, die Exporte und die Automationen mit ihrem Zustand.

Ganz oben steht, wenn es etwas zu melden gibt, ein gemeldeter Ausfall eines überwachten Geräts mit seinem Beginn und ein Hinweis, wenn Benachrichtigungen nicht ankommen.

## Auswertung

Die Seite „Auswertung“ (`/auswertung`, bis Version 0.10.0 „Energie“) hat zwei Ansichten: die **Bilanz**, mit der sie sich öffnet, und die [Messwerte](#messwerte). Beim Umschalten bleibt der Zeitraum stehen. Die Bilanz zeigt, was Ihre Anlage erzeugt hat, was Sie verbraucht haben und wie viel davon aus dem Netz kam. Sie steht allen Benutzern offen, auch denen, die nur lesen dürfen. Voraussetzung ist, dass Ihre Geräte eine „Rolle in der Energiebilanz“ haben; bei Wechselrichtern und Zählern setzt confluxius sie meist selbst. Wie gerechnet wird, steht unter [Bilanz (Energiefluss)](daten-und-auswertung.md#bilanz-energiefluss).

**Zeitraum.** Oben wählen Sie Tag, Monat oder Jahr. Mit den Pfeilen blättern Sie zurück bis zum ersten Tag mit Werten, „Heute“ führt zurück. Gezählt werden nur volle Stunden, sobald sie vollständig gespeichert sind (in der Voreinstellung gut fünf Minuten nach der vollen Stunde); beim heutigen Tag steht dabei, bis wann. Tage und Stunden richten sich nach der Zeitzone in den Stammdaten, nicht nach der Ihres Browsers.

**Jetzt.** Beim heutigen Tag steht oben die momentane Leistung, aber nur für die Größen, die ein Gerät wirklich meldet. Viele Stromzähler geben ihre Leistung erst nach Eingabe einer PIN am Zähler frei; ohne sie fehlen Netzbezug und Verbrauch in dieser Zeile.

**Speicher.** Haben Sie einen Speicher, steht beim heutigen Tag darunter, wie voll er ist, ob er lädt, entlädt oder ruht, und, wenn das Gerät es meldet, wie viele Amperestunden noch darin sind. „Stand … Uhr“ erscheint, wenn der Wert älter als zwei Minuten ist; bei Akkus über Bluetooth ist das üblich. Bei einer [Batteriegruppe](batteriegruppe.md) führt „Gruppe ansehen“ zu den einzelnen Akkus, und das Strommessgerät am Batteriekabel (Shunt) erscheint nur, solange ein Hinweis oder eine Warnung besteht. Diesen Teil gibt es auch ohne Stromzähler und ohne Solaranlage.

Oft melden mehrere Geräte denselben Speicher: die Akkus, ihr Shunt und der Wechselrichter. confluxius zählt sie nie zusammen, sondern wählt in dieser Reihenfolge:

1. den Ladezustand mit der Rolle „Ladezustand des Speichers“ (unter „Geräte“ bei dem Gerät „Werte bearbeiten“)
2. sonst die Batteriegruppe
3. sonst das einzige Gerät mit einem Ladezustand
4. sonst keinen: Die Seite bittet Sie, einen auszuwählen.

Haben Sie wirklich zwei getrennte Speicher, geben Sie beiden die Rolle; dann stehen beide da. Stellen Sie die Rolle wieder auf „Keine Rolle“, wählt confluxius von selbst. Ist der gewählte Speicher nicht erreichbar, steht dort „nicht verfügbar“, ein anderes Gerät rückt nicht nach.

**Die vier Zahlen:**

| Zahl | Bedeutung |
| --- | --- |
| Erzeugung | Strom, den Ihre Solaranlage erzeugt hat. |
| Verbrauch | Strom, den Sie im Haus verbraucht haben. Ohne eigenen Zähler dafür ist er berechnet: Erzeugung + Netzbezug − Einspeisung, dazu der Akku. |
| Eigenverbrauch | Anteil des Solarstroms, den Sie selbst genutzt und nicht eingespeist haben. |
| Autarkie | Anteil des Verbrauchs, der nicht aus dem Netz kam. |

**Woher kam der Strom, wohin ging die Sonne?** Zwei Balken teilen den Verbrauch und die Erzeugung auf Sonne, Haus, Akku und Netz auf. Lässt sich das nicht sauber trennen, etwa weil der Akku auch aus dem Netz geladen wurde, stehen dort die gemessenen Zahlen. Die Balken verwenden nur Stunden, in denen alle Werte vorliegen; bei Lücken können ihre Zahlen deshalb kleiner sein als die in den Kacheln.

**Verlauf.** Beim Tag ist es eine Kurve der Leistung in Schritten von 15 Minuten, beim Monat ein Balkenpaar je Tag, beim Jahr je Monat. Ein Klick auf einen Balken öffnet den Tag oder Monat. Schraffierte Balken stehen für Zeiträume, in denen Werte fehlen. Die Kurve gibt es, solange die Einzelwerte des Tages noch gespeichert sind (siehe [Historie](daten-und-auswertung.md#historie-rohwerte)), danach Balken je Stunde. Ein Zähler, der keine Leistung meldet, erscheint in der Kurve nicht. „Verlauf als Tabelle“ zeigt dieselben Zahlen zum Ablesen.

**Ladezustand.** Beim Tag folgt eine eigene Kurve, wie voll der Speicher war, mit dem niedrigsten und dem höchsten Stand, in Schritten von 15 Minuten. Sind die Einzelwerte des Tages schon gelöscht, sind es Stundenwerte. Lücken bleiben Lücken. Auch vergangene Tage zeigen den Speicher, der heute ausgewählt ist. In Monat und Jahr gibt es diese Kurve nicht.

**Diese Geräte zählen mit.** Die Liste nennt jedes beteiligte Gerät und seinen Beitrag. Hier sehen Sie am schnellsten, wenn ein Gerät fehlt oder etwas Falsches zählt.

**Welche Rolle für welchen Stromzähler?** Entscheidend ist, wo der Zähler sitzt:

| Zähler | Rolle |
| --- | --- |
| Zähler am Netzanschluss des Hauses | „Netzbezug“ und „Netzeinspeisung“ |
| Eigener Zähler des Versorgers für die Wärmepumpe, neben dem Hauszähler | nur „Netzbezug“; die Einspeisung auf „Keine Rolle“ |
| Zähler für einen Verbraucher hinter dem Hauszähler (Wallbox, Wärmepumpe) | „Keine Rolle“, sonst zählt sein Strom doppelt |
| Eigener Zähler der Solaranlage, wenn die Wechselrichter schon als Erzeugung zählen | „Keine Rolle“ |

Ob ein Zähler neben oder hinter dem Hauszähler sitzt, verraten oft die Zahlen: Hat er im selben Zeitraum mehr gezählt als der Hauszähler, kann er nicht dahinter sitzen, es sei denn, im Haus wurde dazu Solarstrom oder Strom aus dem Akku verbraucht.

**Hinweise** stehen über den Zahlen und sagen, was fehlt oder nicht stimmen kann:

| Hinweis | Was dahintersteckt und was hilft |
| --- | --- |
| Es fehlt ein Gerät für … | Kein Gerät hat diese Rolle, oder es wurde entfernt. Unter „Geräte“ bei dem passenden Gerät „Werte bearbeiten“ öffnen und die „Rolle in der Energiebilanz“ wählen. |
| … wurde in diesem Zeitraum noch von keinem Gerät gemessen | Das Gerät kam erst später dazu. Es ist nichts zu tun. |
| Eingespeist wurde mehr als erzeugt | Oft zählt ein eigener Zähler der Solaranlage als Netzeinspeisung: Er zählt dann den erzeugten Strom ein zweites Mal. Seine Werte auf „Keine Rolle“ stellen. Verbrauch, Eigenverbrauch und Autarkie zeigen so lange „nicht plausibel“. |
| Rechnerisch negativer Verbrauch | Eine Rolle ist falsch oder vertauscht, zum Beispiel Bezug und Einspeisung oder Laden und Entladen. |
| Ganze Kilowattstunden | Der Zähler springt immer um 1 kWh. Bei kleinen Mengen sind die Anteile ungenau, über einen Monat gleicht es sich aus. |
| Laden und Entladen zählen noch nicht mit | Der Speicher meldet eine Leistung, aber kein Gerät liefert Laden und Entladen an die Bilanz. Seiner Leistung die Rolle „Akkuleistung“ geben, aber nur bei einem Gerät. |
| Ohne Standort … | In den Stammdaten den Standort eintragen. Bis dahin ist der Verbrauch nur ein Mindestwert und die Autarkie nicht berechenbar, weil die Nachtstunden fehlen. Erst dann weiß confluxius, dass ein Wechselrichter nachts keine Werte liefern muss. |
| Für … Stunden fehlen Werte | Ein Gerät oder confluxius selbst war nicht erreichbar. Die Summen heißen dann „mindestens“. |
| Menge nachgeholt | Nach einer Unterbrechung hat ein Zähler den Zuwachs auf einmal gemeldet. Liegt die Unterbrechung ganz im gewählten Zeitraum, stimmen alle Zahlen. Begann sie davor, enthält die Summe dieses Zählers auch Strom von vorher; Verbrauch, Eigenverbrauch und Autarkie lassen diese Stunden dann aus. |

Eine geänderte Rolle gilt auf dieser Seite sofort und auch rückwirkend, weil immer mit der heutigen Zuordnung gerechnet wird. Die festgeschriebenen Tagesabschlüsse berichtigt confluxius nur für die letzten 14 Tage. Auf einem kleinen Gerät wie dem Raspberry Pi 2 kann das erste Öffnen eines ganzen Jahres einige Sekunden dauern.

### Messwerte

Die Ansicht „Messwerte“ zeigt den Verlauf jedes gespeicherten Werts, auch von Geräten ohne Rolle in der Energiebilanz: Spannungen, Temperaturen, Ladezustand, Schalter. Am schnellsten kommen Sie über die Geräteliste dorthin: Ein Klick auf den Namen eines Werts öffnet seinen Verlauf von heute. Die Auswahl steht in der Adresse der Seite, Sie können sie als Lesezeichen speichern.

**Auswählen.** Wählen Sie ein Gerät und haken Sie seine Werte an. Zusammen gehen bis zu acht Werte desselben Geräts mit gleicher Einheit, zum Beispiel alle Zellen eines Akkus. Unter „Andere Werte dieses Geräts“ stehen die übrigen; ein Klick wechselt dorthin. Zahlen ohne Einheit und Texte gibt es nur einzeln.

| Wert | Tag | Monat | Jahr |
| --- | --- | --- | --- |
| Zahl mit Einheit (Leistung, Spannung, Temperatur) | Einzelwerte; sind sie schon gelöscht, Stundenmittel | Stundenmittel | Tagesmittel |
| Zähler (kWh) | Balken je Stunde | Balken je Tag | Balken je Monat |
| Schalter, Ja/Nein | Band mit an, aus und unbekannt, dazu als Liste | ebenso, letzte Tage | – |
| Text, Betriebsart | Liste der Änderungen, die neueste oben | ebenso, letzte Tage | – |
| Zahl ohne Einheit | Stufenlinie | ebenso, letzte Tage | – |

- **Zahlen darunter:** kleinster, mittlerer und größter Wert des Zeitraums, bei Zählern die Summe. Heute können sie einige Minuten nachhinken. Bei einem einzelnen Wert aus Stunden- oder Tagesmitteln zeigt eine Fläche, wie weit er schwankte.
- **Die Achse** beginnt bei Linien nicht bei 0, damit auch kleine Unterschiede sichtbar sind. Balken beginnen immer bei 0.
- **Lücken** werden nie überbrückt. Eine Linie endet, wo ein Gerät nicht erreichbar war oder confluxius nichts gespeichert hat. Als Lücke gilt ein Abstand von mehr als 15 Minuten (65 Minuten bei allem, was confluxius nur bei Änderung und sonst stündlich speichert: Schalter, Texte, Zahlen ohne Einheit, Scheinleistung, Blindleistung, Amperestunden); bei Geräten, die selten gelesen werden, mehr als das Dreifache ihres üblichen Abstands. Eine kürzere Pause von confluxius selbst, etwa bei einem Neustart, ist nicht zu sehen. Speichern Sie einen Wert durch eine eigene Regel nur bei Änderung (`on_change`), kann er deshalb Lücken zeigen, die keine sind.
- **Sehr viele Änderungen:** Schaltet etwas in einem Monat mehrere tausend Mal, zeigen Band und Liste nicht jede Änderung. Ein Hinweis steht dann darüber.
- **Aufbewahrung:** Schalter, Texte und Zahlen ohne Einheit gibt es nur, solange die Einzelwerte gespeichert sind, in der Voreinstellung 7 Tage (siehe [Historie](daten-und-auswertung.md#historie-rohwerte)). Ein Jahr gibt es für sie deshalb nicht. Alles andere bleibt als Statistik dauerhaft erhalten.

## Geräte

Die Liste gruppiert nach Art (Stromzähler, Wechselrichter, Shelly …). Jede Zeile zeigt Name und Typ, den Anschluss (Instanz und Plugin), den Hauptwert (die erste Leistungsgröße in W oder kW) und den Zustand als Text mit Punkt. Werte laufen live über den Ereignisstrom; bricht die Verbindung ab, zeigt die Seite einen Hinweis und liest nach dem Wiederverbinden alles neu. „Probleme“ filtert auf Geräte, deren Instanz nicht läuft. Neue Geräte legt der Assistent „+ Gerät einrichten“ an, ohne Neustart (`docs/admin/geraet-einrichten.md`). Jedes im Assistenten angelegte Gerät hat „Bearbeiten“ (Adresse, Rollen) und „Entfernen“ (die Daten bleiben), beides ohne Neustart (`docs/admin/geraet-aendern-entfernen.md`); Geräte aus der YAML-Datei zeigen „Gesperrt“. Entfernte Geräte stehen nicht mehr in der Liste. Wartet eine Änderung auf einen Neustart, sagt das die Leiste oben (siehe „Stammdaten“).

**Reihenfolge ändern.** Mit dem Knopf „Reihenfolge ändern“ über der Liste legen Sie fest, welche Gerätearten oben stehen. Die Pfeile schieben eine Art nach oben oder unten; nach dem Speichern gilt die Reihenfolge sofort und für alle Benutzer, auch auf der Übersicht und bei der Geräteauswahl der Exporte. Kommt später eine neue Geräteart dazu, steht sie am Ende. „Zurücksetzen“ und danach „Speichern“ stellt die ursprüngliche Reihenfolge wieder her. Den Knopf sehen nur Benutzer, die etwas ändern dürfen, und erst ab zwei Gerätearten. Steht `device_order` in `confluxius.yaml`, lässt sich die Reihenfolge nur dort ändern.

Der Zustand sagt, ob das Gerät gerade Werte liefert, nicht nur, ob es eingerichtet ist:

- **Verbunden:** Es kommen gültige Werte an.
- **Nicht erreichbar:** Das Gerät ist eingerichtet, antwortet aber nicht; kein Wert ist verfügbar. Das gilt auch für einen Wechselrichter, der nachts abschaltet.
- **Werte nicht aktuell:** Es gibt Werte, aber die Leistung ist veraltet, oder kein Wert ist gültig.
- **Wartet auf Werte:** Es ist noch kein Wert angekommen.
- **Hat noch nicht geantwortet:** Das Gerät ist eingerichtet, hat sich aber noch nie gemeldet.

Läuft die Einrichtung selbst nicht, steht dort der Grund, zum Beispiel „Einstellungen ungültig“ oder „Angehalten“.

Der Anschluss zeigt Instanz und Plugin, weil die API Port oder Adresse nicht herausgibt.

**Alle Werte:** Jedes Gerät mit Werten hat den Knopf „Alle Werte“ (auch für lesende Konten und Geräte aus der YAML-Datei). Er öffnet unter dem Gerät einen Kasten mit der Liste, „Schließen“ oder die Esc-Taste schließt ihn wieder: Name, aktueller Wert („–“, wenn es gerade keinen gültigen gibt), Kennung und „Kopieren“. Die Kennung ist der Name eines Werts nach außen; beim MQTT-Export lautet das Thema `Basisthema/Kennung`. Sie wird beim ersten Anlegen eines Werts vergeben und ändert sich nicht, wenn Sie das Gerät umbenennen. Home Assistant bildet seine Themen anders; dort tragen die Werte ihre Namen. Lässt der Browser das Kopieren nicht zu, sagt die Seite das; ein Klick auf die Kennung markiert sie dann zum Kopieren von Hand.

Der Assistent „+ Gerät einrichten“ baut sich aus den Angaben der Plugins auf: Er bietet nur Gerätearten an, deren Plugin sich beschreibt, und fragt nur, was das Plugin braucht (serieller Anschluss, Netzwerkadresse mit Zugang, eigene Felder). Netzwerkgeräte nehmen nur Adressen im Heimnetz an (siehe `geraet-einrichten.md`, „Netzwerkgeräte: nur Adressen im Heimnetz“).

## Steuerung

Mit der Steuerung schalten Sie Geräte aus der Geräteliste und setzen Werte, etwa die Leistungsgrenze eines Wechselrichters. Sie ist ab Werk **aus**, und jeder Ausgang ist gesperrt, bis Sie ihn freigeben. Bedienen darf nur die Rolle `operator`; ein `viewer` sieht die Werte wie bisher und den Hauptschalter, kann aber nichts schalten. Die Rolle liest die Oberfläche nach jedem Neuladen neu; solange sie unbekannt ist, gilt sie als nicht berechtigt.

**Hauptschalter.** Unter „Stammdaten“ steht die Gruppe „Steuerung“ mit „Aus“ und „Ein“. Die Änderung wirkt sofort, ohne Neustart, auch auf wartende Befehle. Steht `control` in der YAML-Datei, ist der Schalter nur lesbar und sagt, wo man ihn ändert. Kann „Aus“ nicht gespeichert werden, bleibt die Steuerung trotzdem aus, und die Seite sagt, dass ein Neustart sie wieder einschalten kann. Die Stammdaten teilen sich die Konfigurationsversion mit dem Schalter: Haben Sie dort etwas eingetippt und schalten dann, bleibt die Eingabe stehen, und das Speichern der Stammdaten geht danach durch.

**Freigeben („Schalten“ im Dialog „Gerät bearbeiten“).** Je Ausgang eines Geräts gibt es vier Felder: Name (freiwillig; leer heißt der Ausgang wie sein Wert, den das Feld grau zeigt), „Angeschlossen“ (Licht, Steckdose/Verbraucher, Tor/Tür, Rollladen/Jalousie, Sonstiges), „Schalten erlauben“ und „Vor dem Schalten nachfragen“. Erlauben geht erst, wenn „Angeschlossen“ gewählt ist. Gibt es dort nur eine Möglichkeit (bei einem Wert wie der Leistungsgrenze nur „Sonstiges“), entfällt das Feld und confluxius setzt sie selbst. Wählen Sie „Tor/Tür“, setzt die Seite die Rückfrage von selbst. Eine zurückgenommene Freigabe (der Ausgang fehlte bei einer Erkennung, oder sie stammt aus der Zeit vor 1b) wird als solche gezeigt; Speichern gibt sie wieder frei. Ein Ausgang, den das Gerät seit dem Start nicht gemeldet hat, lässt sich nur sperren. „Schalten“ wird beim Speichern zuerst als eigene Änderung gesendet, der Rest des Dialogs folgt danach; schlägt der Rest fehl, sagt der Dialog, dass „Schalten“ gespeichert ist. Geräte aus der YAML-Datei haben keinen Dialog: Ihre Zeile bekommt den Knopf „Schalten“, der die Freigaben nur zeigt und nennt, wo man sie in der Datei ändert. Ausgänge der Art `value` (eine Zahl oder Auswahl, die das Gerät speichert, etwa die Leistungsgrenze eines Growatt-Wechselrichters) werden genauso freigegeben; ihr Kasten in der Geräteliste hat ein Eingabefeld oder eine Auswahl und „Senden“. In Automationen und Listen heißt ein Ausgang ohne eigenen Namen wie sein Wert.

**Bedienelemente in der Geräteliste.** Unter jeder Zeile steht je freigegebenem Ausgang ein Kasten mit Name, Zustand und Bedienelementen:

| Ausgang | Bedienelemente |
| --- | --- |
| Schalter, Verbraucher | „Ein“ bei Aus, „Aus“ bei Ein; ohne gültigen Zustand beide |
| Schalter mit Tor/Tür | „Auslösen“, daneben „Relais: Ein/Aus“; bei eingeschaltetem Relais zusätzlich „Aus“ |
| Licht | Ein/Aus wie ein Schalter und ein Schieber für die Helligkeit (1 bis 100) |
| Licht mit Tor/Tür | nur „Aus“ und die Helligkeit, nie „Ein“ (die Plattform lehnt es ab) |
| Rollladen | „Auf“, „Stopp“, „Ab“, bei kalibriertem Rollladen ein Schieber für die Position (0 bis 100) |
| Wert (etwa eine Leistungsgrenze) | ein Eingabefeld mit Einheit oder eine Auswahlliste und „Setzen“; ein Wert außerhalb der erlaubten Grenzen oder Schritte wird nicht gesendet, der Hinweis nennt die Grenzen |

Schieber senden beim Loslassen, nicht beim Ziehen. Ist das Gerät nicht erreichbar oder sind seine Werte nicht aktuell, sind alle Elemente außer „Stopp“ gesperrt, und der Grund steht dabei. Ist die Steuerung aus, steht dort „Steuerung ist ausgeschaltet“.

**Rückfrage.** Ist „Vor dem Schalten nachfragen“ gesetzt, erscheint unter dem Ausgang eine Frage („Garagentor: Auslösen?“). „Abbrechen“ hat den Fokus, Enter und Escape brechen also ab; erst „Auslösen“ sendet. Bricht man bei einem Schieber ab, springt er auf den gemeldeten Wert zurück. **„Stopp“ fragt nie** und ist auch gesperrt nutzbar.

**Befehlsstand.** Die Seite sendet jeden Befehl genau einmal und fragt dann jede Sekunde nach, bis er zu Ende ist. Darunter steht, was der Stand ist, nie mehr als bekannt: „wird ausgeführt“, bei Knöpfen am Ende „vom Gerät angenommen“ (das heißt nur: das Gerät hat die Anfrage angenommen, nicht, dass der Rollladen fährt), „keine Bestätigung – bitte am Gerät prüfen“, oder der Grund einer Ablehnung in Worten (bei `too_soon` mit der Wartezeit: „Erst in 5 s wieder möglich“). Geht die Antwort auf das Senden verloren, steht dort „unklar, ob gesendet – siehe Befehlsprotokoll“; die Elemente des Ausgangs (außer „Stopp“) bleiben gesperrt, bis Sie „Verstanden“ drücken, damit ein zweiter Tipp keinen zweiten Impuls auslöst. Ein Neuladen der Seite hebt diese Sperre auf.

**Ein Stopp ist kein Not-Halt.** Er ist ein Befehl wie die anderen, den das Gerät erst annehmen muss. Auch „Aus“ am Hauptschalter hält einen schon fahrenden Rollladen nicht an.

**Befehlsprotokoll.** Im Protokoll gibt es den zweiten Reiter „Befehle“ (Adresse `/protokoll?tab=befehle`) für beide Rollen: die letzten 100 Befehle, wie die Meldungen mit dem neuesten unten (die Liste läuft mit; nach oben gescrollt bleibt sie stehen und zählt neue Befehle), mit Zeit, Gerät, Ausgang, Aktion, Ergebnis, Grund und Herkunft (Bedienung, Automation, Optimierung). „Schritte anzeigen“ klappt die Übergänge eines Befehls auf. Die Liste frischt sich alle 5 Sekunden auf, solange der Reiter offen ist.

## Automationen

Der Menüpunkt „Automationen“ (unter „Exporte“, Adresse `/automationen`) listet die Regeln, die Geräte schalten (Aufbau und Schutz: `docs/admin/automationen.md`). Je Regel stehen dort der Name, der Auslöser in Worten, das letzte Auslösen (Ortszeit), das Ergebnis (ausgeführt, teilweise ausgeführt, fehlgeschlagen, übersprungen) mit dem Grund, und für einen Bediener ein Schalter Ein/Aus. Der Schalter ist gesperrt, wenn die Regeln in `confluxius.yaml` stehen; ein Hinweis sagt das. Eine **unvollständige** Regel (sie zeigt auf ein Gerät oder einen Wert, den es nicht mehr gibt) trägt eine Warnung. Die Liste frischt sich alle 5 Sekunden auf, solange die Seite offen ist; schlägt das Lesen fehl, bleibt der letzte Stand stehen und ein Hinweis sagt es. Wer die Rolle Bediener hat, legt Regeln mit **„Neue Regel“** an und ändert sie mit **„Bearbeiten“** in der Zeile (nicht bei Regeln aus der Datei). Die Seite ist wie bei Home Assistant in drei Abschnitte geteilt: **Sobald** (Auslöser: Uhrzeit mit Wochentagen, Sonne mit Versatz, Wert mit Frist), **Und wenn** (Bedingungen, alle müssen gelten; je Bedingung ein Schalter „Nicht“) und **Dann** (Aktionen, der Reihe nach, mit Pfeilen umsortierbar; „+ Aktion“ fragt nach der Art: Ausgang schalten, Nachricht über ntfy oder Telegram senden, MQTT-Nachricht an einen Broker senden. Bei Nachrichten erklärt das Formular die Platzhalter wie `{zeit}` oder `{sensor.speicher_soc}`; sind die Benachrichtigungen aus oder fehlt ein Broker, sagt es das. Eine MQTT-Nachricht trägt den Hinweis, dass sie an Freigaben und Befehlsprotokoll vorbei geht). Jede Karte lässt sich mit „Bearbeiten“ aufklappen. Werte und Ausgänge wählt man aus Listen; sie heißen dort und in den Texten der Regel nach ihrem Gerät. Textwerte und Auswahlen lassen sich nur auf Gleichheit vergleichen. Gibt es noch keinen Ausgang, den eine Regel schalten kann, sagt die Aktion das. Ein Ausgang, den Automationen nicht schalten würden (nicht freigegeben, oder „Vor dem Schalten nachfragen“ bei allem außer Stopp), trägt eine Warnung; die Regel lässt sich trotzdem speichern und wird dort zur Laufzeit abgelehnt. Die Kennung der Regel bildet die Seite aus dem Namen; sie bleibt danach gleich. Mit „Mehr“ lässt sich der Mindestabstand einstellen (Vorgabe 60 Sekunden). Beim Speichern prüft der Server; ein Fehler steht am betroffenen Abschnitt, ein veralteter Stand wird gemeldet (die Eingaben bleiben stehen). „Abbrechen“ und „Regel löschen“ fragen zuvor nach. Eine Regel mit Aufbau, den der Editor nicht kennt (zum Beispiel verschachtelte Bedingungen aus der Konfiguration), zeigt die Seite schreibgeschützt als Text; Ein/Aus und Löschen sind weiter möglich.

## Benachrichtigungen

Der Menüpunkt „Benachrichtigungen“ (Adresse `/benachrichtigungen`) legt fest, welche Geräte confluxius überwacht und wohin es einen Ausfall meldet: „Senden über“ ntfy oder Telegram; bei ntfy Thema mit „Kopieren“ und „Neues Thema“, eigener Server und Token; bei Telegram die Schritte zum eigenen Bot, sein Token und „Chat suchen“ mit Auswahl des Chats; Testmeldung, Wartezeit, der Haken „Auch melden, wenn eine Sicherung fehlschlägt“, Geräte und bei Solargeräten die Frage „Schweigt nachts?“. Darunter steht, wann zuletzt eine Meldung zugestellt wurde und was noch wartet. Der Test nimmt die eingetippten Werte, auch vor dem Speichern. Die Seite liest den Stand alle fünf Sekunden neu; Eingaben bleiben dabei stehen. Ein Betrachter sieht die Einstellungen, aber nicht das Thema; bei Telegram sieht er den Namen des Chats. Das Telegram-Token zeigt die Seite niemandem. Einrichten, Grenzen und was der Dienst erfährt: [Benachrichtigungen bei Ausfall](benachrichtigungen.md).

## Exporte

Unter „Exporte“ legen Sie fest, wohin confluxius Werte sendet und was jedes Ziel bekommt. Es gibt drei Arten: **MQTT-Export** (ein Thema je Wert), **Home Assistant** über MQTT und **InfluxDB** (Version 1 oder 2). Dieser Abschnitt beschreibt die beiden Ziele an einem MQTT-Broker; was bei InfluxDB anders ist, steht unter [Export nach InfluxDB](daten-und-auswertung.md#export-nach-influxdb). Die Liste zeigt je Ziel die Art, den Zustand, ob der Broker verbunden ist und wie viele Geräte es bekommt.

**Anlegen** („Ziel hinzufügen“) geht in drei Schritten:

1. **Art** wählen.
2. **Verbindung:** Name des Ziels, Adresse und Port des Brokers, Benutzername und Passwort (beides freiwillig, ein Passwort aber nur zusammen mit einem Benutzernamen) und das Basisthema. Unter „Erweitert“ stehen die übrigen Einstellungen des Plugins. „Verbindung testen“ meldet sich beim Broker an und trennt wieder; dabei wird nichts veröffentlicht. Hat ein Name mehrere Adressen (etwa `localhost`: `::1` und `127.0.0.1`), versucht der Test jede der Reihe nach, wie später der Export. Der Test kann einige Sekunden dauern. Weiter geht es nach einem gelungenen Test; schlägt er fehl, zum Beispiel weil der Broker gerade aus ist, gibt es „Trotzdem weiter“.
3. **Was senden:** der Schalter „Neue Geräte automatisch senden“ und je Gerät die Wahl. Erst „Speichern“ legt das Ziel an. Bis dahin wird nichts gesendet und nichts gespeichert.

Das Passwort steht nur in der Geheimnisdatei `secrets.yaml`. Jedes Ziel bekommt eine eigene Verbindung, auch zum selben Broker. Zwei Ziele am selben Broker brauchen verschiedene Basisthemen, sonst meldet die Oberfläche das Basisthema als vergeben.

**Auswahl:** Je Gerät wählen Sie „Alle Werte“, „Ausgewählte Werte“ oder „Nichts“. „Alle Werte“ schließt Werte ein, die das Gerät später dazubekommt, „Ausgewählte Werte“ nicht. Der Schalter bestimmt, wie ein Gerät ohne eigene Wahl anfängt, also auch jedes später eingerichtete. Legen Sie ihn auf der Seite eines bestehenden Ziels um, bleiben die vorhandenen Geräte, wie sie sind; er gilt dann nur für neue. Gesendet wird nie mehr, als die Seite anzeigt. Änderungen wirken sofort, ohne Neustart.

Dieselbe Wahl gibt es beim Gerät unter **„Daten senden an“**: im Dialog „Gerät bearbeiten“, bei Geräten, die sich dort nicht ändern lassen (zum Beispiel aus der YAML-Datei), über den Knopf „Daten senden an“, und im Editor für berechnete Werte (dort nach dem ersten Speichern). Beim Speichern gehen die Änderungen am Gerät und an der Auswahl zusammen in eine Konfigurationsversion.

**Abwählen:** Der MQTT-Export leert das Thema eines abgewählten Werts, damit beim Broker kein alter Wert liegen bleibt. Ist der Broker gerade weg und startet confluxius vor seiner Rückkehr neu, kann der Wert dort stehen bleiben. In Home Assistant wird ein abgewählter Wert „nicht verfügbar“ und bleibt angelegt.

**Ziel entfernen** nimmt Ziel, Verbindung und Passwort weg. Beim Broker oder in Home Assistant bleibt, was dort gespeichert ist; geleert wird dabei nichts.

**Grenzen:**

- Die Oberfläche nimmt Broker im eigenen Netz an. Läuft der Broker auf demselben Rechner wie confluxius, tragen Sie `127.0.0.1` oder `localhost` ein.
- Einen Broker mit TLS oder außerhalb des eigenen Netzes richten Sie in der YAML-Datei ein.
- Name, Verbindung und Einstellungen eines Ziels lassen sich in der Oberfläche nicht nachträglich ändern. Dafür legen Sie das Ziel neu an; **die Auswahl geht dabei verloren**.
- Ziele aus der YAML-Datei sind nur zu sehen. Haben sie dort eigene Listen (`include`, `exclude`), weist die Seite darauf hin, dass die Datei zusätzlich filtert.

Anlegen, Ändern und Entfernen darf nur die Rolle `operator`.

## Konto

Der Menüpunkt „Konto“ (System) hat bis zu drei Abschnitte.

**Mein Passwort** sehen alle Angemeldeten. Sie geben das aktuelle und zweimal das neue Passwort ein; es braucht mindestens 12 Zeichen und muss sich vom aktuellen unterscheiden. Nach der Änderung bleiben Sie in diesem Browser angemeldet, auf allen anderen Geräten melden Sie sich neu an. Ist das aktuelle Passwort falsch, steht die Meldung am Feld, und Sie bleiben angemeldet.

**Benutzer** sehen nur Bediener. Dort legen Sie Benutzer an (Name, Passwort, Rolle „Betrachter“ oder „Bediener“), ändern die Rolle, setzen ein neues Passwort, sperren und entsperren oder löschen einen Benutzer. Ein Rollenwechsel, Sperren und Löschen werden erst nach einer Rückfrage ausgeführt. Jede dieser Änderungen meldet den betroffenen Benutzer überall ab. Es bleibt immer mindestens ein aktiver Bediener; Ihren eigenen Eintrag können Sie hier weder sperren noch löschen noch herabstufen.

**Zugänge für andere Programme** sehen ebenfalls nur Bediener. Ein Zugang ist ein langer Schlüssel für ein Skript oder ein Programm, das auf die Schnittstelle zugreift, ohne dass Sie ein Passwort hinterlegen müssen. Sie vergeben eine Beschriftung und eine Rolle (für reines Auslesen genügt „Betrachter“). Der Schlüssel erscheint **nur einmal** direkt nach dem Anlegen; kopieren Sie ihn dann. Später ist nur noch sichtbar, wann der Zugang angelegt und zuletzt benutzt wurde. „Widerrufen“ sperrt einen Zugang sofort. Die Anmeldungen der Browser stehen hier nicht.

Haben Sie Ihren Zugang verloren, legt `confluxius auth setup --name <Name>` auf dem Gerät selbst einen neuen Bediener an (siehe „Anmeldung und Benutzer“ in `betrieb-aus-quellen.md`).

## Sicherung

Der Menüpunkt „Sicherung“ (System) zeigt oben den **Zustand**: die letzte und die nächste Sicherung, oder warum nicht gesichert wird, dazu, mit wessen Passwort sich die Dateien öffnen. **Ohne dieses Passwort sind sie nicht lesbar.** Nach einem Update oder einer Neueinrichtung beginnt die Sicherung, sobald sich der erste Bediener einmal anmeldet. „Jetzt sichern“ legt sofort eine Datei an.

Unter **Vorhandene Sicherungen** stehen die Dateien mit Zeit und Größe; Bediener laden sie mit „Herunterladen“ auf den eigenen Rechner. Das lohnt sich vor allem, wenn die Seite meldet, dass der Ordner auf demselben Datenträger wie die Daten liegt. Liegt er auf einem Netzlaufwerk oder einem anderen Datenträger, sagt die Seite auch das.

Unter **Einstellungen** wählen Bediener, ob täglich gesichert wird, die Uhrzeit, wie viele Tage aufgehoben werden und bei Bedarf einen anderen Ordner (er muss vorhanden sein). Gespeicherte Änderungen wirken nach einem Neustart. Steht der Abschnitt `storage.backup` in `confluxius.yaml`, werden die Werte nur angezeigt. Betrachter sehen Zustand und Liste, ändern und laden nichts.

Unter **Kopie auf einen anderen Server (SFTP)** richten Bediener ein, dass jede Sicherung zusätzlich auf einen anderen Rechner geht: Server, Port, Benutzer, Ordner, die Anmeldung mit Passwort oder SSH-Schlüssel (dann steht dort der öffentliche Schlüssel dieses Geräts mit „Schlüssel kopieren“), „Verbindung testen“ (beim ersten Mal mit der Frage, ob der Fingerabdruck zu Ihrem Server gehört), „Jetzt kopieren“ und „Einstellungen speichern“. Die Einstellung gilt sofort. Darüber steht, wann zuletzt kopiert wurde oder warum es nicht geklappt hat. Betrachter sehen nur diesen Stand, nicht wohin kopiert wird. Ohne OpenSSH zeigt der Bereich nur einen Hinweis. Schritt für Schritt: [Sicherung und Wiederherstellung](sicherung.md).

Wiederhergestellt wird in der Ersteinrichtung eines Geräts ohne Benutzer (siehe oben) oder auf der Kommandozeile (Schritt für Schritt: [Sicherung und Wiederherstellung](sicherung.md)).

## Protokoll

Der Menüpunkt „Protokoll“ (System) zeigt das Log der Plattform aus dem Ringpuffer (`GET /api/v1/logs`, Größe `logging.ring_buffer_size`) und verfolgt es live: Die Ansicht fragt jede Sekunde nach neuen Einträgen, solange der Browser-Tab sichtbar ist. Die neuesten Einträge stehen unten; steht man am Ende, läuft die Liste mit, scrollt man nach oben, hält sie an und der Knopf „N neue Einträge, nach unten“ springt zurück. „Pause“ hält die Abfrage an, „Fortsetzen“ holt sofort nach. Die Stufe (Debug, Info, Warnung, Fehler; Vorgabe Info) filtert in der API; die Plattform zeichnet nur ab `logging.level` auf (Vorgabe INFO), „Debug“ zeigt also nur dann etwas, wenn dort DEBUG eingestellt ist (ein Satz über dem Protokoll sagt das auch). Die Suche läuft im Browser über Meldung und Logger (einfache Teilzeichenkette ohne Unterscheidung von Groß- und Kleinschreibung). Einträge mit einer Ausnahme zeigen „Stapel anzeigen“. Die Ansicht behält höchstens die letzten 2000 Einträge; die Meldungen sind englisch. Startet die Plattform neu, lädt die Ansicht neu, weil die Zählung wieder bei 1 beginnt. Aus dem Bearbeiten-Dialog eines Geräts führt „Protokoll zu diesem Gerät“ mit dem Instanznamen als Suche hierher.

Der Reiter „Befehle“ zeigt das Protokoll der Befehle an Geräte (siehe „Steuerung“); die Meldungen oben beschreiben das Log der Plattform.

## Hell, Dunkel, Sprache

Unter „Dieser Browser“ in den Stammdaten wählen Sie Automatisch (folgt dem Betriebssystem), Hell oder Dunkel. Das gilt sofort und merkt sich nur dieser Browser; ein Speichern ist nicht nötig. In beiden Darstellungen heben sich Eingabefelder mit eigener Farbe und kräftigerem Rand von der Seite und von Gruppen ab (hell: weiße Felder, dunkel: dunklere Felder). Die Gruppe steht deshalb getrennt oberhalb des Formulars, dessen „Speichern“ nur die Stammdaten der Anlage betrifft. Ohne Browserspeicher gilt die Voreinstellung.

## Bauen aus den Quellen

Die Quellen enthalten die Oberfläche unter `ui/` (Vue 3, Vite). Der Build landet in `src/confluxius/web/ui_dist/` und gehört nicht ins Git; das Wheel enthält ihn. Ohne Build zeigt confluxius unter `/` eine Seite „Oberfläche nicht gebaut“, die API läuft trotzdem.

```
cd ui
npm ci
npm run build        # nach src/confluxius/web/ui_dist/
npm test             # Einheitstests
npm run check        # keine Verweise nach außen im Build
npm run lint         # ESLint: kein any, keine Typumwandlungen, Komplexität bis 15
```

Altlasten aus der Zeit vor ESLint stehen in `eslint-suppressions.json`. Neuer Code muss die Regeln einhalten. Wer eine alte Stelle bereinigt, entfernt sie mit `npx eslint . --prune-suppressions` aus der Datei.

Für die Entwicklung: `npm run dev` startet Vite auf Port 5173 und leitet `/api` an `127.0.0.1:8470` weiter.

## Sicherheit

Die Oberfläche kommt mit strengen Kopfzeilen (`Content-Security-Policy`: nur eigene Quellen, kein Inline-Skript). Das Token liegt im Browser und wird als `Authorization: Bearer` gesendet, nicht als Cookie. Den Ereignisstrom liest die Oberfläche deshalb mit `fetch` statt `EventSource`.

Fehlversuche bremst die Plattform: Nach zehn falschen Passwörtern oder Einmalcodes von einer Adresse nimmt sie von dort nur noch alle 30 Sekunden einen Versuch an und nennt die Wartezeit. Gelungene Anmeldungen zählen nicht. Raten bleibt damit langsam, ist aber nicht ausgeschlossen; mit dem Bedienen wiegt das schwerer: Wer ein Konto errät, kann schalten. Schalten Sie die Steuerung nur in einem Netz ein, dem Sie vertrauen. Eine zurückgespielte Sicherung bringt Hauptschalter und Freigaben ihres Stands mit; prüfen Sie sie danach.

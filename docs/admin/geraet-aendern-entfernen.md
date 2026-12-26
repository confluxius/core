# Geräte ändern und entfernen

Geräte, die Sie im Assistenten angelegt haben, ändern und entfernen Sie in der Weboberfläche, **ohne** die Plattform neu zu starten. Die anderen Geräte messen ungestört weiter, auch wenn sie am selben Anschluss (Bus) hängen.

## Ändern

Jedes Gerät hat in der Geräteliste zwei Knöpfe: **„Gerät bearbeiten“** für alles, was das Gerät als Ganzes betrifft (im Kasten „Allgemein“ Name und Adresse, dazu Einstellungen, Schalten, Daten senden an), und **„Werte bearbeiten“** mit einer Tabelle, in der jeder Wert eine Zeile hat (Anzeige, eigener Name, Rolle). Ein Gerät ohne Werte hat nur „Gerät bearbeiten“. Bei berechneten Geräten öffnet „Gerät bearbeiten“ den Editor mit den Formeln der Werte, ebenfalls unter dem Gerät. Die Knöpfe „Speichern“ und „Abbrechen“ bleiben beim Blättern am unteren Fensterrand. Beim Gerät ist immer nur ein Kasten offen: „Gerät bearbeiten“, „Werte bearbeiten“ und „Alle Werte“ schließen jeweils den anderen. Haben Sie im offenen Dialog etwas geändert und noch nicht gespeichert, fragt confluxius vorher „Ungespeicherte Änderungen verwerfen?“; „Weiter bearbeiten“ behält Ihre Eingaben. Dieselbe Frage kommt, wenn Sie mit ungespeicherten Änderungen über das Menü auf eine andere Seite wechseln; beim Neuladen oder Schließen des Browser-Tabs fragt der Browser selbst nach. Änderbar sind:

- den **Namen** des Geräts,
- die **Adresse am Anschluss** (die Nummer, unter der das Gerät am Bus antwortet),
- die **Rollen** der Werte (zum Beispiel Netzbezug, Netzeinspeisung, Erzeugung),
- die **Namen der Werte** (siehe unten),
- die **Einstellungen** des Geräts (siehe unten), zum Beispiel das Abrufintervall eines Wetterdienstes.

Nicht änderbar sind die Art des Geräts und sein Anschluss. Dazu gehören bei einem seriellen Anschluss **Baudrate, Parität und Stoppbits** und bei einem Netzwerkgerät die **Verbindung** (Adresse, Port, Benutzer und Passwort, zum Beispiel beim Shelly). Dafür das Gerät entfernen und neu einrichten. Lassen Sie den Namen leer, gilt der Name, den das Gerät selbst meldet.

Beim Speichern prüft die Plattform die ganze Konfiguration, hält das Gerät kurz an und startet es mit den neuen Angaben. Gelingt der Start nicht, nimmt sie die Änderung zurück; das Gerät läuft wie vorher, und die Seite sagt es.

## Einstellungen ändern

Geräte → beim Gerät „Gerät bearbeiten“ → Abschnitt „Einstellungen“. Er zeigt die Angaben, die Sie beim Einrichten gemacht haben (zum Beispiel das Abrufintervall), mit ihren aktuellen Werten. Es erscheinen nur Angaben, die sich ändern lassen; ein Gerät ohne solche Angaben zeigt den Abschnitt nicht.

Ändern Sie, was Sie möchten, und wählen Sie „Speichern“. Gesendet wird nur, was Sie wirklich geändert haben; alles andere bleibt unverändert. Das Gerät startet danach **kurz neu** (die Plattform läuft weiter, andere Geräte messen ungestört), und der neue Wert gilt. Ein Neustart von confluxius ist nicht nötig. Änderungen an Einstellungen, Adresse und Rollen können Sie in einem Zug speichern; es gibt dann nur einen kurzen Neustart des Geräts.

Passt eine Angabe nicht (zum Beispiel eine Zahl außerhalb des erlaubten Bereichs oder ein leeres Pflichtfeld), steht der Hinweis am Feld, und es wird nichts geändert. Gelingt der Start des Geräts mit den neuen Angaben nicht, nimmt die Plattform die Änderung **automatisch zurück**: Das Gerät läuft wie vorher, und die Seite sagt es.

## Zugangsschlüssel und Passwörter ändern

Zugangsschlüssel (zum Beispiel der Schlüssel eines Wetterdienstes) werden nie angezeigt, auch nicht verdeckt. Im Abschnitt „Einstellungen“ steht nur „gesetzt“ oder „nicht gesetzt“. Mit „Ändern“ öffnen Sie ein Eingabefeld; der neue Schlüssel ersetzt den alten. „Verwerfen“ schließt das Feld wieder, der alte Schlüssel bleibt. Rühren Sie den Schlüssel nicht an, bleibt er unverändert. Den Schlüssel ganz zu entfernen kann die Schnittstelle, der Dialog bietet es nicht an; ein Pflichtschlüssel lässt sich ohnehin nicht entfernen.

confluxius schreibt den Schlüssel in die **Geheimnisdatei** neben der Konfiguration; in der Konfiguration steht nur ein Verweis darauf. Erst wenn das Gerät mit dem neuen Schlüssel gestartet ist, wird der alte Eintrag aus der Geheimnisdatei gelöscht. Gelingt der Start nicht, nimmt confluxius die Änderung zurück: Der alte Schlüssel gilt weiter, und der neue wird nicht behalten. confluxius löscht nur Einträge, die es selbst angelegt hat (Name `<Gerät>_<Feld>`, zum Beispiel `wetter_appid`). Einträge, die Sie von Hand unter einem anderen Namen in die Geheimnisdatei geschrieben haben, löscht es nie, auch nicht beim Ändern oder Entfernen eines Geräts; ebenso bleibt ein Eintrag stehen, auf den noch ein anderes Gerät oder ein Anschluss verweist. Einträge mit dem Namen `<Gerät>_<Feld>` gehören confluxius und verschwinden, wenn das Gerät sie nicht mehr nutzt; verwenden Sie sie nicht in der Konfigurationsdatei. Beim Entfernen eines Geräts gilt dasselbe: Seine Schlüssel verschwinden aus der Geheimnisdatei, wenn nichts anderes sie noch braucht.

## Angezeigte Werte ändern

In der Geräteliste zeigt jede Zeile ein paar Werte des Geräts. Welche das sind, legt die Plattform je nach Art des Kanals fest:

- **Steckdose oder Relais:** der Zustand (an/aus) und die Leistung.
- **Rolladen:** die Position (in Prozent offen) und die Bewegung (öffnet, schließt, steht). Ein Rolladen, der noch nicht eingemessen ist, zeigt keine Position.
- **Licht:** an/aus und die Helligkeit.
- **Mehrere messende Kanäle:** zusätzlich eine **Summe** der Leistung über alle Kanäle des Geräts.

Pro Zeile zeigt die Plattform von sich aus höchstens fünf Werte, damit die Zeile übersichtlich bleibt.

So wählen Sie selbst aus: Geräte → beim Gerät „Werte bearbeiten“ → Spalte „Anzeigen“. Oben stehen unter „Angezeigt“ die Werte, die die Zeile zeigt, darunter unter „Weitere Werte“ die übrigen; Werte ohne Häkchen lassen sich nicht anzeigen (sie stehen nur für Name und Rolle da).

- Mit dem **Häkchen** schalten Sie einen Wert in der Zeile ein oder aus (höchstens 12 Werte).
- Mit den **Pfeilen** nach oben und unten legen Sie die Reihenfolge fest.
- „**Anzeige zurücksetzen**“ (über der Tabelle, nur wenn Sie eine eigene Auswahl gespeichert haben) setzt die Spalte „Anzeigen“ sofort auf die Voreinstellung des Geräts: Häkchen und Reihenfolge zeigen, was danach gilt. Gespeichert wird das erst mit „Speichern“; ändern Sie vorher wieder ein Häkchen, gilt stattdessen Ihre neue Auswahl. Namen und Rollen setzt der Knopf nicht zurück; einen eigenen Namen nehmen Sie einzeln mit dem „×“ neben dem Feld zurück.

Die Änderung gilt **sofort**: Es gibt keinen Neustart, das Gerät wird nicht angehalten und misst ungestört weiter. Das Speichern ändert nur die Anzeige.

Grenzen:

- Im Dialog lässt sich nicht alles abwählen; mindestens ein Wert bleibt ausgewählt. Wer die Zeile ganz leer will, nutzt die Schnittstelle (leere Liste).
- Die Summe zählt in der Oberfläche die Leistung in W und kW zusammen; die Schnittstelle bietet „Summe der Leistung“ nur bei mindestens zwei Werten in W an.
- Die Anzeige eines Geräts lässt sich erst ändern, wenn es seit dem Start von confluxius Daten geliefert hat (die Schnittstelle antwortet sonst 422).

## Werte umbenennen

Jeder Wert eines Geräts heißt zunächst so, wie das Profil ihn nennt, etwa „Leistung Fläche 1“. Einen eigenen Namen geben Sie so: Geräte → beim Gerät „Werte bearbeiten“ → Spalte „Name“.

- Je Wert gibt es ein Feld. Grau steht darin der Name aus dem Profil; tragen Sie Ihren Namen ein, zum Beispiel „Leistung Süddach“ (höchstens 64 Zeichen).
- Hat ein Wert einen eigenen Namen, steht darunter klein, welchen Profilnamen er ersetzt („statt „Leistung Fläche 1““). Das **×** daneben leert das Feld; nach dem Speichern gilt wieder der Name aus dem Profil. Ein leeres Feld wirkt genauso.
- Die Namen gelten nach „Speichern“ **sofort**, ohne Neustart: in der Geräteliste, bei Rollen, Anzeige, Automationen und berechneten Werten und bei Home Assistant, das die Beschreibung des Werts neu bekommt.

Der Name ändert nur, was Menschen lesen. Die technische Kennung (Entity-ID), der Verlauf, Exporte nach InfluxDB und MQTT (sie senden unter der Kennung) und Verweise in Automationen bleiben unverändert. Die Namen stehen in der Datenbank und damit in der Sicherung; sie bleiben, wenn das Gerät neu startet oder ein Update ein neues Profil bringt. Geräte aus der YAML-Datei lassen sich hier nicht bearbeiten, ihre Werte also auch nicht umbenennen.

## Entfernen

Geräte → „Entfernen“ → Rückfrage → „Ja, entfernen“. Das Gerät wird angehalten und verschwindet aus der Liste. Ein Anschluss wird nur geschlossen, wenn kein anderes Gerät ihn mehr benutzt.

Das geht immer, auch wenn das Gerät gerade nicht erreichbar ist:

- **Das Gerät hat früher geantwortet:** confluxius merkt sich, zu welcher Einrichtung es gehört, auch über einen Neustart.
- **Es hat noch nie geantwortet:** Die Einrichtung steht trotzdem in der Liste, mit dem Zustand „Hat noch nicht geantwortet“ oder dem Grund, warum sie nicht läuft.
- **„Keiner Einrichtung zugeordnet“:** Das Gerät stammt aus einer älteren Version, und confluxius kann es keiner Einrichtung sicher zuordnen. „Entfernen“ nimmt nur dieses Gerät aus der Liste. Meldet es sich wieder, erscheint es erneut.

Nur Geräte aus der YAML-Datei („Gesperrt“) entfernen Sie dort, denn diese Datei ändert confluxius nicht.

**Die Daten bleiben erhalten**: Verlauf, Statistik und Tagesabschlüsse des Geräts werden nicht gelöscht, die Werte gelten danach als verwaist. Richten Sie das Gerät später mit derselben Kennung neu ein, setzt sich der Verlauf fort. Daten tatsächlich löschen kann die Oberfläche noch nicht. Die [Profildatei](geraet-einrichten.md#profil-eines-geräts-anpassen) eines entfernten Geräts wird umbenannt, nicht gelöscht.

## Geräte aus der YAML-Datei

Geräte, die nur in der Konfigurationsdatei stehen, zeigen „Gesperrt“. Sie lassen sich nur dort ändern oder entfernen (danach Neustart). Die API antwortet auf den Versuch mit 409 `from_yaml`.

## Neustart-Knopf

Nur Änderungen, die wirklich einen Neustart brauchen (zum Beispiel ein geänderter Wert in `confluxius.yaml`), zeigen nach dem Speichern den Knopf „confluxius neu starten“. Er erscheint nur, wenn die Plattform als Dienst läuft (`systemd` mit `Restart=always`); sonst zeigt die Seite stattdessen den Befehl zum Starten. Nach dem Klick wartet die Seite und lädt sich selbst neu, sobald die Plattform wieder antwortet.

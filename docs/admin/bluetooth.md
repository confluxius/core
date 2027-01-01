# Akkus über Bluetooth

confluxius liest Akkus mit eingebautem Bluetooth direkt aus, ohne Kabel und ohne die App des Herstellers. Es wird **nur gelesen**: confluxius sendet jedem Akku ausschließlich die eine Anfrage nach seinen Werten.

## Welche Akkus gehen

| Akku | Bluetooth-Name beginnt mit |
| --- | --- |
| Power Queen P-24100BNN160 | `P-24100BNN160-` |
| Hysincere HY24314B | `HY24314B-` |

Beide Profile sind **im Feld getestet**: Ein Anwender liest damit vier Akkus von Power Queen und einen von Hysincere. Andere Modelle derselben Hersteller sprechen oft anders und werden nicht angeboten.

Gelesen werden Ladezustand, Spannung, Strom (positiv beim Laden), Leistung, acht Zellspannungen mit kleinstem und größtem Wert und Spreizung sowie zwei Temperaturen. Beim Power Queen kommen Restkapazität und Kapazität in Amperestunden dazu.

## Was Sie brauchen

- Einen Linux-Rechner mit Bluetooth ab Version 4.0. Viele Raspberry Pi haben es eingebaut; sonst reicht ein USB-Bluetooth-Stick.
- Den Bluetooth-Dienst BlueZ. In Raspberry Pi OS ist er meist schon da, sonst: `sudo apt install bluez`.
- Kurze Wege: Der Rechner sollte im selben Raum wie die Akkus stehen. Metallgehäuse und Wände kosten viel Reichweite.

Im [Docker-Container](docker.md) werden Bluetooth-Akkus nicht unterstützt.

## Akku einrichten

1. **App trennen.** Ein Akku nimmt nur eine Verbindung an. Schließen Sie die App des Herstellers und beenden Sie andere Programme, die den Akku lesen.
2. *Geräte* → „+ Gerät einrichten“ → **Batterie über Bluetooth** → **Akkus suchen**. Die Suche dauert 10 Sekunden, bis zu 40, wenn gerade andere Akkus gelesen werden.
3. **Akku auswählen.** Die Liste zeigt das Modell, die letzten vier Zeichen des Bluetooth-Namens und die Signalstärke. Schon eingerichtete Akkus sind gesperrt. Mit „Adresse selbst eingeben“ geht es auch ohne Suche.
4. **Test.** confluxius liest den Akku einmal. Vergleichen Sie danach einen Wert mit der App. Beides geht nur nacheinander: erst der Test, dann die App.
5. **Name** vergeben, fertig. Weitere Akkus richten Sie genauso ein; sie benutzen dasselbe Funkmodul.

confluxius verbindet sich für jede Abfrage kurz, liest den Akku und trennt sich wieder. Der Takt ist auf 120 Sekunden voreingestellt und lässt sich ab 30 Sekunden wählen. Mehrere Akkus kommen nacheinander an die Reihe.

Scheitert eine Verbindung oder bricht sie ab, versucht confluxius es nach einer Sekunde noch einmal. Erst wenn auch das misslingt, fehlt der Wert bis zur nächsten Abfrage.

Mehrere Akkus lassen sich als [Batteriegruppe](batteriegruppe.md) zusammenrechnen und mit einem Strommessgerät am Batteriekabel (Shunt) vergleichen.

## App und confluxius abwechselnd

Zwischen zwei Abfragen ist der Akku frei, die App kann sich also verbinden. Solange sie verbunden ist, bekommt confluxius keine Werte und zeigt den Akku nach mehreren Versuchen als nicht erreichbar. Schließen Sie die App, erscheint er von selbst wieder. War er lange nicht erreichbar, kann das bis zu zehn Minuten dauern.

## Meldungen und Abhilfe

| Meldung | Was Sie tun können |
| --- | --- |
| Dieser Rechner hat kein Bluetooth. | Einen USB-Bluetooth-Stick einstecken. |
| Der Bluetooth-Dienst läuft nicht. | `sudo apt install bluez`, dann `sudo systemctl enable --now bluetooth`. |
| Bluetooth ist ausgeschaltet. | `sudo rfkill unblock bluetooth`, dann `bluetoothctl power on`. |
| confluxius darf Bluetooth nicht benutzen. | `sudo usermod -aG bluetooth confluxius`, dann `sudo systemctl restart confluxius`. |
| Kein unterstützter Akku gefunden, oder: Der Akku ist nicht zu finden. | App und andere Programme trennen, näher herangehen, prüfen, ob der Akku eingeschaltet ist. Ob ein Akku zu weit weg oder mit der App verbunden ist, kann confluxius nicht unterscheiden. |
| Der Akku hat die Verbindung abgelehnt oder abgebrochen. | Meist ist das Signal zu schwach: Rechner und Akku näher zusammenstellen. |
| Einzelne Werte fehlen immer wieder. | Im Protokoll steht zu jedem Fehlversuch eine Zeile mit dem Gerät und dem Grund: `sudo journalctl -u confluxius -g bluetooth`. `attempt 2 answered` heißt, dass der zweite Versuch gelungen ist. |
| Der Akku antwortet nicht oder nicht wie erwartet. | Vielleicht ist es ein anderes Modell oder eine andere Firmware. Schicken Sie uns eine Rückmeldung. |

## Sicherheit

Beide Akkus verlangen kein Passwort: **Jeder in Funkreichweite kann sie auslesen**, mit der App des Herstellers oder einem anderen Programm. Das ist eine Eigenschaft der Akkus, confluxius kann daran nichts ändern.

Bluetooth-Adresse und Seriennummer kennzeichnen einen Akku eindeutig. confluxius schreibt sie nicht ins Protokoll und macht sie in Rückmeldungen unkenntlich.

## In der Konfigurationsdatei

Die Einträge stehen unter [Bluetooth-Ressourcen](ressourcen-und-verbindungen.md#bluetooth-ressourcen).

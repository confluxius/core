# Mehrere Akkus als eine Batterie

Eine Batteriegruppe rechnet mehrere Akkus zu einer Batterie zusammen: gemeinsamer Ladezustand, Rest, Kapazität und Leistung. Auf Wunsch vergleicht confluxius das Ergebnis mit einem Strommessgerät am Batteriekabel (Shunt), zum Beispiel einem SmartShunt, und meldet sich, wenn beide zu lange auseinanderliegen.

Die Akkus werden dabei nur gelesen. Es braucht mindestens ein Gerät, das einen Ladezustand in Prozent meldet, gleich über welchen Anschluss, auch [über Bluetooth](bluetooth.md).

## Gruppe einrichten

1. Richten Sie zuerst die Akkus und, wenn vorhanden, den Shunt einzeln ein.
2. *Geräte* → „+ Gerät einrichten“ → **Batteriegruppe**.
3. **Name** vergeben und die **Akkus** anhaken, die zusammen eine Batterie bilden. Die Kapazität kommt vom Akku. Meldet er keine, tragen Sie sie in Ah ein; die Ansicht kennzeichnet sie als „eingetragen“.
4. Bei mehreren Akkus die **Schaltung** angeben, siehe unten. confluxius kann sie nicht selbst erkennen.
5. Unter **Vergleichen mit** den Ladezustand des Shunts wählen, wenn Sie den Vergleich möchten.
6. **Speichern.** Die Gruppe steht danach als eigenes Gerät in der Geräteliste. „Gruppe ansehen“ öffnet die Ansicht, „Akkus und Schwellen“ den Editor.

Der Shunt darf nicht selbst zu den Akkus der Gruppe gehören. Eine Batteriegruppe lässt sich nicht in eine andere aufnehmen.

## Schaltung

- **Alle parallel:** Rest und Kapazität aller Akkus werden addiert. Ein großer Akku zählt also mehr als ein kleiner.
- **In Reihe geschaltete Akkus zusammenfassen:** Geben Sie Akkus, die in Reihe geschaltet sind, dieselbe Strangnummer. In einem Strang zählt der schwächste Akku, denn mit ihm ist der Strang leer. Danach werden die Stränge addiert.

Beispiel: zwei Stränge aus je zwei Akkus mit 100 Ah, in jedem Strang einer mit 40 und einer mit 60 Ah Rest. Das ergibt 40 + 40 = 80 von 200 Ah, also 40 %.

## Was die Ansicht zeigt

Oben stehen der gemeinsame Ladezustand, der Wert des Shunts und die **Abweichung** in Prozentpunkten. „+13 Prozentpunkte“ heißt: Der Shunt zeigt 13 Prozentpunkte mehr als die Akkus. Darunter steht jeder Akku mit Ladezustand, Rest, Kapazität und der Zeit seines letzten Werts. Die Zellspreizung erscheint, wenn mindestens ein Akku sie meldet. Die Seite erneuert sich alle 30 Sekunden.

Ladezustand, Rest, Kapazität, Leistung, Abweichung und Stufe sind gewöhnliche Messwerte: Sie stehen im Verlauf, lassen sich exportieren und in [Automationen](automationen.md) verwenden. Die Stufe ist ein Text: `ok`, `hint` (Hinweis) oder `warning` (Warnung).

## Leistung und Energiebilanz

Die Leistung der Gruppe ist die Summe ihrer Akkus, positiv beim Laden. Es gibt sie nur, wenn jeder Akku eine Leistung mit bekannter Richtung meldet; sonst ist sie „nicht verfügbar“, der Ladezustand bleibt davon unberührt. Eine Gruppe, die Sie mit einer früheren Fassung angelegt haben, zeigt sie, nachdem Sie „Akkus und Schwellen“ einmal geöffnet und gespeichert haben.

Auf der Seite „Auswertung“ steht die Gruppe als Ihr [Speicher](oberflaeche.md#auswertung). In der Energiebilanz zählt ihre Leistung zunächst nicht mit, denn oft zählt der Wechselrichter denselben Speicher schon. Tut er das nicht, geben Sie der Leistung der Gruppe unter „Werte bearbeiten“ die Rolle „Akkuleistung“.

## Meldung bei Abweichung

| Einstellung | Vorgabe | Bedeutung |
| --- | --- | --- |
| Hinweis ab | 5 Prozentpunkte | Abweichung, ab der ein Hinweis kommt |
| Warnung ab | 10 Prozentpunkte | Abweichung, ab der eine Warnung kommt |
| Entwarnung unter | 3 Prozentpunkte | darunter gilt wieder alles als in Ordnung |
| Erst nach | 30 Minuten | so lange muss die Abweichung ohne Unterbrechung bestehen, bevor Hinweis oder Warnung kommt; die Entwarnung kommt sofort |

Es zählt der Abstand in beide Richtungen. Je Stufe kommt eine Nachricht, danach erst wieder bei einer neuen Stufe. Ein Neustart wiederholt nichts. Damit Nachrichten ankommen, müssen die [Benachrichtigungen](benachrichtigungen.md) eingerichtet und eingeschaltet sein. Ohne den Haken „Bei Abweichung benachrichtigen“ zeigt confluxius die Stufe nur an.

**Was eine Abweichung bedeutet:** Akku und Shunt zählen den Strom jeder für sich, und kleine Fehler summieren sich, bis der Akku wieder ganz voll war. Eine Abweichung heißt also zuerst: Eine der beiden Zählungen stimmt nicht mehr. Oft gleicht eine Vollladung das aus. Bleibt die Abweichung danach, prüfen Sie die im Shunt eingestellte Kapazität und ob der ganze Strom durch den Shunt fließt. Welcher der beiden Werte stimmt, kann confluxius nicht sagen, und eine Abweichung allein bedeutet noch keinen Defekt.

## Wenn der Vergleich pausiert

Fehlt der Wert eines einzigen Akkus, rechnet confluxius nicht mit dem Rest weiter, denn das Ergebnis wäre falsch. Der gemeinsame Ladezustand ist dann „nicht verfügbar“, der Vergleich pausiert, und die Ansicht nennt das Gerät und die Uhrzeit. Fehlt nur der Shunt, rechnet confluxius die Akkus weiter zusammen. Kommen alle Werte wieder, beginnt die Wartezeit für eine Meldung von vorn.

| Anzeige | Was Sie tun können |
| --- | --- |
| … liefert seit … Uhr keine Werte. | Erreichbarkeit des Geräts prüfen. Bei Bluetooth: Ist die App des Herstellers noch verbunden? Ist das Gerät erreichbar, erhöhen Sie „Messwerte höchstens so alt“ (Vorgabe 5 Minuten): Manche Geräte senden über MQTT nur bei einer Änderung und wirken im Ruhezustand still, andere werden seltener abgefragt. |
| … liefert keinen gültigen Wert. | Das Gerät meldet gerade keine brauchbare Zahl. Hält das an, das Gerät selbst prüfen. |
| … ist nicht mehr vorhanden. | Das Gerät wurde entfernt oder der Wert ausgeschaltet. Unter „Akkus und Schwellen“ den Eintrag abwählen. |
| … liefert Werte, die nicht stimmen können. | Der Ladezustand liegt außerhalb von 0 bis 100 %, oder der Rest ist größer, als die Kapazität erlaubt. Eingetragene Kapazität und das Gerät prüfen. |

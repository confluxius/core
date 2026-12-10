# Netzwerkgerät einrichten

Der Assistent richtet auch Geräte ein, die über das Heimnetz erreichbar sind. Das erste Beispiel ist der **Shelly** (Generation 1 und 2, mit und ohne Passwort); dazu kommt **Tasmota**. Welche Angaben der Assistent verlangt, bestimmt das Plugin des Geräts; der Assistent zeigt nur Gerätearten, deren Plugin sich dafür beschreibt.

## Shelly

1. **Gerätetyp** „Shelly“.
2. **Anschluss.** Tragen Sie die **Adresse** des Shelly in Ihrem Netz ein, zum Beispiel `192.168.178.30` (im Router bei den angemeldeten Geräten zu finden), und den **Port** (leer lassen für 80). Hat das Gerät einen Schutz mit Benutzer und Passwort, tragen Sie beides unter „Zugang“ ein, sonst lassen Sie die Felder leer.
3. **Abfrage.** Wie oft confluxius das Gerät abfragt (Voreinstellung 10 Sekunden).
4. **Test.** confluxius fragt den Shelly einmal ab, auf einer Wegwerf-Konfiguration (nichts davon gelangt in Konfiguration, Datenbank oder Historie). Bei Erfolg zeigt die Seite Modell, Firmware und die gelesenen Werte. Scheitert der Test, nennt die Seite den Grund:
   - *Das Gerät verlangt ein Passwort* oder *Benutzername oder Passwort stimmen nicht*: zurück zum Anschluss und den Zugang eintragen.
   - *Unter dieser Adresse ist nichts erreichbar*: Adresse, Port und Netzwerk prüfen, Gerät einschalten.
   - *Das Gerät antwortet nicht rechtzeitig*.
   - *Unter dieser Adresse antwortet etwas, das nicht dieses Gerät ist*.

   Ein Netzwerkgerät lässt sich nur anlegen, wenn der Test gelingt („Trotzdem anlegen“ gibt es nur bei Geräten, die nachts schweigen, etwa den Wechselrichtern).
5. **Name**, **Zusammenfassung**, **Gerät anlegen.** Das Gerät läuft danach ohne Neustart.

Misst der Shelly Energie, liest confluxius auch die **eingespeiste Energie**, sobald das Gerät sie meldet (Pro 3EM und Pro EM je Phase und gesamt, Plus PM und Schalter mit Leistungsmessung). Der EM und der 3EM der Generation 1 erscheinen mit Leistung, Spannung, Strom, Energie und eingespeister Energie je Zähler.

## Tasmota

Geräte mit Tasmota-Firmware (zum Beispiel ein Sonoff Basic oder ein Sonoff mit Temperaturfühler) richten Sie genauso ein wie einen Shelly: Gerätetyp „Tasmota“, Adresse des Geräts, Port (leer lassen für 80), ein Web-Passwort am Gerät ist bisher **nicht an einem echten Gerät geprüft** (Tasmota erwartet es womöglich als Teil der Adresse statt als Anmeldung); ohne Web-Passwort läuft es. confluxius liest die Relais (ein Schalter je Relais) und alle Fühler, die das Gerät meldet (Temperatur, Luftfeuchte, Luftdruck). Eine Steckdose mit Energiemesser liefert dazu Leistung, Spannung, Strom und die Energie gesamt (in kWh); ein Energiemesser mit mehreren Phasen liefert nur die Energie gesamt. Die Relais lassen sich schalten. Nicht dabei sind Dimmer, Rollläden und Farbe.

## Nur Adressen im Heimnetz

Die Adresse, die Sie eintippen, muss im **eigenen Netz** liegen: private Adressbereiche (`10.x.x.x`, `172.16.x.x` bis `172.31.x.x`, `192.168.x.x`), Link-Local (`169.254.x.x`) und die entsprechenden IPv6-Bereiche. Abgelehnt werden:

- `127.0.0.1`, `::1` und `localhost` (das wäre confluxius selbst oder ein anderer Dienst auf demselben Rechner),
- öffentliche Adressen und Namen, die dorthin zeigen (confluxius soll nicht als Werkzeug dienen, um andere Rechner im Internet anzusprechen),
- Adressen mit Zusatz (`fe80::1%eth0`),
- die Oberfläche von confluxius selbst (eigener Webport).

Ein Name wird aufgelöst; er gilt nur, wenn **alle** Adressen dahinter im Heimnetz liegen, und die Verbindung geht an genau die geprüfte Adresse. Die Meldungen sagen in Klartext, was nicht geht. Die Prüfung gilt für den Test **und** für das Anlegen.

**Was dann?** Ein Gerät mit einer anderen Adresse (etwa über ein VPN, das nicht im Heimnetz liegt) tragen Sie wie bisher in der Konfigurationsdatei ein (YAML); dort gibt es diese Grenze nicht. Dienste im Internet (zum Beispiel ein Wetterdienst) legt das Plugin selbst fest, Sie wählen sie nur aus einer Liste.

## Wo das Passwort bleibt

Das Passwort steht **nicht** in der Konfiguration, in keiner Konfigurationsversion und nicht im Log. Der Assistent schreibt es als Zeile `<kennung>_password: "…"` in die Datei `secrets.yaml` neben der Konfigurationsdatei (Zugriffsrechte wie beim Start eingeschränkt); die Konfiguration enthält nur den Verweis darauf. Scheitert das Anlegen, entfernt der Assistent die Zeile wieder. **Entfernen Sie das Gerät, verschwindet auch die Zeile.** Andere Zeilen und Kommentare in `secrets.yaml` bleiben unberührt.

Das Passwort geht vom Browser nur an die Aufrufe „Test“ und „Gerät anlegen“; es wird nie im Browser gespeichert.

## Für Plugin-Entwickler

Wie ein Plugin sich im Assistenten beschreibt (`wizard = Setup(...)`, Anschlussarten, Voreinstellungen), steht im Handbuch unter „Einrichtung im Assistenten“. Ein Plugin ohne Deklaration erscheint nicht im Assistenten, bleibt aber wie bisher über die Konfigurationsdatei nutzbar.

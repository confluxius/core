# Benachrichtigungen bei Ausfall

confluxius meldet sich auf dem Handy, wenn ein Gerät unerwartet nicht mehr antwortet, und noch einmal, wenn es wieder da ist; ebenso, wenn eine Sicherung fehlschlägt. Die Meldungen laufen wahlweise über [ntfy](https://ntfy.sh), einen freien Dienst mit Apps für Android und iPhone, oder über [Telegram](#telegram). Ab Werk ist nichts eingeschaltet.

## Einrichten

Unter „Senden über“ wählen Sie ntfy oder Telegram. Beide Einstellungen bleiben gespeichert; ein Wechsel ist ein Klick. So richten Sie ntfy ein, Telegram [weiter unten](#telegram):

1. Installieren Sie die App „ntfy“ auf dem Handy.
2. Öffnen Sie in confluxius „Benachrichtigungen“. Die Seite schlägt ein zufälliges Thema vor. Abonnieren Sie genau dieses Thema in der App.
3. Wählen Sie „Testmeldung senden“. Die Seite nennt die Uhrzeit, zu der der Server die Meldung angenommen hat. Ob sie auf dem Handy ankam, sehen Sie nur dort.
4. Haken Sie die Geräte an, die überwacht werden sollen. Neue Geräte sind nicht automatisch dabei; die Seite nennt die Zahl der nicht überwachten.
5. Schalten Sie die Benachrichtigungen ein und speichern Sie. Das gilt sofort, ohne Neustart.

**Das Thema wirkt wie ein Passwort.** Wer es kennt, liest mit und kann selbst Meldungen dorthin schicken. confluxius zeigt es deshalb nur Benutzern mit der Rolle Bediener und bewahrt es in `secrets.yaml` auf. Nach „Neues Thema“ müssen alle Handys das neue abonnieren.

## Was gemeldet wird

- **Ausfall:** Ein Gerät antwortet ohne Unterbrechung länger als die Wartezeit nicht (Vorgabe 15 Minuten, 5 bis 1440). Die Meldung nennt den Beginn und, wenn er höchstens eine Stunde alt ist, den letzten Messwert. Kürzere Störungen bleiben still.
- **Rückkehr:** Die Meldung kommt nur, wenn der Ausfall gemeldet war. Antwortet das Gerät wieder, bevor die Ausfallmeldung zugestellt ist, gibt es eine einzige Meldung über beides.
- **Mehrere Geräte an derselben Verbindung**, etwa an einem RS485-Adapter, stehen in einer gemeinsamen Meldung.
- Entfernen Sie ein Gerät, schalten Sie es ab oder nehmen Sie den Haken weg, endet die Überwachung ohne Meldung.
- **Sicherung fehlgeschlagen:** Schlägt die tägliche oder eine von Hand gestartete Sicherung fehl, kommt eine Meldung mit dem Grund in Worten, etwa „Der Ordner der Sicherung antwortet nicht. Ist das Netzlaufwerk eingeschaltet und erreichbar?“. Weitere Fehlschläge bleiben still, bis eine Sicherung wieder klappt; dann kommt „Sicherung läuft wieder“. Die Meldung nennt weder Pfad noch Server. Der Haken „Auch melden, wenn eine Sicherung fehlschlägt“ (Vorgabe: an) schaltet das ab. Eine Meldung, die sich nicht zustellen lässt, versucht confluxius dreimal im Abstand von zwei Minuten; über einen Neustart hinweg bleibt sie nicht erhalten.
- **Abweichung einer Batteriegruppe:** Liegen der gemeinsame Ladezustand der Akkus und das Strommessgerät am Batteriekabel (Shunt) zu lange auseinander, kommt ein Hinweis oder eine Warnung und später eine Entwarnung. Schwellen und Wartezeit stehen an der [Batteriegruppe](batteriegruppe.md#meldung-bei-abweichung), nicht auf dieser Seite.

Einen gerade offenen Ausfall zeigt auch die Übersicht, sobald er gemeldet ist.

Überwachen lassen sich Geräte mit einer Verbindung. Exportziele und Internetdienste wie Börsenstrompreis oder Wetter stehen nicht in der Liste. Bei **Geräten über MQTT** erkennt confluxius nur den Ausfall des Brokers, nicht den des einzelnen Geräts. Bei Zählern, die ihre Werte per **Multicast** senden (SMA Energy Meter, Sunny Home Manager), zählt jeder Zähler für sich: Schweigt einer, kommt die Meldung auch dann, wenn andere weiter senden. Ein **Gerät über HTTP**, das Verbindungen annimmt, aber jede ohne Antwort schließt, gilt weiter als erreichbar; ein solcher Ausfall wird nicht gemeldet.

Schalten Sie ein überwachtes Gerät in confluxius vorübergehend ab, behält es seinen Haken und wird nach dem Einschalten wieder überwacht.

## Geräte, die nachts schweigen

Viele Wechselrichter schalten sich nach Sonnenuntergang ab. Haken Sie ein solches Gerät an, fragt die Seite „Schweigt nachts?“. Mit „ja“ erwartet confluxius das Schweigen von einer Stunde vor Sonnenuntergang bis eine Stunde nach Sonnenaufgang. Dafür braucht es den Standort in den Stammdaten. Das Gerät startet beim Speichern kurz neu.

Schaltet sich ein Gerät trotz der Antwort „ja“ schon früher ab, etwa bei Schnee oder an einem sehr dunklen Nachmittag, kommt eine Meldung.

Ein Ausfall, der schon gemeldet ist, bleibt über Nacht offen und wird morgens nicht noch einmal gemeldet.

Die Antwort steht als `offline_at_night` am Gerät. Eigene Minuten in der Konfiguration bleiben erhalten, siehe [Plugins und Integrationen](plugins-und-integrationen.md). Bei Geräten aus `confluxius.yaml` zeigt die Seite die Antwort nur an; ändern lässt sie sich dort.

## Wenn eine Meldung nicht hinausgeht

Ohne Internet oder bei einer Störung des Servers wartet die Meldung. confluxius versucht es nach einer Minute wieder und dann in wachsenden Abständen bis zu einer Stunde. Nach 24 Stunden, in denen confluxius lief, wird sie verworfen. Es warten höchstens 50 Meldungen; kommt eine weitere hinzu, entfällt die älteste. Die Uhrzeiten im Text sind die des Ausfalls, nicht die der Zustellung. Nur wenn der Raspberry Pi während des Ausfalls eine falsche Uhrzeit hatte und dann neu startet, können sie falsch sein; verloren geht die Meldung nicht.

Lehnt der Dienst die Meldung ab, zum Beispiel wegen eines falschen Tokens, steht das auf der Seite und in der Übersicht. Der nächste Versuch folgt nach einer Änderung des Wegs (ntfy oder Telegram), von Server, Thema, Token oder Chat, sonst nach einer Stunde. Ein neuer Name für denselben Chat zählt nicht als Änderung.

Im Protokoll steht, wann ein Ausfall oder eine Rückkehr erkannt und wann die Meldung zugestellt wurde, ebenso jede Testmeldung und das Ein- und Ausschalten. Es nennt die Geräte mit ihrer Kennung, nie Thema, Token oder Server.

Gemeldete Ausfälle und wartende Meldungen überstehen einen Neustart (`notifications.json` im Datenverzeichnis). Stürzt confluxius genau beim Senden ab, kann eine Meldung doppelt kommen.

## Grenzen

- **confluxius kann nicht melden, wenn es selbst, der Raspberry Pi oder das Internet ausfällt.** Ein Ausbleiben von Meldungen ist kein Beweis, dass alles läuft.
- Von sich aus meldet confluxius nur Geräte, die nicht antworten, fehlgeschlagene Sicherungen und Abweichungen einer Batteriegruppe, keine Fehlercodes. Eine Nachricht bei einem beliebigen Grenzwert richten Sie als [Automation](automationen.md) ein.
- Die Meldungen ersetzen keine Alarmanlage und keine Schutzeinrichtung.

## Telegram

1. **Bot anlegen:** Öffnen Sie in Telegram den Chat mit @BotFather, senden Sie `/newbot` und wählen Sie einen Namen und einen Benutzernamen (er muss auf `bot` enden). @BotFather antwortet mit einem Link `t.me/…` zu Ihrem Bot und einem Token wie `123456:ABC…`. Ihren Bot finden Sie später auch über `/mybots` bei @BotFather.
2. **Token eintragen:** Wählen Sie auf der Seite „Senden über: Telegram“ und tragen Sie das Token ein.
3. **Dem Bot schreiben:** Öffnen Sie den Chat mit Ihrem neuen Bot, nicht den mit @BotFather. Am einfachsten tippen Sie auf den Link `t.me/…` in der Antwort von @BotFather; oder Sie suchen in Telegram nach dem Benutzernamen des Bots (er endet auf `bot`). Tippen Sie dort auf „Starten“ oder senden Sie `/start`. Vorher darf ein Bot niemandem schreiben.
4. **Chat suchen:** „Chat suchen“ zeigt die Chats, die dem Bot zuletzt geschrieben haben. Wählen Sie Ihren aus.
5. **Testmeldung senden**, Geräte anhaken, einschalten und speichern wie bei ntfy.

- **Gruppe:** Nehmen Sie den Bot in eine Telegram-Gruppe auf, bekommen alle Mitglieder die Meldungen. Schreiben Sie in der Gruppe `/start@NameDesBots`; ein schlichtes `/start` sieht der Bot dort nicht immer.
- **Das Token wirkt wie ein Passwort.** Wer es kennt, schreibt im Namen Ihres Bots. confluxius legt es in `secrets.yaml` ab und zeigt es nach dem Speichern niemandem mehr, auch keinem Bediener.
- **Ein eigener Bot nur für confluxius.** Die Suche liest die Nachrichten an den Bot, ohne sie zu verbrauchen; ein anderes Programm am selben Bot verliert also nichts. Fragt aber schon ein anderes Programm den Bot ab, geht die Suche nicht („Ein anderes Programm fragt diesen Bot schon ab“). Hat der Bot sehr viele Nachrichten, sieht die Suche nur die ältesten 100.
- **Nur 24 Stunden:** Telegram hält Nachrichten an den Bot höchstens einen Tag vor. Findet die Suche nichts, schreiben Sie dem Bot erneut `/start`.
- **Umgezogene Gruppe:** Wird eine Gruppe bei Telegram zur Supergruppe, bekommt sie eine neue Kennung. Die Seite meldet das; suchen Sie den Chat dann erneut.
- **Blockiert:** Haben Sie den Bot blockiert oder aus der Gruppe entfernt, meldet die Seite das, und die Suche bietet diesen Chat nicht mehr an. Schreiben Sie ihm erneut `/start` oder nehmen Sie ihn wieder auf.
- **Neues Token:** Tippen Sie ein neues Token ein, vergisst die Seite den gewählten Chat, denn er gehört womöglich zu einem anderen Bot. Suchen Sie den Chat dann erneut.

## Was Telegram erfährt

Über die Server von Telegram laufen dieselben Angaben wie bei ntfy: die Namen der Geräte, die Uhrzeiten, der letzte Messwert und Ihre Internetadresse. Chats mit einem Bot sind nicht Ende-zu-Ende-verschlüsselt; Telegram kann die Meldungen lesen.

## Was ntfy erfährt

Über den Server laufen die Namen der Geräte, die Uhrzeiten, der letzte Messwert und Ihre Internetadresse. Adressen im Heimnetz, Seriennummern, Kennungen und Fehlertexte setzt confluxius nie in eine Meldung. Enthält der Name eines Geräts einen Teil seiner Seriennummer, lässt die Meldung ihn weg; einen Namen, den Sie selbst vergeben haben, nennt sie unverändert. Wer das nicht möchte, betreibt einen eigenen Server.

## Eigener Server

Unter „Eigener Server und Token“ lassen sich Adresse und Zugangstoken eintragen. Die Adresse besteht nur aus Protokoll, Name und bei Bedarf Port.

- `https://` geht überall. Das Zertifikat muss für das System gültig sein, auf dem confluxius läuft; ein selbst erzeugtes wird sonst abgelehnt, und die Seite meldet den Server als nicht erreichbar.
- `http://` geht nur zu einem anderen Gerät im Heimnetz. Läuft der ntfy-Server auf demselben Gerät wie confluxius, braucht er `https://`.
- Weiterleitungen folgt confluxius nicht.
- Wechseln Sie den Server, geben Sie das Token neu ein. Das alte wird nicht an den neuen Server geschickt.
- Für iPhones braucht der eigene Server die Einstellung `upstream-base-url`, sonst kommen Meldungen verspätet an (siehe die ntfy-Dokumentation).

## In der Konfigurationsdatei

```yaml
notifications:
  enabled: true
  after_minutes: 15            # 5 bis 1440
  devices: [wechselrichter_1, zaehler_haus]   # Kennungen unter integrations
  channel: ntfy                # ntfy (Vorgabe) oder telegram
  ntfy:
    server: https://ntfy.sh    # Vorgabe
    topic: !secret ntfy_topic
    token: !secret ntfy_token  # nur bei geschützten Themen
  telegram:
    token: !secret telegram_token
    chat_id: -1001234567890    # negativ bei Gruppen
    chat_name: Familie         # nur zur Anzeige
```

Steht der Abschnitt in `confluxius.yaml`, gilt er, und die Seite zeigt ihn nur an. Das Thema besteht aus höchstens 64 Buchstaben, Ziffern, `-` und `_`. Mit `channel: telegram` sind Token und `chat_id` Pflicht, das Thema nicht. Die `chat_id` finden Sie am einfachsten über „Chat suchen“ auf der Seite. Geräte, die es nicht gibt, werden übergangen.

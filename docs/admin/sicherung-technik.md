# Sicherung: technische Einzelheiten

Teil der Anleitung [Betrieb aus den Quellen](betrieb-aus-quellen.md), die Grundbetrieb, Konfiguration und Start beschreibt.

Die Anleitung für Anwender steht in [Sicherung und Wiederherstellung](sicherung.md); dieser Abschnitt beschreibt die Einzelheiten.

Eine Sicherung ist **eine verschlüsselte Datei** `confluxius-backup-<JJJJMMTT>T<HHMMSS>Z.cfxbackup` (Zeit in UTC; entsteht in derselben Sekunde eine zweite, endet ihr Name auf `-2`). Sie entsteht im laufenden Betrieb: Die Datenbanken werden mit der Online-Sicherung von SQLite über eine eigene, lesende Verbindung kopiert und geprüft (`integrity_check`), die Aufzeichnung wird nicht angehalten. Enthalten sind

- `confluxius.db` (Verlauf, Statistik, Metadaten), `closings.db` (Tagesabschlüsse), `series.db` (Reihen), `commands.db` (Befehlsprotokoll), `config.db` (Konfigurationsversionen), `auth.db` (Benutzer),
- `config-backup/` (die Notfallkopien der Konfigurationsversionen), `confluxius.yaml` und **`secrets.yaml`**,
- `device-profiles/` (die Profildateien der Geräte, auch die beiseitegelegten),
- `manifest.json` (Format, Zeitpunkt, Plattformversion, je Datei Größe, SHA-256 und Schemaversion, dazu die nicht enthaltenen und die beschädigten Dateien).

Während der Sicherung liegen die Kopien kurz in einem Arbeitsordner `backup-work-*` im Datenverzeichnis; dort und im Ziel muss genug Platz frei sein (grob das Doppelte beziehungsweise Einfache der Datenbankgröße), sonst scheitert der Lauf mit `no_space`. Eine abgebrochene Sicherung hinterlässt nie eine Datei mit gültigem Namen.

## Passwort

Die Datei öffnet sich mit dem Passwort des **ersten Bedieners**, das ist der älteste aktive Benutzer mit der Rolle `operator`. confluxius speichert dieses Passwort nicht: Auf dem Gerät liegt ein eigener Sicherungsschlüssel, der damit verschlossen ist. Er entsteht, sobald der erste Bediener sich einmal anmeldet, sein Passwort ändert oder eingerichtet wird; bis dahin wird nicht gesichert (Zustand `waiting_for_password`). Das gilt auch nach einem Update einer bestehenden Anlage.

- Jede Datei behält das Passwort ihrer Zeit. Nach einem Passwortwechsel (oder wenn ein anderer Benutzer erster Bediener wird) gilt das neue Passwort erst für Dateien, die danach entstehen.
- **Ist das Passwort vergessen, sind die Dateien nicht lesbar.** Es gibt keinen zweiten Weg. Auf dem Gerät selbst, das die Datei angelegt hat, braucht `restore` kein Passwort, solange sein Schlüssel noch derselbe ist.
- Unverschlüsselt lesbar sind nur die Kopfdaten der Datei (Zeitpunkt, Plattformversion, Angaben zum Verschließen des Schlüssels), keine Inhalte.
- Wer Datei und Passwort hat, hat auch die Zugangsdaten aus `secrets.yaml`.

## Zeitgesteuert

Die Sicherung ist ab Werk eingeschaltet. Die Einstellungen ändern Sie auf der Seite „Sicherung“ der Weboberfläche oder in `confluxius.yaml`:

```yaml
storage:
  backup:
    enabled: true      # Vorgabe
    target: ""         # leer: der Standardordner
    time: "03:30"      # Ortszeit
    keep: 7            # Tage (1 bis 365)
    remote:            # Kopie per SFTP, siehe unten
      enabled: false
      host: ""         # Name oder IP-Adresse
      port: 22
      user: ""
      folder: ""       # leer: Home-Verzeichnis des Benutzers
      host_key: ""     # "<Typ> <Base64>", wie bei „Verbindung testen“ bestätigt
      auth: key        # oder password
      # password: !secret backup_sftp   # nur bei auth: password
```

Steht `backup` im Abschnitt `storage` der `confluxius.yaml`, gehören die Einstellungen der Datei; die Oberfläche zeigt die Werte dann nur an. Andere Teile von `storage`, zum Beispiel `history`, sperren die Seite „Sicherung“ nicht. Änderungen wirken nach einem Neustart.

| System | Standardordner | wird angelegt von |
| --- | --- | --- |
| Linux als Dienst | `/var/backups/confluxius` | `install.sh` (nicht von der Plattform) |
| Docker | `/backups` im Container (`CONFLUXIUS_BACKUP_DIR`), ein Ordner des Rechners | dem Image (Startskript) |
| Aus den Quellen | neben dem Datenverzeichnis, mit dem Zusatz `-backups` (`data-backups`) | der Plattform |

Die Umgebungsvariable `CONFLUXIUS_BACKUP_DIR` legt einen anderen Standardordner fest. Ein eigener Ordner unter `target` muss außerhalb des Datenverzeichnisses liegen und **vorhanden** sein (ein nicht eingehängter USB-Stick wird nicht stillschweigend zu einem Verzeichnis auf der Systemplatte); unter Linux muss das Dienstkonto darin schreiben dürfen. Ob der Ordner auf einem Netzlaufwerk liegt (cifs, smb3, nfs, nfs4, sshfs, davfs und ähnliche), auf einem anderen oder demselben Datenträger, liest die Plattform aus `/proc/self/mountinfo` (Feld `target_kind` der Schnittstelle). Jeder Blick auf den Ordner läuft in einem eigenen Thread und wird höchstens zwei Sekunden abgewartet; antwortet er nicht, gilt der Ordner eine halbe Minute lang ohne neues Warten als nicht erreichbar (`target_unreachable`). Liegt der Ordner auf demselben Datenträger wie die Daten, warnt die Plattform beim Start und auf der Seite: Eine Sicherung auf demselben Gerät schützt nicht vor dem Verlust des Geräts. Laden Sie dann gelegentlich eine Datei herunter oder legen Sie `target` auf einen anderen Datenträger.

Gesichert wird einmal am Tag zur eingestellten Ortszeit. Gibt es kurz nach dem Start keine Datei aus den letzten 24 Stunden, wird nachgeholt; gibt es noch gar keine, entsteht die erste, sobald der Schlüssel da ist. Beim Anhalten der Plattform bricht eine laufende Sicherung ab, sobald der gerade laufende Kopier- oder Prüfschritt einer Datenbank endet; bei großen Datenbanken kann das länger dauern, als der Dienst warten darf (`TimeoutStopSec`). Reste eines so beendeten Laufs entfernt ein späterer Start oder Lauf, sobald sie eine Stunde alt sind.

`keep` zählt **Tage**: Von jedem der neuesten `keep` Tage mit einer Sicherung bleibt die neueste Datei, die übrigen werden nach einem gelungenen Lauf entfernt. Die gerade entstandene Datei wird nie entfernt, und Dateien, deren Zeitstempel mehr als einen Tag in der Zukunft liegt (falsch gehende Uhr), bleiben liegen. Entfernt werden nur Dateien mit dem Namensmuster der Sicherung; deshalb braucht jedes Gerät seinen eigenen Ordner. Verzeichnis-Sicherungen aus früheren Fassungen bleiben unangetastet.

Weitere Einstellungen: `pages` (Vorgabe 0: jede Datenbank in einem Schritt) und `pause_ms` (Vorgabe 20, nur bei `pages` über 0). Ein Kopieren in Abschnitten beginnt von vorn, sobald die Plattform dazwischen schreibt, und kann bei großen Datenbanken sehr lange dauern. `include_secrets` hat keine Wirkung mehr (`secrets.yaml` ist immer enthalten); steht es in der Konfiguration, sagt das eine Warnung im Log.

Fehler stehen als `backup failed: <Art>` im Log (je Art einmal); `GET /api/v1/health` zeigt unter `backup` den Zustand (nie den Pfad). Eine beschädigte Datenbank führt zu einer Sicherung ohne sie, `last_error: source_damaged` und einer Logzeile mit dem Dateinamen.

## Kopie per SFTP

Ist `remote.enabled` gesetzt und sind `host`, `user` und `host_key` vollständig, kopiert die Plattform nach jeder geschriebenen Sicherung die Datei auf den Server. Die Einstellung gilt sofort, wenn die Seite sie speichert; aus `confluxius.yaml` nach einem Neustart. Nur unter Linux: Die Plattform ruft das OpenSSH des Systems (`sftp`, `ssh-keyscan` aus `openssh-client`).

- **Anmeldung:** `auth: key` (Vorgabe) oder `auth: password`. Ein auf der Seite eingegebenes Passwort steht in `secrets.yaml` unter `backup_copy_password_<Kennung>` (jedes Mal ein neuer Name), die Konfiguration nennt nur den Verweis; `secrets.yaml` ist Teil jeder verschlüsselten Sicherung. OpenSSH fragt das Passwort über ein kurzlebiges Hilfsskript ab (`SSH_ASKPASS`, ab OpenSSH 8.4), das es aus der Umgebung dieses einen Prozesses liest; es steht in keiner Kommandozeile, keinem Protokoll und nicht im Skript. Je Verbindung gibt es genau einen Versuch, auch wenn der Server mehrere Arten der Passwort-Anmeldung anbietet. Fehlt der Eintrag in `secrets.yaml`, etwa nach `restore` ohne `--with-config`, startet die Plattform normal, nur die Kopie steht still, bis das Passwort neu eingegeben ist. Ohne Passwort gilt die Kopie als unvollständig (`backup_remote_password_needed`).
- **Schlüssel:** ed25519, beim ersten Öffnen der Seite durch einen Bediener erzeugt, in `<Datenverzeichnis>/ssh/id_ed25519` (Ordner 0700, Datei 0600) mit `id_ed25519.pub`. Er ist nicht Teil der Sicherung und bleibt bei einer Wiederherstellung auf demselben Gerät erhalten; ein neues Gerät erzeugt einen neuen, der auf dem Server einzutragen ist.
- **Vertrauen:** Nur der Schlüssel in `host_key` gilt. OpenSSH läuft mit `-F /dev/null`, ohne Agent, mit einer eigenen known_hosts-Datei nur für diesen Lauf, `StrictHostKeyChecking=yes` und, bei der Anmeldung mit Schlüssel, `BatchMode=yes`. Server, Port und Benutzer gehen als `-o`-Werte an einen festen Aliasnamen; `host` und `user` werden gegen strenge Muster geprüft, `folder` darf weder `"`, `\`, `* ? [ ]` noch Steuerzeichen enthalten und nicht mit `-` beginnen.
- **Ablauf:** Unter `folder` legt die Plattform den Ordner des Geräts an, `confluxius-<Rechnername>-<8 Zeichen aus /etc/machine-id>`. Die Datei geht als `<Name>.part` hinüber und wird danach umbenannt; dann entfernt die Plattform dort nach derselben Tage-Regel wie lokal (`keep`) ältere Sicherungen und alte `.part`-Reste. Andere Dateien im Ordner bleiben unangetastet.
- **Fehler:** `copy_auth_failed`, `copy_host_key_changed`, `copy_unreachable`, `copy_folder_missing`, `copy_no_space`, `copy_failed`; im Log als `copy of the backup failed: <Art>`, nie mit dem Text von OpenSSH. Eine fehlgeschlagene Kopie lässt die Sicherung gültig. Mit eingeschalteten Benachrichtigungen kommt je Fehlerserie eine Meldung, beim nächsten Erfolg „läuft wieder“.
- **Zeitgrenzen:** Verbindungsaufbau 15 s, Abbruch nach etwa einer Minute ohne Antwort des Servers, eine Kopie höchstens vier Stunden. Beim Anhalten der Plattform wird eine laufende Kopie beendet.

## Von Hand

In der Weboberfläche: „Jetzt sichern“ auf der Seite „Sicherung“. Auf der Kommandozeile:

```
confluxius backup /mnt/usb/confluxius
```

Das Ziel muss außerhalb des Datenverzeichnisses liegen; ein fehlendes wird hier angelegt. Der Befehl benutzt den Sicherungsschlüssel des Geräts (ohne ihn: `error: no_key`). Die Ausgabe ist JSON (`path`, `size`, `damaged`, `seconds`); bei einem Fehler steht `error: <Stichwort> …` auf stderr und der Ausgangscode ist 1, auch wenn eine Sicherung ohne eine beschädigte Datenbank geschrieben wurde. Die Option `--include-secrets` gibt es noch, sie hat keine Wirkung.

**Unter Linux als Dienst** rufen Sie den Befehl als Dienstkonto auf, nicht als `root`; sonst gehören die Dateien `root`, und die Plattform kann sie weder herunterladen lassen (`backup_unreadable`) noch aufräumen:

```
sudo -u confluxius CONFLUXIUS_CONFIG_DIR=/etc/confluxius CONFLUXIUS_DATA_DIR=/var/lib/confluxius   /opt/confluxius/venv/bin/confluxius backup /var/backups/confluxius
```

## Wiederherstellen

Auf einem Gerät **ohne Benutzer** geht das auch in der Ersteinrichtung der Oberfläche, nur vom Gerät selbst aus oder, mit `web.setup_from_network` (mit Docker voreingestellt), aus dem Heimnetz (ohne Bildschirm: `ssh -L 8470:127.0.0.1:8470 <benutzer>@<gerät>`) und mit dem Einmalcode. Die Datei wird dabei hochgeladen und im Ordner `<Datenverzeichnis>/restore-pending/` (nur für das Dienstkonto) geprüft und vorgemerkt; bis zum Neustart liegen die ausgepackten Daten dort unverschlüsselt, das Passwort wird nicht gespeichert. Eingespielt wird beim nächsten Start, bevor die Konfiguration gelesen und eine Datenbank geöffnet wird, und immer samt `confluxius.yaml` und `secrets.yaml`. Gelingt das nicht, wird der alte Stand zurückgeholt, auch nach einem Stromausfall mitten im Einspielen; das Log nennt `restore failed: <Grund>`. Ein nicht bestätigter Vormerkstand wird beim nächsten Start gelöscht.

Auf der Kommandozeile: Stoppen Sie die Plattform und rufen Sie auf (unter Linux als Dienst wie oben als Dienstkonto, mit denselben Umgebungsvariablen):

```
confluxius restore /pfad/confluxius-backup-20261122T033000Z.cfxbackup --with-config
```

Passt der Schlüssel des Geräts nicht zur Datei, fragt der Befehl nach dem Passwort der Sicherung; mit `--password-stdin` liest er es aus der ersten Zeile der Eingabe. Wurde das Passwort gebraucht, übernimmt das Gerät den Schlüssel der Datei.

- Ohne `--with-config` kommen nur die Daten zurück; `confluxius.yaml` und `secrets.yaml` bleiben, wie sie sind. Mit `--with-config` werden beide ersetzt. Konfigurations- und Datenverzeichnis dürfen auf verschiedenen Datenträgern liegen. Heißt Ihre Konfigurationsdatei anders (`--config /pfad/anlage.yaml`), geben Sie `--config` auch bei `backup` und `restore` an: Gesichert und zurückgespielt wird dann diese Datei.
- Die ganze Datei wird zuerst entpackt und geprüft (Vollständigkeit, nur die bekannten Namen, Prüfsummen, Integrität, Schemaversion). Eine veränderte oder abgeschnittene Datei (`damaged`), ein falsches Passwort (`password_wrong`), eine Sicherung aus einer **neueren** Plattformversion (`schema_too_new`) und eine noch laufende Plattform (`platform_running`) werden abgelehnt, bevor etwas angefasst wird.
- Der ganze Datenstand wird ersetzt. Die bisherigen Datenbanken (samt `-wal`/`-shm`, auch solche, die in der Sicherung fehlen) und `config-backup/` werden nach `<Datenverzeichnis>/before-restore-<Zeit>/` verschoben, nicht gelöscht; scheitert das Einspielen, kommen sie zurück. Die Profildateien der Geräte (`device-profiles/` im Konfigurationsverzeichnis) kommen auch ohne `--with-config` zurück, weil sie zu den Geräten gehören; die vorhandenen werden ebenso beiseitegelegt. Enthält eine Sicherung keine, bleiben die vorhandenen, wie sie sind.
- Alle Anmeldungen der Browser werden beendet. Zugänge für andere Programme gelten weiter, im Stand der Sicherung; auch Benutzer und Passwörter sind die von damals.
- Meldet der Befehl `sessions_not_revoked` oder `key_not_restored`, sind die Daten eingespielt: Ändern Sie im ersten Fall die Passwörter, melden Sie sich im zweiten einmal als erster Bediener an.

Verzeichnis-Sicherungen aus früheren Fassungen (`confluxius-backup-<Zeit>/` mit `manifest.json`) lassen sich weiterhin einspielen, indem man das Verzeichnis angibt; dabei werden keine Anmeldungen beendet.

**Eine Sicherung bringt Freigaben mit.** Mit den Konfigurationsversionen kommen Hauptschalter und Ausgangsfreigaben auf dem Stand der Sicherung zurück, auch solche, die seitdem entzogen oder ausgeschaltet wurden. Was in `confluxius.yaml` steht, kommt nur mit `--with-config` zurück; sonst gilt die vorhandene Datei. Nach einem gelungenen `restore` steht deshalb auf stderr eine Zeile, die mit `note:` beginnt; stdout bleibt reines JSON. Soll nach dem Zurückspielen nichts geschaltet werden können, prüfen Sie nach dem Start sofort `GET /api/v1/control` und `GET /api/v1/outputs` und schalten Sie die Steuerung gegebenenfalls aus. Auf einem zweiten Gerät bedenken Sie, dass es dieselben Geräte schalten kann.

## Schnittstelle

| Aufruf | Rolle | Zweck |
| --- | --- | --- |
| `GET /api/v1/backups` | `viewer` | Zustand, vorhandene Dateien, Einstellungen |
| `POST /api/v1/backups` | `operator` | jetzt sichern |
| `PUT /api/v1/backups/settings` | `operator` | Einstellungen ändern |
| `GET /api/v1/backups/{name}` | `operator` | eine Datei herunterladen |
| `POST /api/v1/backups/remote/scan` | `operator` | Schlüssel und Fingerabdruck eines Servers abfragen |
| `POST /api/v1/backups/remote/test` | `operator` | Kopie mit den eingetippten Werten testen |
| `POST /api/v1/backups/remote/copy` | `operator` | die neueste Sicherung jetzt kopieren |

Einzelheiten: [Status-API](../api/status-api-v1.md).

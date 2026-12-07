# Sicherung und Wiederherstellung

Diese Anleitung erklärt, wie confluxius Ihre Daten sichert und wie Sie sie zurückholen, zum Beispiel auf einem neuen Gerät oder nach einem Defekt der Speicherkarte.

## Das Wichtigste in Kürze

- confluxius sichert **ab Werk täglich um 03:30 Uhr** in **eine verschlüsselte Datei** (`confluxius-backup-<Zeit>.cfxbackup`, Zeit in UTC).
- Die Datei öffnet sich mit dem **Passwort des ersten Bedieners** (der älteste aktive Benutzer mit der Rolle „Bediener“). **Ohne dieses Passwort ist sie nicht lesbar**, es gibt keinen zweiten Weg.
- Die Sicherung beginnt erst, nachdem sich dieser Bediener einmal angemeldet hat (oder eingerichtet wurde beziehungsweise sein Passwort geändert hat).
- **Eine Sicherung auf demselben Gerät schützt nicht vor dem Verlust des Geräts.** Laden Sie regelmäßig eine Datei herunter oder legen Sie die Sicherungen auf einen anderen Datenträger.

## Was in der Datei steht

Der Verlauf und die Statistik, die Tagesabschlüsse, die Reihen, das Befehlsprotokoll, die Geräte und Einstellungen, die Benutzer sowie `confluxius.yaml` und `secrets.yaml`. In `secrets.yaml` stehen Zugangsdaten zu fremden Diensten: Wer die Datei **und** das Passwort hat, hat auch diese.

## Sichern

### Auf der Seite „Sicherung“

Der Menüpunkt „Sicherung“ (System) zeigt die letzte und die nächste Sicherung oder den Grund, warum nicht gesichert wird, und mit wessen Passwort sich die Dateien öffnen.

- **Jetzt sichern** legt sofort eine Datei an. confluxius zeichnet dabei weiter auf.
- **Herunterladen** (nur Bediener) holt eine Datei auf Ihren Rechner. Bei sehr großen Dateien braucht der Browser entsprechend viel Arbeitsspeicher.
- Unter **Einstellungen** (nur Bediener) wählen Sie, ob täglich gesichert wird, die Uhrzeit, wie viele **Tage** aufgehoben werden (Vorgabe 7) und bei Bedarf einen anderen Ordner. Änderungen wirken nach einem Neustart. Steht der Abschnitt `storage` in `confluxius.yaml`, zeigt die Seite die Werte nur an.

### Wo die Dateien liegen

| System | Ordner |
| --- | --- |
| Linux als Dienst | `/var/backups/confluxius` |
| Windows (Archiv) | `data-backups` neben dem Ordner `data` |
| Aus den Quellen | neben dem Datenverzeichnis, mit dem Zusatz `-backups` |

Unter Windows geht der Ordner `data-backups` verloren, wenn Sie den Programmordner löschen.

Ein eigener Ordner (zum Beispiel auf einem USB-Stick) muss **vorhanden** sein, außerhalb des Datenverzeichnisses liegen und unter Linux für das Dienstkonto `confluxius` beschreibbar sein. Geben Sie jedem Gerät seinen eigenen Ordner, denn alte Dateien werden dort automatisch entfernt.

### Passwort wechseln

Jede Datei behält das Passwort, das beim Erstellen galt. Nach einem Passwortwechsel öffnet das neue Passwort nur Dateien, die danach entstehen. Legen Sie am besten gleich mit „Jetzt sichern“ eine neue an.

## Wiederherstellen

**Beim Wiederherstellen wird der ganze Stand ersetzt:** Daten, Geräte, Einstellungen, Benutzer, `confluxius.yaml` und `secrets.yaml` (auf der Kommandozeile die letzten beiden nur mit `--with-config`). Es gelten danach die Benutzer und Passwörter von damals.

Vorher beachten:

- **Läuft das alte Gerät noch, schalten Sie es aus.** Die Sicherung bringt Hauptschalter und Ausgangsfreigaben mit; beide Geräte könnten sonst dieselben Geräte schalten.
- Mit `confluxius.yaml` kommt auch die Adresse der Oberfläche zurück. Danach ist sie möglicherweise unter einem anderen Port erreichbar.
- Das neue Gerät braucht dieselbe oder eine **neuere** Fassung von confluxius als die, mit der gesichert wurde.
- Auf dem Datenträger muss genug Platz sein: für die Datei, für etwa das Doppelte der ausgepackten Daten und 256 MB Reserve.

### Weg 1: In der Ersteinrichtung (neues Gerät)

Dieser Weg steht offen, solange es auf dem Gerät **noch keinen Benutzer** gibt. Er geht nur **vom Gerät selbst** aus.

1. Installieren Sie confluxius wie in der [Installationsanleitung](installation.md) beschrieben. Unter Linux fragt das Skript nach dem ersten Benutzer: **Geben Sie dort `-` ein**, sonst steht dieser Weg nicht offen.
2. Öffnen Sie die Oberfläche auf dem Gerät selbst: `http://127.0.0.1:8470/`.
   Hat das Gerät keinen Bildschirm, bauen Sie von Ihrem Rechner aus einen SSH-Tunnel und öffnen dieselbe Adresse in Ihrem Browser:

   ```
   ssh -L 8470:127.0.0.1:8470 <benutzer>@<gerät>
   ```

   Läuft auf Ihrem Rechner selbst confluxius, nehmen Sie links einen anderen Port, etwa `-L 8471:127.0.0.1:8470`.
3. Wählen Sie **Aus einer Sicherung wiederherstellen**.
4. Geben Sie den **Einmalcode** ein. Er steht in der Datei `setup-code.txt` im Datenverzeichnis, unter Linux: `sudo cat /var/lib/confluxius/setup-code.txt`.
5. Wählen Sie die Datei (bis 4 GB), geben Sie das Passwort ein, das beim Erstellen der Datei galt, und klicken Sie auf **Hochladen und prüfen**. Die Datei wird zuerst nur geprüft. Bei großen Sicherungen dauert das einige Minuten.
6. Sehen Sie sich die Zusammenfassung an (Zeitpunkt, Fassung, Bediener, Inhalt) und klicken Sie auf **Jetzt wiederherstellen**.
7. Eingespielt wird beim nächsten Start:
   - Unter Linux als Dienst startet confluxius selbst neu.
   - Unter Windows beenden Sie confluxius und starten es von Hand neu. Bis dahin können Sie auf der Seite noch **Wiederherstellung abbrechen**.
8. Melden Sie sich mit einem Benutzer **aus der Sicherung** an. Prüfen Sie Hauptschalter und Ausgangsfreigaben.

Enthält die Sicherung keine Benutzer, meldet die Seite das, und Sie legen den ersten Benutzer neu an.

Bis zum Neustart liegen die ausgepackten Daten unverschlüsselt im Ordner `restore-pending` im Datenverzeichnis (unter Linux nur für das Dienstkonto lesbar). Das Passwort wird nicht gespeichert.

### Weg 2: Auf der Kommandozeile (auch auf einem eingerichteten Gerät)

Beenden Sie confluxius vorher.

**Linux:**

```
sudo systemctl stop confluxius
sudo install -o confluxius -g confluxius -m 600 confluxius-backup-<Zeit>.cfxbackup /var/backups/confluxius/
sudo -u confluxius CONFLUXIUS_CONFIG_DIR=/etc/confluxius CONFLUXIUS_DATA_DIR=/var/lib/confluxius \
  /opt/confluxius/venv/bin/confluxius restore /var/backups/confluxius/confluxius-backup-<Zeit>.cfxbackup --with-config
sudo systemctl start confluxius
```

**Windows** (Eingabeaufforderung im entpackten Ordner):

```
set CONFLUXIUS_CONFIG_DIR=%cd%\config
set CONFLUXIUS_DATA_DIR=%cd%\data
python\python.exe -m confluxius restore C:\Pfad\confluxius-backup-<Zeit>.cfxbackup --with-config
```

Der Befehl fragt nach dem Passwort der Sicherung, wenn der Schlüssel des Geräts nicht zur Datei passt. Ohne `--with-config` kommen nur die Daten zurück, die beiden Konfigurationsdateien bleiben, wie sie sind. Alle Anmeldungen der Browser werden beendet.

## Was mit dem alten Stand geschieht

Die bisherigen Daten werden nicht gelöscht, sondern in den Ordner `before-restore-<Zeit>` im Datenverzeichnis verschoben. Scheitert das Einspielen, kommen sie automatisch zurück. **confluxius räumt diese Ordner nie selbst weg.** Löschen Sie sie, wenn alles läuft und Sie den Platz brauchen.

## Wenn etwas nicht klappt

| Meldung | Ursache und Abhilfe |
| --- | --- |
| Die Sicherung beginnt, sobald sich der erste Bediener einmal anmeldet | Es gibt noch keinen Sicherungsschlüssel: Der erste Bediener meldet sich einmal an. |
| Das Passwort passt nicht zu dieser Datei | Es gilt das Passwort, das beim Erstellen der Datei galt. Sie können es erneut versuchen, ohne die Datei neu hochzuladen. |
| Das ist keine Sicherungsdatei von confluxius | Wählen Sie die Datei mit der Endung `.cfxbackup`. |
| Die Datei ist beschädigt oder unvollständig | Laden Sie sie erneut herunter oder nehmen Sie eine ältere. |
| Die Sicherung stammt von einer neueren Programmversion | Aktualisieren Sie zuerst confluxius. |
| Auf dem Datenträger ist nicht genug Platz | Schaffen Sie Platz, zum Beispiel durch Löschen alter `before-restore-…`-Ordner. |
| Die Oberfläche bietet „Aus einer Sicherung wiederherstellen“ nicht an | Es gibt schon einen Benutzer (dann Weg 2), oder Sie greifen nicht vom Gerät selbst zu (SSH-Tunnel). |
| Eine andere Instanz verwendet die Daten | Beenden Sie die andere Instanz und starten Sie neu. |
| Nach dem Einspielen ist die Oberfläche nicht erreichbar | Die Sicherung hat ihre Adresse mitgebracht. Öffnen Sie die Oberfläche unter dem Port, der damals eingestellt war. |

Näheres steht im Log (unter Linux: `journalctl -u confluxius`).

## Mehr dazu

Technische Einzelheiten (Aufbau der Datei, Einstellungen in `confluxius.yaml`, Stichwörter der Fehlermeldungen, Schnittstelle) stehen in [Betrieb aus den Quellen](betrieb-aus-quellen.md#sicherung-und-wiederherstellung).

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

> 🎬 **Video:** [Sichern, herunterladen und per SFTP kopieren](https://youtu.be/Xjv8i4EmBI4) (YouTube)

### Auf der Seite „Sicherung“

Der Menüpunkt „Sicherung“ (System) zeigt die letzte und die nächste Sicherung oder den Grund, warum nicht gesichert wird, und mit wessen Passwort sich die Dateien öffnen.

- **Jetzt sichern** legt sofort eine Datei an. confluxius zeichnet dabei weiter auf.
- **Herunterladen** (nur Bediener) holt eine Datei auf Ihren Rechner. Bei sehr großen Dateien braucht der Browser entsprechend viel Arbeitsspeicher.
- Unter **Einstellungen** (nur Bediener) wählen Sie, ob täglich gesichert wird, die Uhrzeit, wie viele **Tage** aufgehoben werden (Vorgabe 7) und bei Bedarf einen anderen Ordner. Änderungen wirken nach einem Neustart. Steht der Abschnitt `storage.backup` in `confluxius.yaml`, zeigt die Seite die Werte nur an.

### Wo die Dateien liegen

| System | Ordner |
| --- | --- |
| Linux als Dienst | `/var/backups/confluxius` |
| Docker | der Ordner, der als `/backups` eingehängt ist |
| Aus den Quellen | neben dem Datenverzeichnis, mit dem Zusatz `-backups` |

Ein eigener Ordner (zum Beispiel auf einem USB-Stick) muss **vorhanden** sein, außerhalb des Datenverzeichnisses liegen und unter Linux für das Dienstkonto `confluxius` beschreibbar sein. Geben Sie jedem Gerät seinen eigenen Ordner, denn alte Dateien werden dort automatisch entfernt.

### Auf ein Netzlaufwerk sichern

Damit eine Sicherung den Verlust der Speicherkarte übersteht, legen Sie den Ordner auf ein Netzlaufwerk, etwa die NAS-Funktion einer FRITZ!Box, ein NAS (Synology, QNAP) oder eine Windows-Freigabe. Die Dateien sind verschlüsselt; wer Zugriff auf das Netzlaufwerk hat, kann sie ohne das Passwort nicht lesen. So binden Sie eine SMB-Freigabe auf einem Raspberry Pi oder einem anderen Linux-Gerät ein:

1. **Freigabe vorbereiten.** Legen Sie auf dem Netzlaufwerk einen Benutzer mit Schreibrecht an. Bei der FRITZ!Box: „Heimnetz → USB / Speicher → Heimnetzfreigabe“ einschalten und unter „System → FRITZ!Box-Benutzer“ einen Benutzer mit dem Recht „Zugang zu NAS-Inhalten“ (lesen und schreiben) anlegen.
2. **Programm für SMB installieren:**

   ```
   sudo apt install cifs-utils
   ```

3. **Zugangsdaten ablegen**, lesbar nur für root:

   ```
   sudo install -m 600 /dev/null /etc/confluxius-nas
   sudo nano /etc/confluxius-nas
   ```

   Inhalt (Ihre Daten statt der Beispiele):

   ```
   username=sicherung
   password=IhrPasswort
   ```

4. **Einhängepunkt anlegen und in `/etc/fstab` eintragen** (eine Zeile; Adresse und Freigabe anpassen, bei der FRITZ!Box heißt sie meist `FRITZ.NAS`):

   ```
   sudo mkdir -p /mnt/nas
   echo '//fritz.box/FRITZ.NAS /mnt/nas cifs credentials=/etc/confluxius-nas,uid=confluxius,gid=confluxius,file_mode=0600,dir_mode=0700,vers=3.0,nofail,_netdev,x-systemd.automount 0 0' | sudo tee -a /etc/fstab
   sudo systemctl daemon-reload
   ```

   `nofail` und `x-systemd.automount` sorgen dafür, dass das Gerät auch startet, wenn das Netzlaufwerk gerade aus ist; eingehängt wird beim ersten Zugriff.
5. **Einen eigenen Ordner für dieses Gerät anlegen.** Jedes Gerät braucht seinen eigenen Ordner, denn alte Dateien werden dort automatisch entfernt; sichern zwei Geräte in denselben Ordner, löscht das eine die Sicherungen des anderen. Der Gerätename im Ordnernamen hält sie auseinander:

   ```
   sudo -u confluxius mkdir /mnt/nas/confluxius-$(hostname)
   ```

   Meldet der Befehl „Permission denied“ oder „Host is down“, stimmen Benutzer, Passwort oder Adresse in den Schritten 3 und 4 nicht.
6. **In confluxius eintragen:** Seite „Sicherung“ → „Einstellungen“ → Ordner, zum Beispiel `/mnt/nas/confluxius-raspi4`, speichern und confluxius neu starten. Danach „Jetzt sichern“. Die Seite sagt nun „Der Ordner liegt auf einem Netzlaufwerk“.

**Mit Docker** binden Sie die Freigabe auf dem Rechner ein, auf dem der Container läuft (Schritte 2 bis 5, in `/etc/fstab` mit `uid=1000,gid=1000`, den Ordner legen Sie mit `sudo mkdir` an). Statt Schritt 6 tragen Sie den Ordner in der `compose.yaml` links von `:/backups` ein, zum Beispiel `/mnt/nas/confluxius-server:/backups`, und führen `docker compose up -d` aus. In confluxius bleibt das Feld für den Ordner leer.

Ist das Netzlaufwerk zur Zeit der Sicherung nicht erreichbar, schreibt confluxius nicht ersatzweise auf die Speicherkarte: Die Sicherung schlägt fehl, die Seite „Sicherung“ zeigt das, und mit eingerichteten Benachrichtigungen kommt eine Nachricht. Antwortet das Netzlaufwerk nicht, wartet jede Prüfung höchstens zwei Sekunden; danach gilt es eine halbe Minute lang ohne neues Warten als nicht erreichbar. So hält ein ausgeschaltetes Netzlaufwerk confluxius nur einmal kurz auf.

### Zusätzlich auf einen anderen Server kopieren (SFTP)

Statt oder zusätzlich zum Netzlaufwerk kann confluxius jede Sicherung per SFTP auf einen anderen Rechner kopieren: einen NAS mit SSH (Synology, QNAP), einen Linux-Server, einen zweiten Raspberry Pi oder einen gemieteten Speicher mit SFTP-Zugang (etwa eine Storage Box). Die Datei bleibt verschlüsselt. Auf dem Server gilt dieselbe Regel wie hier: Von jedem Tag bleibt die neueste Datei, so viele Tage wie unter „Aufheben (Tage)“ eingestellt.

Die Kopie braucht die Programme `sftp` und `ssh-keyscan` aus dem Paket `openssh-client`, das auf Raspberry Pi OS schon installiert ist. Fehlen sie, zeigt die Seite einen Hinweis.

1. **Benutzer auf dem Server.** Legen Sie dort am besten einen eigenen Benutzer an, etwa `sicherung`, der nur für die Sicherungen da ist und sonst nichts darf. Bei einem Synology-NAS: „Systemsteuerung → Terminal & SNMP → SSH-Dienst aktivieren“ und „Benutzer → Erweitert → Home-Dienst aktivieren“.
2. **Seite „Sicherung“ → „Kopie auf einen anderen Server (SFTP)“.** Tragen Sie Server, Port (meist 22), Benutzer und, wenn gewünscht, einen Ordner ein. Leer bedeutet das Home-Verzeichnis des Benutzers. Der Ordner darf keine Zeichen `* ? [ ]` enthalten. confluxius legt darin selbst einen Ordner für dieses Gerät an, aus dem Gerätenamen und einer kurzen Kennung des Geräts, etwa `confluxius-raspi4-1a2b3c4d`; so kommen sich zwei Geräte am selben Ziel nicht ins Gehege.
3. **Anmeldung wählen.** Am einfachsten ist **„Passwort“**: Tragen Sie das Passwort des Benutzers auf dem Server ein, fertig. confluxius speichert es in der Datei `secrets.yaml` auf diesem Gerät, die nur für das Konto von confluxius lesbar ist, und zeigt es nie wieder an. Lassen Sie das Feld später leer, bleibt es, wie es ist. Ändern Sie Server, Port oder Benutzer, müssen Sie es neu eingeben: Ein gespeichertes Passwort geht nie an einen anderen Server.

   Mit **„SSH-Schlüssel“** liegt kein Passwort auf dem Gerät, dafür müssen Sie den Schlüssel einmal auf dem Server hinterlegen, und der Server muss das zulassen (bei manchem gemieteten Speicher geht es nicht). Die Seite zeigt den öffentlichen Schlüssel dieses Geräts. Kopieren Sie ihn mit „Schlüssel kopieren“ und hängen Sie ihn auf dem Server an die Datei `~/.ssh/authorized_keys` des Benutzers an, zum Beispiel:

   ```
   mkdir -p ~/.ssh && chmod 700 ~/.ssh
   echo 'ssh-ed25519 AAAA… confluxius@raspi4' >> ~/.ssh/authorized_keys
   chmod 600 ~/.ssh/authorized_keys
   ```

   Der geheime Teil des Schlüssels liegt im Datenverzeichnis unter `ssh/` und ist nur für das Konto von confluxius lesbar.
4. **„Verbindung testen“.** Beim ersten Mal zeigt confluxius den Fingerabdruck des Servers (`SHA256:…`) und fragt, ob das Ihr Server ist; vorher geht kein Passwort hinaus. Vergleichen Sie ihn mit dem, was der Server selbst sagt (auf einem Linux-Server: `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`), und klicken Sie bei Übereinstimmung auf „Ja, vertrauen und weiter“. Der Test läuft dann von selbst weiter: Er schreibt eine kleine Probedatei in den Ordner und löscht sie wieder. Gefragt wird erst wieder, wenn Sie Server oder Port ändern. Meldet sich der Server später mit einem anderen Schlüssel, kopiert confluxius nicht mehr und meldet das; „Verbindung testen“ zeigt dann den neuen Fingerabdruck mit einer Warnung.
5. **Haken „Jede Sicherung auf den Server kopieren“ setzen und „Einstellungen speichern“.** Die Einstellung gilt sofort, ohne Neustart. Mit „Jetzt kopieren“ geht die neueste Sicherung gleich hinüber.

Die Seite zeigt, wann zuletzt kopiert wurde, und bei einem Fehler den Grund, etwa „Der Server hat die Anmeldung abgelehnt“. Mit eingerichteten [Benachrichtigungen](benachrichtigungen.md) kommt eine Nachricht, wenn die Kopie fehlschlägt und wenn sie wieder klappt. Schlägt die Kopie fehl, bleibt die Sicherung hier trotzdem gültig.

**Wiederherstellen aus der Kopie:** Laden Sie die Datei vom Server herunter (etwa mit WinSCP, FileZilla oder `sftp`) und spielen Sie sie wie unten beschrieben ein. Server, Benutzer, Ordner, Fingerabdruck und ein gespeichertes Passwort kommen mit der Sicherung zurück, die Kopie läuft dann weiter. Nur bei der Anmeldung mit SSH-Schlüssel ist noch etwas zu tun: Ein neues Gerät hat einen neuen Schlüssel, tragen Sie dessen öffentlichen Schlüssel auf dem Server ein.

### Passwort wechseln

Jede Datei behält das Passwort, das beim Erstellen galt. Nach einem Passwortwechsel öffnet das neue Passwort nur Dateien, die danach entstehen. Legen Sie am besten gleich mit „Jetzt sichern“ eine neue an.

## Wiederherstellen

> 🎬 **Video:** [Sicherung einspielen, auf der Kommandozeile und auf einem neuen Gerät](https://youtu.be/Lambs35Lw9k) (YouTube)

**Beim Wiederherstellen wird der ganze Stand ersetzt:** Daten, Geräte, Einstellungen, Benutzer, `confluxius.yaml` und `secrets.yaml` (auf der Kommandozeile die letzten beiden nur mit `--with-config`). Es gelten danach die Benutzer und Passwörter von damals.

Vorher beachten:

- **Läuft das alte Gerät noch, schalten Sie es aus.** Die Sicherung bringt Hauptschalter und Ausgangsfreigaben mit; beide Geräte könnten sonst dieselben Geräte schalten.
- Mit `confluxius.yaml` kommt auch die Adresse der Oberfläche zurück. Danach ist sie möglicherweise unter einem anderen Port erreichbar. Steht dort eine feste IP-Adresse, die das neue Gerät nicht hat, lauscht confluxius auf allen Adressen des Geräts und nennt das im Log (`web_host_absent`); tragen Sie dann die neue Adresse oder `0.0.0.0` ein.
- Das neue Gerät braucht dieselbe oder eine **neuere** Fassung von confluxius als die, mit der gesichert wurde.
- Auf dem Datenträger muss genug Platz sein: für die Datei, für etwa das Doppelte der ausgepackten Daten und 256 MB Reserve.

### Weg 1: In der Ersteinrichtung (neues Gerät)

Dieser Weg steht offen, solange es auf dem Gerät **noch keinen Benutzer** gibt. Er geht nur **vom Gerät selbst** aus, **mit Docker** auch von einem anderen Rechner im Heimnetz.

1. Installieren Sie confluxius wie in der [Installationsanleitung](installation.md) oder unter [confluxius mit Docker](docker.md) beschrieben. Das Installationsskript für Linux fragt das Skript nach dem ersten Benutzer: **Geben Sie dort `-` ein**, sonst steht dieser Weg nicht offen.
2. Öffnen Sie die Oberfläche auf dem Gerät selbst: `http://127.0.0.1:8470/`. **Mit Docker** öffnen Sie im Heimnetz `https://<Adresse des Rechners>:8470/` und brauchen keinen Tunnel.
   Hat das Gerät keinen Bildschirm, bauen Sie von Ihrem Rechner aus einen SSH-Tunnel und öffnen dieselbe Adresse in Ihrem Browser:

   ```
   ssh -L 8470:127.0.0.1:8470 <benutzer>@<gerät>
   ```

   Läuft auf Ihrem Rechner selbst confluxius, nehmen Sie links einen anderen Port, etwa `-L 8471:127.0.0.1:8470`.
3. Wählen Sie **Aus einer Sicherung wiederherstellen**.
4. Geben Sie den **Einmalcode** ein. Er steht in der Datei `setup-code.txt` im Datenverzeichnis, unter Linux: `sudo cat /var/lib/confluxius/setup-code.txt`. Mit Docker steht er auch im Protokoll des Containers.
5. Wählen Sie die Datei (bis 4 GB), geben Sie das Passwort ein, das beim Erstellen der Datei galt, und klicken Sie auf **Hochladen und prüfen**. Die Datei wird zuerst nur geprüft. Bei großen Sicherungen dauert das einige Minuten.
6. Sehen Sie sich die Zusammenfassung an (Zeitpunkt, Fassung, Bediener, Inhalt) und klicken Sie auf **Jetzt wiederherstellen**.
7. Eingespielt wird beim nächsten Start: Als Dienst und mit Docker startet confluxius selbst neu, aus den Quellen beenden Sie confluxius und starten es neu. Bis dahin können Sie auf der Seite noch **Wiederherstellung abbrechen**.
8. Melden Sie sich mit einem Benutzer **aus der Sicherung** an. Prüfen Sie Hauptschalter und Ausgangsfreigaben.

Enthält die Sicherung keine Benutzer, meldet die Seite das, und Sie legen den ersten Benutzer neu an.

Bis zum Neustart liegen die ausgepackten Daten unverschlüsselt im Ordner `restore-pending` im Datenverzeichnis (nur für das Dienstkonto lesbar). Das Passwort wird nicht gespeichert.

### Weg 2: Auf der Kommandozeile (auch auf einem eingerichteten Gerät)

**Mit Docker** geht es ohne Kommandozeile: Halten Sie den Container an, benennen Sie die Ordner `config` und `data` um (etwa in `config-alt` und `data-alt`), legen Sie beide leer neu an und starten Sie den Container. Danach gilt Weg 1. Der alte Stand bleibt in den umbenannten Ordnern.

**Linux:** Beenden Sie confluxius vorher.

```
sudo systemctl stop confluxius
sudo install -o confluxius -g confluxius -m 600 confluxius-backup-<Zeit>.cfxbackup /var/backups/confluxius/
sudo -u confluxius CONFLUXIUS_CONFIG_DIR=/etc/confluxius CONFLUXIUS_DATA_DIR=/var/lib/confluxius \
  /opt/confluxius/venv/bin/confluxius restore /var/backups/confluxius/confluxius-backup-<Zeit>.cfxbackup --with-config
sudo systemctl start confluxius
```

Der Befehl fragt nach dem Passwort der Sicherung, wenn der Schlüssel des Geräts nicht zur Datei passt. Ohne `--with-config` kommen nur die Daten zurück, die beiden Konfigurationsdateien bleiben, wie sie sind. Die Ausgabe nennt unter `restored` die Datenbanken und unter `configuration` die zurückgespielten Konfigurationsdateien. Der Hinweis zu Hauptschalter und Freigaben am Ende erscheint in der Sprache des Terminals (`LANG`). Alle Anmeldungen der Browser werden beendet.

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
| Nach dem Einspielen ist die Oberfläche nicht erreichbar | Die Sicherung hat ihre Adresse mitgebracht. Öffnen Sie die Oberfläche unter dem Port, der damals eingestellt war. Eine feste IP-Adresse, die das Gerät nicht hat, ersetzt confluxius durch alle Adressen des Geräts (`web_host_absent` im Log). |

Näheres steht im Log (unter Linux: `journalctl -u confluxius`).

## Mehr dazu

Technische Einzelheiten (Aufbau der Datei, Einstellungen in `confluxius.yaml`, Stichwörter der Fehlermeldungen, Schnittstelle) stehen in [Sicherung: technische Einzelheiten](sicherung-technik.md).

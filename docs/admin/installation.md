# confluxius installieren

Diese Anleitung ist für Sie, wenn Sie confluxius auf einem Raspberry Pi oder einem anderen Linux-Rechner einrichten möchten, ohne Entwicklerwerkzeuge. Sie bekommen dafür ein fertiges Archiv. Für ein NAS (etwa Synology), einen Server oder Proxmox gibt es ein Docker-Image: [confluxius mit Docker](docker.md). Wer confluxius aus dem Quellcode betreiben möchte, liest [Betrieb aus den Quellen](betrieb-aus-quellen.md).

## Linux (zum Beispiel Raspberry Pi)

> 🎬 **Video:** [Installieren und starten auf dem Raspberry Pi](https://youtu.be/k2pOkTMhdp8) (YouTube)

**Was Sie brauchen:**
- Einen Rechner mit Python 3.11 oder neuer samt dem Paket für virtuelle Umgebungen. Raspberry Pi OS auf Basis von Debian 12 oder 13 bringt beides meist mit; fehlt das Paket, nennt das Skript den Befehl (`sudo apt install python3-venv`). Ältere Systeme (zum Beispiel Raspbian 11) sind zu alt; das Skript meldet es und ändert nichts.
- Internetzugang während der Installation.
- Das Archiv `confluxius-<Version>-linux.tar.gz`.

**Installieren:**

```
tar xzf confluxius-<Version>-linux.tar.gz
cd confluxius-<Version>
sudo ./install.sh
```

In einem schlanken Container (zum Beispiel Debian unter Proxmox) gibt es oft kein `sudo`: Sie sind dort ohnehin `root`, starten das Skript mit `./install.sh` und lassen bei allen Befehlen dieser Seite das `sudo` weg. Statt `sudo -u confluxius …` schreiben Sie `runuser -u confluxius -- env …`. Die Befehle am Ende des Skripts passen sich daran an.

Das Skript richtet das Programm unter `/opt/confluxius` ein, legt ein eigenes Dienstkonto und die Verzeichnisse `/etc/confluxius` (Konfiguration), `/var/lib/confluxius` (Daten), `/var/backups/confluxius` (Sicherungen) und `/var/backups/confluxius-update` (Sicherungen vor einem Update, nur für `root`) an und startet confluxius als Dienst. Der Dienst startet bei jedem Neustart des Rechners von selbst. Auf dem Raspberry Pi 2 dauert die Installation einige Minuten.

**Ersteinrichtung:** Bei der ersten Installation fragt das Skript nach Benutzername (Enter übernimmt `admin`) und Passwort (mindestens 12 Zeichen). Danach startet der Dienst, und Sie öffnen von einem Rechner im Heimnetz `https://<Adresse des Geräts>:8470/` und melden sich an. Der Browser warnt beim ersten Aufruf vor dem Zertifikat: confluxius erzeugt es selbst, die Verbindung ist trotzdem verschlüsselt. Den Fingerabdruck zum Vergleichen zeigt `sudo -u confluxius CONFLUXIUS_CONFIG_DIR=/etc/confluxius CONFLUXIUS_DATA_DIR=/var/lib/confluxius /opt/confluxius/venv/bin/confluxius tls`. Die Adresse nennt das Skript am Ende.

**Ohne Benutzer** (Sie haben die Frage mit `-` übersprungen): confluxius legt beim Start einen Einmalcode an. Sie finden ihn in `/var/lib/confluxius/setup-code.txt`. Bis ein Benutzer existiert, ist die Oberfläche nur auf dem Rechner selbst erreichbar.

- *Vom PC aus im Heimnetz:* Tragen Sie in `/etc/confluxius/confluxius.yaml` unter `web:` die Zeile `setup_from_network: true` ein, starten Sie mit `sudo systemctl restart confluxius` neu und öffnen Sie `https://<Adresse des Geräts>:8470/`. Es ist nur die Einrichtung erreichbar, und nur aus dem Heimnetz; den Einmalcode lesen Sie auf dem Gerät. Wer das einschaltet, sorgt für die Sicherheit seines Netzes selbst.
- *Mit Bildschirm am Rechner:* Öffnen Sie `http://127.0.0.1:8470/` im Browser und folgen Sie der Einrichtung. Starten Sie danach den Dienst einmal neu (`sudo systemctl restart confluxius`); erst dann ist die Oberfläche auch von anderen Rechnern im Heimnetz erreichbar.
- *Auf der Kommandozeile:*

  ```
  sudo -u confluxius CONFLUXIUS_CONFIG_DIR=/etc/confluxius CONFLUXIUS_DATA_DIR=/var/lib/confluxius     /opt/confluxius/venv/bin/confluxius auth setup --name admin
  sudo systemctl restart confluxius
  ```

Die Verbindung ist verschlüsselt (ein selbst erzeugtes Zertifikat), und falsche Anmeldeversuche werden gebremst (nach zehn von einer Adresse nur noch einer alle 30 Sekunden); ein Konto wird aber nie gesperrt. Betreiben Sie sie nur in einem Heimnetz, dem Sie vertrauen, und legen Sie den Port nicht ins Internet.

**Aktualisieren:** Ein Update installiert sich nie von selbst. Die Oberfläche zeigt die laufende Version neben dem Namen im Menü. Auf der Übersicht steht unter der Einleitung, ob sie aktuell ist und wann das geprüft wurde, ob noch kein Ergebnis vorliegt oder ob die Prüfung abgeschaltet ist; ist auf GitHub eine neuere Fassung erschienen, steht dort stattdessen ein Hinweis. Der Hinweis installiert nichts. Spielen Sie das Update selbst ein:

```
sudo confluxius-update
```

Der Befehl lädt das Archiv der neuesten Fassung und die Datei `SHA256SUMS` aus dem Release auf GitHub (`github.com/confluxius/core`), prüft die Prüfsumme (SHA256) und ob das Archiv zur Fassung gehört, entpackt es und führt `install.sh` daraus aus. Stimmt etwas nicht, bricht er ab, bevor irgendetwas verändert wird. Die Python-Pakete, die `install.sh` nachlädt, nimmt es nur mit den Prüfsummen, die im Archiv stehen (`requirements.txt`). Weitere Aufrufe:

- `confluxius-update --check` meldet nur, ob es eine neuere Fassung gibt, und braucht kein `sudo`. Rückgabewert 0: Sie sind auf dem neuesten Stand; 10: eine neuere Fassung ist verfügbar; 1: Fehler.
- `sudo confluxius-update --version <Version>` installiert eine bestimmte Fassung. Eine ältere als die installierte lehnt der Befehl ab.
- `/opt/confluxius/venv/bin/confluxius --version` zeigt die installierte Fassung, zum Beispiel `confluxius 0.11.0`. Das geht ohne `sudo` und auch, wenn der Dienst nicht läuft.
- `sudo confluxius-update --repository <Betreiber>/<Name>` holt die Fassung aus einem anderen GitHub-Projekt, etwa aus einem eigenen Fork. Das Projekt kommt **nur** aus diesem Schalter oder dem eingebauten `confluxius/core`, nie aus der Konfiguration: Die Konfigurationsdatei kann der Dienst und jeder Bediener der Oberfläche ändern, das Update läuft aber als root. Die Einstellung `updates.repository` bestimmt nur, wo der tägliche Hinweis nachsieht ([Einstellung `updates`](betrieb-aus-quellen.md#updates)).

**Mehrere Versionen überspringen:** Das geht in einem Schritt, zum Beispiel von 0.4.0 direkt auf 0.11.0. Zwischenversionen müssen Sie nicht einspielen. Beim ersten Start erkennt confluxius den Stand der Datenbanken und holt alle fehlenden Umstellungen der Reihe nach nach. Beachten Sie dabei:

- **Zurück nur mit Sicherung.** Hat das Update die Datenbank umgestellt, kann die alte Version sie nicht mehr verwenden. Das ist bei jedem Update von einer Version vor 0.9.0 der Fall. `install.sh` legt vorher selbst eine Sicherung an (siehe unten).
- **Zurück von 0.11.0 mit Bluetooth-Akkus:** Entfernen Sie die [Akkus über Bluetooth](bluetooth.md) vorher unter „Geräte“. Ältere Versionen kennen diesen Anschluss nicht und starten sonst nur im [Diagnosemodus](betrieb-aus-quellen.md#diagnosemodus), ohne ein Gerät zu lesen.
- **Eigene Plugins.** Mitgelieferte Plugins werden mit aktualisiert. Ein selbst geschriebenes oder fremdes Plugin nennt im Manifest unter `api`, zu welcher Plugin-API es passt. Liegt die neue Version außerhalb, startet es nicht, bis es angepasst ist ([Handbuch für Plugin-Entwickler](../plugin-entwickler/handbuch.md)).

Ein Browserfenster, das schon vor dem Update offen war, lädt sich beim nächsten Seitenwechsel einmal selbst neu und zeigt dann die neue Oberfläche.

Sie können das Archiv auch selbst entpacken und `sudo ./install.sh` ausführen; beide Wege tun dasselbe. Konfiguration, Daten und Sicherungen bleiben unverändert; eine vorhandene `confluxius.yaml` wird nie überschrieben. Nach einem Benutzer wird dabei nicht gefragt. Auch die [Profildateien Ihrer Geräte](geraet-einrichten.md#profil-eines-geräts-anpassen) unter `/etc/confluxius/device-profiles/` ändert ein Update nie.

**Sicherung vor dem Update und Rückschritt:** Bevor `install.sh` bei einem Update etwas ändert, sichert es Programm, Konfiguration und Daten nach `/var/backups/confluxius-update/pre-update-<alte Version>-<Zeit>/`. Dieser Ordner gehört `root` (Modus 0700) und liegt bewusst außerhalb dessen, was das Dienstkonto beschreiben darf; `CONFLUXIUS_UPDATE_BACKUP` verlegt ihn. Existiert ein Eintrag gleichen Namens schon, bricht das Skript ab, bevor es etwas ändert. Nach einem gelungenen Update behält es die letzten zwei dieser Ordner (`CONFLUXIUS_KEEP` stellt die Zahl ein) und meldet, wenn der Platz nicht reicht, ohne etwas zu verändern. Scheitert das Update, nachdem der Dienst angehalten wurde, oder startet der Dienst danach nicht, spielt `install.sh` die Sicherung zurück und startet die alte Fassung wieder. Der Ordner der Sicherung bleibt nach einem solchen Rückschritt erhalten; aufgeräumt wird erst nach dem nächsten gelungenen Update. Gelingt der Rückschritt selbst nicht, nennt die Meldung den Ordner, aus dem Sie von Hand zurückspielen.

**Hinweis abschalten:** Die Plattform fragt einmal am Tag bei GitHub nach der neuesten Fassung (scheitert die Anfrage, nach einer Stunde erneut) und sendet dabei nur die Programmversion im `User-Agent`, keine Kennung und keine Anlagendaten. Mit `updates: { check: false }` in `confluxius.yaml` entfällt die Anfrage und damit der Hinweis ([Einstellung `updates`](betrieb-aus-quellen.md#updates)). `sudo confluxius-update` funktioniert weiterhin.

**Entfernen:**

```
sudo ./uninstall.sh            # entfernt Dienst und Programm, behält Konfiguration, Daten und Sicherungen
sudo ./uninstall.sh --purge    # entfernt auch diese und das Dienstkonto
```

## Sicherung und Wiederherstellung

Eine ausführliche Anleitung mit allen Schritten finden Sie unter [Sicherung und Wiederherstellung](sicherung.md); hier das Nötigste.

confluxius sichert täglich in eine verschlüsselte Datei, die sich mit dem Passwort des ersten Bedieners öffnet, sobald dieser sich einmal angemeldet hat. Sie laden die Dateien auf der Seite „Sicherung“ der Oberfläche herunter. Bewahren Sie Passwort und Datei auf: Ohne das Passwort ist die Datei nicht lesbar.

**Wiederherstellen in der Ersteinrichtung:** Auf einem frisch installierten Gerät, auf dem es noch keinen Benutzer gibt (unter Linux geben Sie dafür bei der Frage nach dem Benutzernamen `-` ein), wählen Sie in der Oberfläche **auf dem Gerät selbst** „Aus einer Sicherung wiederherstellen“. Sie brauchen den Einmalcode, die Datei (bis 4 GB) und das Passwort, das beim Erstellen der Datei galt. Die Datei wird zuerst nur geprüft; nach Ihrer Bestätigung wird sie beim nächsten Start eingespielt. Als Dienst startet confluxius dafür selbst neu; bis dahin lässt sich die Wiederherstellung auf der Seite noch abbrechen. Konnte der Start sie nicht einspielen, nennt die Seite den Grund. Eingespielt wird alles, auch `confluxius.yaml` und `secrets.yaml`; die Oberfläche kann danach unter einer anderen Adresse oder einem anderen Port erreichbar sein.

Ein Gerät ohne Bildschirm erreichen Sie dafür von Ihrem Rechner aus durch einen SSH-Tunnel. Lassen Sie den folgenden Befehl laufen, öffnen Sie `http://127.0.0.1:8470/` und lesen Sie den Einmalcode auf dem Gerät mit `sudo cat /var/lib/confluxius/setup-code.txt`:

```
ssh -L 8470:127.0.0.1:8470 <benutzer>@<gerät>
```

(Läuft auf Ihrem Rechner selbst confluxius, nehmen Sie links einen anderen Port, etwa `-L 8471:127.0.0.1:8470`.)

**Auf der Kommandozeile wiederherstellen (Linux):** Installieren Sie confluxius wie oben, kopieren Sie die Datei auf das Gerät und rufen Sie auf:

```
sudo systemctl stop confluxius
sudo install -o confluxius -g confluxius -m 600 confluxius-backup-<Zeit>.cfxbackup /var/backups/confluxius/
sudo -u confluxius CONFLUXIUS_CONFIG_DIR=/etc/confluxius CONFLUXIUS_DATA_DIR=/var/lib/confluxius \
  /opt/confluxius/venv/bin/confluxius restore /var/backups/confluxius/confluxius-backup-<Zeit>.cfxbackup --with-config
sudo systemctl start confluxius
```

Der Befehl fragt nach dem Passwort der Sicherung. Danach melden Sie sich mit den Benutzern aus der Sicherung an. Prüfen Sie die Steuerung: Freigaben und Hauptschalter sind die der Sicherung, und läuft das alte Gerät noch, können beide dieselben Geräte schalten.

Mehr dazu, auch zu den Grenzen: [Sicherung und Wiederherstellung](sicherung.md) und [die technischen Einzelheiten](sicherung-technik.md).

## Wenn etwas nicht klappt

| Meldung oder Beobachtung | Ursache und Abhilfe |
| --- | --- |
| „Dieses System hat ein zu altes Python“ | Das Betriebssystem ist zu alt. Installieren Sie ein aktuelles Raspberry Pi OS (Debian 12 oder 13). |
| „Der Dienst läuft nicht“ | Die letzten Meldungen stehen im Ausdruck des Skripts; später mit `journalctl -u confluxius -n 50`. |
| „Warnung: … die Weboberfläche antwortet nicht auf Port 8470“ | Meistens belegt ein anderes Programm den Port. Stellen Sie in `/etc/confluxius/confluxius.yaml` unter `web:` einen anderen `port` ein und starten Sie mit `sudo systemctl restart confluxius` neu. |
| Die Oberfläche ist von einem anderen Rechner nicht erreichbar | Es existiert noch kein Benutzer (siehe Ersteinrichtung), oder eine Firewall blockiert den Port 8470. |
| Der Browser meldet „Verbindung nicht sicher“ | Das Zertifikat hat confluxius selbst erzeugt. Vergleichen Sie den Fingerabdruck (`confluxius tls`) und nehmen Sie `/etc/confluxius/tls/server.crt` als vertrauenswürdig auf, oder bringen Sie ein eigenes Zertifikat mit (`web.tls_cert`, `web.tls_key`). |
| `https://` geht nicht, `http://` soll bleiben | Mit `tls: false` unter `web:` schaltet man HTTPS ab, zum Beispiel hinter einem Proxy. |
| Ein Gerät am USB-Anschluss wird nicht gefunden | Der Dienst bekommt die Gruppe `dialout` von selbst. Prüfen Sie, ob das Gerät unter `/dev/ttyUSB0` erscheint (`ls /dev/ttyUSB*`). |
| „confluxius darf diesen Anschluss nicht öffnen“ | Dem Anschluss fehlen die Rechte. `ls -lL /dev/ttyUSB0` muss die Gruppe `dialout` und `rw` für die Gruppe zeigen (`crw-rw----`). Weicht es ab, setzt meist eine eigene udev-Regel etwas anderes: Ergänzen Sie dort `GROUP="dialout", MODE="0660"`, laden Sie die Regeln neu (`sudo udevadm control --reload`) und stecken Sie das Gerät neu an. |

Wie es weitergeht (Geräte einrichten, Automationen, Sicherung): [Weboberfläche](oberflaeche.md) und [Betrieb aus den Quellen](betrieb-aus-quellen.md).

# confluxius

[![CI](https://github.com/confluxius/core/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/confluxius/core/actions/workflows/ci.yml)
[![Quality Gate](https://sonarcloud.io/api/project_badges/measure?project=confluxius_core&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=confluxius_core)
[![Release](https://img.shields.io/github/v/release/confluxius/core?label=Release)](https://github.com/confluxius/core/releases/latest)
[![Lizenz: LGPL 3 oder neuer](https://img.shields.io/badge/Lizenz-LGPL--3.0--or--later-blue)](LICENSE)
[![Python 3.11 oder neuer](https://img.shields.io/badge/Python-3.11%2B-blue)](docs/admin/installation.md)

Eine Energie-Management-Plattform für zu Hause, die auf Ihrem eigenen Rechner läuft.

Der Name steht für **C**onnective **O**pen **N**etwork **F**ramework for **L**ogging **U**niversal **X**-platform **I**nput and **U**nit **S**ynchronization.

## Worum es geht

In einem Haus mit Solaranlage stehen oft Geräte verschiedener Hersteller nebeneinander: Wechselrichter, Stromzähler, Batterie, schaltbare Steckdosen. Jedes hat seine eigene App und seine eigene Sicht auf die Daten. confluxius führt sie an einer Stelle zusammen: Es liest die Geräte aus, zeigt die Werte im Browser, rechnet damit, gibt sie an andere Systeme weiter und kann Geräte nach Ihren Regeln schalten.

Ein Cloud-Konto brauchen Sie dafür nicht. Die Daten bleiben auf dem Rechner, auf dem confluxius läuft, solange Sie selbst kein Ziel zum Senden eintragen. Ein Raspberry Pi genügt.

Stand: frühe Fassung (0.11). Rechnen Sie damit, dass noch Ecken und Kanten zu finden sind.

## Was confluxius macht

- **Geräte einrichten:** ein Assistent im Browser fragt den Anschluss ab und testet die Verbindung
- **Werte anzeigen:** Übersicht und Geräteliste mit Live-Werten
- **Empfangen per MQTT:** Nachrichten eines Brokers werden zu Werten, zum Beispiel als Auslöser für Automationen
- **Rechnen:** eigene Werte, auch über mehrere Geräte hinweg, etwa die Summe zweier Wechselrichter
- **Energiebilanz:** Erzeugung, Verbrauch, Eigenverbrauch und Autarkie je Tag, Monat und Jahr auf der Seite „Auswertung“, mit Diagramm und Tabelle und mit Hinweis, wenn etwas fehlt oder nicht stimmen kann; auch über die Programmierschnittstelle
- **Verlauf der Messwerte:** jeder gespeicherte Wert als Diagramm für Tag oder Monat, Zahlen mit Einheit und Zähler auch für das Jahr; bis zu acht Werte eines Geräts zusammen, etwa alle Zellen eines Akkus
- **Mehrere Akkus als eine Batterie:** gemeinsamer Ladezustand, Rest und Leistung, auf Wunsch mit einem Strommessgerät am Batteriekabel (Shunt) verglichen
- **Weitergeben:** MQTT, Home Assistant (über MQTT), InfluxDB 1 und 2
- **Schalten und Automatisieren:** Ausgänge schalten und Werte setzen, etwa die Leistungsgrenze eines Growatt-Wechselrichters; Regeln mit Auslösern, Bedingungen und Aktionen, die Ausgänge schalten, Nachrichten auf das Handy oder MQTT-Nachrichten an einen Broker senden. Die Steuerung ist ab Werk **aus**, und jeder Ausgang ist gesperrt, bis Sie ihn freigeben
- **Benachrichtigen:** über ntfy oder Telegram, wenn ein Gerät ausfällt oder eine Sicherung fehlschlägt
- **Sichern:** täglich eine verschlüsselte Sicherung, die sich auf einem neuen Gerät wiederherstellen lässt, auf Wunsch auf ein Netzlaufwerk oder zusätzlich per SFTP auf einen anderen Server
- **Erweitern:** Geräte und Ziele sind Plugins; fehlende Geräte lassen sich aus der Oberfläche heraus einreichen
- Oberfläche auf Deutsch und Englisch, mit Benutzern und einer nur lesenden Rolle

## Unterstützte Geräte und Dienste

**An echten Geräten oder Diensten erprobt**

| Was | Anschluss |
| --- | --- |
| Stromzähler mit optischer Schnittstelle (SML) | USB-Infrarot-Lesekopf |
| Schüco-Wechselrichter (erprobt: SGI 3502) | RS485 (über einen Netzwerkadapter noch ungeprüft) |
| Shelly, Generationen 1 und 2 | Netzwerk |
| Tasmota-Schalter und -Sensoren | Netzwerk |
| aWATTar (Börsenstrompreise), OpenWeatherMap (Wetter), Forecast.Solar (PV-Prognose) | Internet |
| Growatt-Wechselrichter MIC/MIN TL-X (erprobt: MIC 1000 und MIC 1500TL-X, auch das Setzen der Leistungsgrenze) und S-Serie mit Firmware „G.“ (dort ist die Leistungsgrenze noch ungeprüft) | RS485 (über Netzwerk noch ungeprüft) |
| Carlo Gavazzi EM24 Ethernet (E1), dreiphasiger Zähler | Modbus TCP |
| Victron über ein GX-Gerät (Cerbo GX, Venus GX, CCGX): Gesamtsystem, MPPT-Laderegler, SmartShunt/BMV, nur lesen | Modbus TCP |
| Eastron SDM630, dreiphasiger Zähler | RS485 (über Netzwerk noch ungeprüft) |
| SMA Energy Meter (erprobt: EMETER-10; auch 1.0 und 2.0) und Sunny Home Manager 2.0 (die Einspeisung ist noch ungeprüft) | Speedwire (Multicast im Heimnetz) |
| Akkus von Power Queen (P-24100BNN160) und Hysincere (HY24314B), nur lesen | Bluetooth (nicht im Docker-Container) |

**Noch an keinem Gerät geprüft** – nach den Unterlagen der Hersteller gebaut. Vergleichen Sie die Werte mit der Anzeige Ihres Geräts.

| Was | Anschluss |
| --- | --- |
| Stromzähler, die D0 sprechen (bisher nur gegen den Simulator) | USB-Infrarot-Lesekopf |
| Shelly: eingespeiste Energie (Pro 3EM, Pro EM, Plus PM) und EM/3EM der Generation 1 | Netzwerk |
| Tasmota-Steckdosen mit Energiemessung | Netzwerk |
| SMA-Wechselrichter und Batterie-Wechselrichter | Modbus TCP |
| Fronius-Anlagen (Solar API) | Netzwerk |
| Kostal-Wechselrichter und Smart Energy Meter | Modbus TCP |
| GoodWe-Wechselrichter (XS, DNS, MS, SDT G2, Hybrid ET und EH) | Modbus (RS485 oder Netzwerk-Wandler) |
| Sungrow-Hybridwechselrichter für Häuser (Reihe SH) | Modbus (Netzwerk oder RS485) |
| Huawei-Wechselrichter SUN2000 (MAP0, M1, M0, L0) | Modbus (Netzwerk oder RS485) |
| SolarEdge-Wechselrichter für Häuser | Modbus (Netzwerk oder RS485) |
| Growatt-Wechselrichter der übrigen Reihen | Modbus (RS485 oder Netzwerk) |
| Eastron-Zähler SDM120, SDM220, SDM230 und SDM320C | Modbus (RS485 oder Netzwerk) |
| Peacefair PZEM-003/017 (Gleichstrom) und PZEM-004T V3 (Wechselstrom) | Modbus (RS485 oder USB-TTL-Adapter, auch Netzwerk) |
| Emlog (Datenlogger für Stromzähler, bis zu drei Zähler) | HTTP im Heimnetz |
| Daly Smart BMS (Lithium-Akku, mit Einzelzellspannungen) | UART (USB-UART-Adapter oder UART-WLAN-Brücke) |
| MPP Solar / Voltronic mit Protokoll PI30 (Axpert, PIP, MAX, Sorotec Revo), nur lesen | RS232 (USB-Seriell-Adapter oder Netzwerk-Wandler) |
| Beliebige Geräte, die per MQTT melden (an einem echten Broker nur mit Testnachrichten erprobt) | MQTT-Broker |

Die einzelnen Modelle stehen unter [Gerät einrichten](docs/admin/geraet-einrichten.md). Ihr Gerät fehlt, oder ein ungeprüftes Profil läuft bei Ihnen? Beides hilft weiter: [Ein fehlendes Gerät einreichen](docs/admin/geraet-einrichten.md#ein-fehlendes-gerät-einreichen) und [Rückmeldung zum Profil](docs/admin/geraet-einrichten.md#rückmeldung-zum-profil).

## Installieren

Die fertigen Archive stehen bei den [Releases](https://github.com/confluxius/core/releases).

### Linux, zum Beispiel Raspberry Pi

Sie brauchen Python 3.11 oder neuer (etwa Raspberry Pi OS auf Basis von Debian 12 oder 13) und während der Installation Internet.

```
tar xzf confluxius-<Version>-linux.tar.gz
cd confluxius-<Version>
sudo ./install.sh
```

Das Skript fragt nach Benutzername und Passwort, richtet confluxius als Dienst ein und nennt am Ende die Adresse.

### Docker (NAS, Server, Proxmox)

Für amd64 und arm64 gibt es das Image `ghcr.io/confluxius/core`, mit einer Vorlage für Docker Compose und einer Anleitung für den Container Manager der Synology: [confluxius mit Docker](docs/admin/docker.md).

Windows wird nicht mehr unterstützt; nehmen Sie einen Raspberry Pi, einen Linux-Rechner oder Docker.

### Erste Schritte

1. Die Oberfläche öffnen: `https://<Adresse des Geräts>:8470/`.
2. Anmelden und unter „Stammdaten“ den Standort eintragen. Mit Docker legen Sie beim ersten Mal den Benutzer an; den Einmalcode dafür finden Sie im Protokoll des Containers.
3. Unter „Geräte“ das erste Gerät einrichten.

Aktualisieren unter Linux: `sudo confluxius-update`. Alles Weitere, auch Ersteinrichtung ohne Bildschirm und Deinstallation: [Installation](docs/admin/installation.md).

## Anleitungen als Video

Kurze Videos mit deutschen Untertiteln zeigen die wichtigsten Schritte. Weitere folgen in der [Playlist „confluxius – Anleitungen“](https://www.youtube.com/playlist?list=PLaZNuVlamva4).

| Thema | Video |
| --- | --- |
| Installieren und starten | [Raspberry Pi](https://youtu.be/k2pOkTMhdp8) |
| Gerät einrichten | [Shelly Plus 1PM](https://youtu.be/hA7OBY9uu0E) |
| Datensicherung | [Sichern](https://youtu.be/Xjv8i4EmBI4), [wiederherstellen](https://youtu.be/Lambs35Lw9k) |

## Grenzen, die Sie kennen sollten

- **Nur für ein Heimnetz, dem Sie vertrauen.** Nach zehn falschen Passwörtern bremst confluxius weitere Versuche von derselben Adresse, eine Sperre des Kontos gibt es nicht. Legen Sie den Port nicht ins Internet.
- Das Zertifikat für HTTPS erzeugt confluxius selbst; der Browser warnt beim ersten Aufruf.
- Benachrichtigungen melden den Ausfall eines Geräts und eine fehlgeschlagene Sicherung, nicht den Ausfall von confluxius selbst, des Raspberry Pi oder des Internets.
- Der Verlauf eines Messwerts (Seite „Auswertung“, Ansicht „Messwerte“) vergleicht nur Werte desselben Geräts mit gleicher Einheit. Für frei gestaltete Auswertungen eignet sich der Export nach InfluxDB, etwa mit Grafana.
- Ein Befehl über confluxius, auch „Stopp“, ist **kein Not-Halt** und ersetzt keine Schutzeinrichtung. Ob Sie ein Gerät fernschalten dürfen, müssen Sie selbst klären.

## Verbindungen ins Internet

Von sich aus fragt confluxius nur bei GitHub nach einer neueren Version, einmal am Tag und nach einem Fehlschlag stündlich ([abschaltbar](docs/admin/installation.md)). Alles andere geschieht nur, wenn Sie es benutzen: die Ortssuche (OpenStreetMap), aWATTar, OpenWeatherMap, Forecast.Solar, [Benachrichtigungen](docs/admin/benachrichtigungen.md) über ntfy.sh oder Telegram (Gerätenamen, Uhrzeiten, letzter Messwert, Nachrichten Ihrer Automationen; für ntfy ist ein eigener Server möglich), Exporte zu Zielen, die Sie selbst eintragen, und die Kopie der Sicherungen per SFTP auf einen Server, den Sie eintragen.

## Dokumentation

| Thema | Seite |
| --- | --- |
| Installieren, aktualisieren, entfernen | [Installation](docs/admin/installation.md), [Docker](docs/admin/docker.md) |
| Bedienung im Browser | [Weboberfläche](docs/admin/oberflaeche.md) |
| Geräte | [Einrichten](docs/admin/geraet-einrichten.md), [ändern und entfernen](docs/admin/geraet-aendern-entfernen.md), [Akkus über Bluetooth](docs/admin/bluetooth.md), [Batteriegruppe](docs/admin/batteriegruppe.md) |
| Regeln | [Automationen](docs/admin/automationen.md) |
| Meldungen auf das Handy | [Benachrichtigungen bei Ausfall](docs/admin/benachrichtigungen.md) |
| Datensicherung | [Sicherung und Wiederherstellung](docs/admin/sicherung.md) |
| Konfigurationsdatei und Betrieb | [Betrieb aus den Quellen](docs/admin/betrieb-aus-quellen.md), [Daten und Auswertung](docs/admin/daten-und-auswertung.md), [Steuerung](docs/admin/steuerung.md), [Plugins und Integrationen](docs/admin/plugins-und-integrationen.md), [Ressourcen und Verbindungen](docs/admin/ressourcen-und-verbindungen.md), [Exporte und Internetdienste](docs/admin/exporte-und-dienste.md), [Testen mit dem Simulator](docs/admin/testen-mit-simulator.md), [Sicherung im Detail](docs/admin/sicherung-technik.md) |
| Programmierschnittstelle | [Status-API](docs/api/status-api-v1.md) |
| Eigene Plugins | [Handbuch für Plugin-Entwickler](docs/plugin-entwickler/handbuch.md) |

## Mitentwickeln

Die Plattform ist in Python (asyncio) geschrieben, die Oberfläche mit Vue 3.

| Ordner | Inhalt |
| --- | --- |
| `src/confluxius/` | Plattform |
| `src/confluxius/integrations/` | mitgelieferte Plugins |
| `ui/` | Weboberfläche |
| `tests/` | Tests |
| `packaging/` | Installationsskripte für Linux, Docker-Image |

```
pip install -e ".[dev]"
npm --prefix ui ci
npm --prefix ui run build
python -m confluxius

python -m pytest
ruff check .
npm --prefix ui test
npm --prefix ui run lint
```

Ohne echte Hardware helfen die Simulatoren (`python -m confluxius.simulator`) und die [Beispielplugins](examples/README.md).

## Kontakt

Fragen: support@confluxius.com.

Rückmeldungen zu Geräten und fehlende Geräte bitte aus confluxius heraus, damit alle Angaben ankommen: [Rückmeldung zum Profil](docs/admin/geraet-einrichten.md#rückmeldung-zum-profil) · [fehlendes Gerät einreichen](docs/admin/geraet-einrichten.md#ein-fehlendes-gerät-einreichen).

## Lizenz

GNU Lesser General Public License, Version 3 oder neuer ([LICENSE](LICENSE), [COPYING](COPYING)).

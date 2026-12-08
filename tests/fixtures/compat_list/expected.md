# Kompatibilitätsliste

## Eastron-Zähler (SDM)

Eastron-Energiezähler der SDM-Reihe über Modbus (RS485 oder Netzwerk). Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Eastron | SDM120 |  |  | ungeprüft | modbus | Baudrate, Parität und Geräteadresse sind am Zähler einstellbar: die Werte hier sind die Werkseinstellung (Adresse 1), maßgeblich ist, was im Menü des Zählers steht.; Mehrere Zähler an einem Bus brauchen dieselbe Baudrate und Parität und jeder eine eigene Adresse. |
| Eastron | SDM220 |  |  | ungeprüft | modbus | Baudrate, Parität und Geräteadresse sind am Zähler einstellbar: die Werte hier sind die Werkseinstellung (Adresse 1), maßgeblich ist, was im Menü des Zählers steht.; Mehrere Zähler an einem Bus brauchen dieselbe Baudrate und Parität und jeder eine eigene Adresse. |
| Eastron | SDM230 |  |  | ungeprüft | modbus | Baudrate, Parität und Geräteadresse sind am Zähler einstellbar: die Werte hier sind die Werkseinstellung (Adresse 1), maßgeblich ist, was im Menü des Zählers steht.; Mehrere Zähler an einem Bus brauchen dieselbe Baudrate und Parität und jeder eine eigene Adresse. |
| Eastron | SDM320C |  |  | ungeprüft | modbus | Baudrate, Parität und Geräteadresse sind am Zähler einstellbar: die Werte hier sind die Werkseinstellung (Adresse 1), maßgeblich ist, was im Menü des Zählers steht.; Mehrere Zähler an einem Bus brauchen dieselbe Baudrate und Parität und jeder eine eigene Adresse. |
| Eastron | SDM630 |  |  | ungeprüft | modbus | Baudrate, Parität und Geräteadresse sind am Zähler einstellbar: die Werte hier sind die Werkseinstellung (Adresse 1), maßgeblich ist, was im Menü des Zählers steht.; Mehrere Zähler an einem Bus brauchen dieselbe Baudrate und Parität und jeder eine eigene Adresse. |

## Beispielgerät

Ein Geräteplugin, das seine Gerätebeschreibung aus einem Profil bezieht und über den Scheduler liest.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Example | EX-1000 | 1.0 |  | im Feld getestet | modbus, http |  |

## Fronius

Fronius-Anlagen über die Solar API im Netzwerk (HTTP). Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| erkennt Geräte selbst |  |  |  |  |  |  |

## GoodWe-Wechselrichter

GoodWe-Wechselrichter (XS, DNS, MS, SDT G2 und Hybrid ET, EH) über Modbus (RS485 oder Netzwerk-Wandler). Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| GoodWe | ET / EH (Hybrid) |  |  | ungeprüft | modbus | Schließen Sie den RS485-Anschluss des Wechselrichters an. Der WLAN- oder LAN-Stick von GoodWe wird nicht unterstützt.; Tragen Sie als Adresse 247 ein, die Werkseinstellung (9600 Baud). Sie lässt sich am Display oder in der App SolarGo ändern.; Netzwerte gibt es nur mit dem Smart Meter am Wechselrichter.; Die Netzleistung hat keine Rolle in der Bilanz, weil die Unterlage ihr Vorzeichen nicht nennt. Netzbezug und Einspeisung zählen über die Zählerstände. |
| GoodWe | XS / DNS / MS / SDT G2 |  |  | ungeprüft | modbus | Schließen Sie den RS485-Anschluss des Wechselrichters an. Der WLAN- oder LAN-Stick von GoodWe wird nicht unterstützt.; Tragen Sie als Adresse 247 ein, die Werkseinstellung (9600 Baud). Sie lässt sich am Display oder in der App SolarGo ändern.; Ohne Sonne ist der Wechselrichter abgeschaltet und antwortet nicht. Testen Sie bei Tageslicht. |

## Growatt-Wechselrichter

Growatt-Wechselrichter über Modbus (RS485 oder Netzwerk). Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Growatt | MAX/MID/MAC TL3-X |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) steht am Wechselrichter in der Anleitung unter „COM-Adresse“; ab Werk ist es meist 1, und jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | MIC/MIN TL-X |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) steht am Wechselrichter in der Anleitung unter „COM-Adresse“; ab Werk ist es meist 1, und jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | MIN TL-XH |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) steht am Wechselrichter in der Anleitung unter „COM-Adresse“; ab Werk ist es meist 1, und jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | MOD TL3-X |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) steht am Wechselrichter in der Anleitung unter „COM-Adresse“; ab Werk ist es meist 1, und jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | MOD/MID TL3-XH |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) steht am Wechselrichter in der Anleitung unter „COM-Adresse“; ab Werk ist es meist 1, und jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | SPA |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) steht am Wechselrichter in der Anleitung unter „COM-Adresse“; ab Werk ist es meist 1, und jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | SPF/SPE Off-Grid |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) steht am Wechselrichter in der Anleitung unter „COM-Adresse“; ab Werk ist es meist 1, und jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | SPH/MIX |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) steht am Wechselrichter in der Anleitung unter „COM-Adresse“; ab Werk ist es meist 1, und jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |

## Kostal-Geräte

Kostal-Wechselrichter (PIKO IQ, PLENTICORE, PIKO CI) und Smart Energy Meter über Modbus TCP. Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Kostal | KOSTAL Smart Energy Meter G1/G2 |  |  | ungeprüft | modbus | Schalten Sie in der Weboberfläche des Smart Energy Meters den Modbus-TCP-Slave ein (Port 502). Die vorgeschlagene Unit-ID 1 ist angenommen.; Die Netzwerte stimmen für die Bilanz, wenn der Zähler am Hausanschluss sitzt. Sitzt er woanders, wählen Sie die Rollen ab. |
| Kostal | PIKO CI |  |  | ungeprüft | modbus | Schalten Sie in der Weboberfläche des Wechselrichters Modbus TCP ein. Ab Werk gelten Port 1502 und Unit-ID 71.; Die Leistung am Zähler des Wechselrichters hat keine Rolle in der Bilanz, weil ihr Vorzeichen vom Einbauort des Zählers abhängt. |
| Kostal | PIKO IQ / PLENTICORE |  |  | ungeprüft | modbus | Schalten Sie in der Weboberfläche des Wechselrichters Modbus TCP ein. Ab Werk gelten Port 1502 und Unit-ID 71.; Das Profil muss zur Byte-Reihenfolge passen, die am Wechselrichter eingestellt ist: ab Werk „little-endian (CDAB)“, sonst das Profil mit SunSpec-Reihenfolge. Der Test prüft das.; Die Leistung am Zähler des Wechselrichters hat keine Rolle in der Bilanz, weil ihr Vorzeichen vom Einbauort des Zählers abhängt. |
| Kostal | PIKO IQ / PLENTICORE (SunSpec-Reihenfolge) |  |  | ungeprüft | modbus | Schalten Sie in der Weboberfläche des Wechselrichters Modbus TCP ein. Ab Werk gelten Port 1502 und Unit-ID 71.; Das Profil muss zur Byte-Reihenfolge passen, die am Wechselrichter eingestellt ist: ab Werk „little-endian (CDAB)“, sonst das Profil mit SunSpec-Reihenfolge. Der Test prüft das.; Die Leistung am Zähler des Wechselrichters hat keine Rolle in der Bilanz, weil ihr Vorzeichen vom Einbauort des Zählers abhängt. |

## Stromzähler

Stromzähler mit optischer Schnittstelle (SML, D0) über einen USB-Infrarot-Lesekopf.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| erkennt Geräte selbst |  |  |  |  |  |  |

## Schüco-Wechselrichter

Schüco-Wechselrichter über RS485.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Schüco | SGI 3502 |  |  | im Feld getestet | serial (schueco), tcp (schueco) | Adresse am Gerät einstellen (1 bis 99); jedes Gerät am Bus braucht eine eigene.; Der Bus braucht einen Abschluss am letzten Gerät.; Der Wechselrichter ist nachts stromlos: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; An der tcp-Ressource des Netzwerkadapters serial_bus: true setzen. |

## Shelly

Shelly-Geräte der Generationen 1 und 2 über das Netzwerk (HTTP).

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| erkennt Geräte selbst: Erkennung per eingetragener Adresse; Suche im Netz folgt mit shelly-discovery |  |  |  |  |  |  |

## SMA-Wechselrichter

SMA-Wechselrichter und Batterie-Wechselrichter über Modbus TCP. Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| SMA | Sunny Boy 3.0–6.0 (SB-1AV-41) |  |  | ungeprüft | modbus | Modbus TCP ist am SMA-Gerät ab Werk ausgeschaltet. Schalten Sie in der Weboberfläche des Geräts den Modbus-TCP-Server ein (Port 502).; Die Unit ID ist bei SMA ab Werk 3.; Netzbezug und Einspeisung liefert das Gerät nur mit einem SMA-Energiezähler. Sie haben keine Rolle in der Bilanz, weil jedes SMA-Gerät der Anlage denselben Zähler meldet: Geben Sie die Rolle nur bei einem Gerät. |
| SMA | Sunny Boy Storage 3.7–6.0 |  |  | ungeprüft | modbus | Modbus TCP ist am SMA-Gerät ab Werk ausgeschaltet. Schalten Sie in der Weboberfläche des Geräts den Modbus-TCP-Server ein (Port 502).; Die Unit ID ist bei SMA ab Werk 3.; Netzbezug und Einspeisung liefert das Gerät nur mit einem SMA-Energiezähler. Sie haben keine Rolle in der Bilanz, weil jedes SMA-Gerät der Anlage denselben Zähler meldet: Geben Sie die Rolle nur bei einem Gerät. |
| SMA | Sunny Island 4.4M / 6.0H / 8.0H |  |  | ungeprüft | modbus | Modbus TCP ist am SMA-Gerät ab Werk ausgeschaltet. Schalten Sie in der Weboberfläche des Geräts den Modbus-TCP-Server ein (Port 502).; Die Unit ID ist bei SMA ab Werk 3.; Netzbezug und Einspeisung liefert das Gerät nur mit einem SMA-Energiezähler. Sie haben keine Rolle in der Bilanz, weil jedes SMA-Gerät der Anlage denselben Zähler meldet: Geben Sie die Rolle nur bei einem Gerät. |
| SMA | Sunny Island X 30 / 50 |  |  | ungeprüft | modbus | Modbus TCP ist am SMA-Gerät ab Werk ausgeschaltet. Schalten Sie in der Weboberfläche des Geräts den Modbus-TCP-Server ein (Port 502).; Die Unit ID ist bei SMA ab Werk 3.; Netzbezug und Einspeisung liefert das Gerät nur mit einem SMA-Energiezähler. Sie haben keine Rolle in der Bilanz, weil jedes SMA-Gerät der Anlage denselben Zähler meldet: Geben Sie die Rolle nur bei einem Gerät. |
| SMA | Sunny Tripower Smart Energy 5.0–10.0 |  |  | ungeprüft | modbus | Modbus TCP ist am SMA-Gerät ab Werk ausgeschaltet. Schalten Sie in der Weboberfläche des Geräts den Modbus-TCP-Server ein (Port 502).; Die Unit ID ist bei SMA ab Werk 3.; Netzbezug und Einspeisung liefert das Gerät nur mit einem SMA-Energiezähler. Sie haben keine Rolle in der Bilanz, weil jedes SMA-Gerät der Anlage denselben Zähler meldet: Geben Sie die Rolle nur bei einem Gerät. |
| SMA | Sunny Tripower Storage X 30 / 50 |  |  | ungeprüft | modbus | Modbus TCP ist am SMA-Gerät ab Werk ausgeschaltet. Schalten Sie in der Weboberfläche des Geräts den Modbus-TCP-Server ein (Port 502).; Die Unit ID ist bei SMA ab Werk 3. |

## Tasmota

Schalter und Sensoren mit Tasmota-Firmware über das Netzwerk (HTTP).

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| erkennt Geräte selbst |  |  |  |  |  |  |

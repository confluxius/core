# Kompatibilitätsliste

## Batterie über Bluetooth

Akkus von Power Queen (P-24100BNN160) und Hysincere (HY24314B) mit eingebautem Bluetooth. Es wird nur gelesen. Beide Modelle sind an Geräten geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Hysincere | HY24314B |  |  | im Feld getestet | bluetooth (ble_bms) | Trennen Sie vorher die App des Herstellers: Ein Akku nimmt nur eine Verbindung an. Auch andere Programme, die den Akku lesen, müssen beendet sein. |
| Power Queen | P-24100BNN160 |  |  | im Feld getestet | bluetooth (ble_bms) | Trennen Sie vorher die App des Herstellers: Ein Akku nimmt nur eine Verbindung an. Auch andere Programme, die den Akku lesen, müssen beendet sein. |

## Carlo-Gavazzi-Zähler

Carlo-Gavazzi-Energiezähler über Modbus TCP.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Carlo Gavazzi | EM24 Ethernet (E1) |  |  | im Feld getestet | modbus | Der Zähler spricht Modbus TCP an seiner eigenen Netzwerkbuchse, Port 502 ab Werk. Als Adresse (Unit ID) schlägt der Assistent 1 vor. |

## Daly Smart BMS

Daly Smart BMS für Lithium-Akkus über die UART-Schnittstelle (USB-UART-Adapter oder UART-WLAN-Brücke). Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Daly | Smart BMS |  |  | ungeprüft | serial (daly), tcp (daly) | Das BMS spricht 9600 Baud, 8 Datenbits, keine Parität, 1 Stoppbit, mit 3,3 V-Pegel (TTL), nicht RS232: Verbinden Sie es über einen USB-UART-Adapter (TX, RX, GND) mit dem Rechner. Pro Schnittstelle ein BMS.; Bei einer UART-WLAN-Brücke oder einem seriellen Netzwerkadapter stellen Sie dort 9600 Baud, 8 Datenbits, keine Parität und 1 Stoppbit ein. |

## Eastron-Zähler (SDM)

Eastron-Energiezähler der SDM-Reihe über Modbus (RS485 oder Netzwerk). Bisher ist nur der SDM630 an einem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Eastron | SDM120 |  |  | ungeprüft | modbus | Baudrate, Parität und Geräteadresse sind am Zähler einstellbar: die Werte hier sind die Werkseinstellung (Adresse 1), maßgeblich ist, was im Menü des Zählers steht.; Mehrere Zähler an einem Bus brauchen dieselbe Baudrate und Parität und jeder eine eigene Adresse. |
| Eastron | SDM220 |  |  | ungeprüft | modbus | Baudrate, Parität und Geräteadresse sind am Zähler einstellbar: die Werte hier sind die Werkseinstellung (Adresse 1), maßgeblich ist, was im Menü des Zählers steht.; Mehrere Zähler an einem Bus brauchen dieselbe Baudrate und Parität und jeder eine eigene Adresse. |
| Eastron | SDM230 |  |  | ungeprüft | modbus | Baudrate, Parität und Geräteadresse sind am Zähler einstellbar: die Werte hier sind die Werkseinstellung (Adresse 1), maßgeblich ist, was im Menü des Zählers steht.; Mehrere Zähler an einem Bus brauchen dieselbe Baudrate und Parität und jeder eine eigene Adresse. |
| Eastron | SDM320C |  |  | ungeprüft | modbus | Baudrate, Parität und Geräteadresse sind am Zähler einstellbar: die Werte hier sind die Werkseinstellung (Adresse 1), maßgeblich ist, was im Menü des Zählers steht.; Mehrere Zähler an einem Bus brauchen dieselbe Baudrate und Parität und jeder eine eigene Adresse. |
| Eastron | SDM630 |  |  | im Feld getestet | modbus | Baudrate, Parität und Geräteadresse sind am Zähler einstellbar: die Werte hier sind die Werkseinstellung (Adresse 1), maßgeblich ist, was im Menü des Zählers steht.; Mehrere Zähler an einem Bus brauchen dieselbe Baudrate und Parität und jeder eine eigene Adresse. |

## Emlog

Emlog-Datenlogger (Electronic Meter Log) über seine HTTP-Schnittstelle: ein Zähler des Loggers je Gerät. Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| EMLOG | Zähler 1 |  |  | ungeprüft | http |  |
| EMLOG | Zähler 2 |  |  | ungeprüft | http |  |
| EMLOG | Zähler 3 |  |  | ungeprüft | http |  |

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
| GoodWe | ET / EH (Hybrid) |  |  | ungeprüft | modbus | Schließen Sie den RS485-Anschluss des Wechselrichters an. Der WLAN- oder LAN-Stick von GoodWe wird nicht unterstützt.; Ab Werk hat der Wechselrichter die Adresse 247 (9600 Baud); der Assistent schlägt sie vor. Ändern lässt sie sich am Display oder in der App SolarGo.; Netzwerte gibt es nur mit dem Smart Meter am Wechselrichter.; Die Netzleistung hat keine Rolle in der Bilanz, weil die Unterlage ihr Vorzeichen nicht nennt. Netzbezug und Einspeisung zählen über die Zählerstände. |
| GoodWe | XS / DNS / MS / SDT G2 |  |  | ungeprüft | modbus | Schließen Sie den RS485-Anschluss des Wechselrichters an. Der WLAN- oder LAN-Stick von GoodWe wird nicht unterstützt.; Ab Werk hat der Wechselrichter die Adresse 247 (9600 Baud); der Assistent schlägt sie vor. Ändern lässt sie sich am Display oder in der App SolarGo.; Ohne Sonne ist der Wechselrichter abgeschaltet und antwortet nicht. Testen Sie bei Tageslicht. |

## Growatt-Wechselrichter

Growatt-Wechselrichter über Modbus (RS485 oder Netzwerk). Bisher sind nur die Reihe MIC/MIN TL-X und die S-Serie (Firmware G.) an Geräten geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Growatt | MAX/MID/MAC TL3-X |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) heißt in der Anleitung des Wechselrichters „COM-Adresse“. Ab Werk ist sie meist 1, der Assistent schlägt sie vor; jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | MIC/MIN TL-X |  |  | im Feld getestet | modbus | Die Geräteadresse (Unit-ID) heißt in der Anleitung des Wechselrichters „COM-Adresse“. Ab Werk ist sie meist 1, der Assistent schlägt sie vor; jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | MIN TL-XH |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) heißt in der Anleitung des Wechselrichters „COM-Adresse“. Ab Werk ist sie meist 1, der Assistent schlägt sie vor; jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | MOD TL3-X |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) heißt in der Anleitung des Wechselrichters „COM-Adresse“. Ab Werk ist sie meist 1, der Assistent schlägt sie vor; jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | MOD/MID TL3-XH |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) heißt in der Anleitung des Wechselrichters „COM-Adresse“. Ab Werk ist sie meist 1, der Assistent schlägt sie vor; jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | S-Serie, z. B. 750S und 1650S (Firmware G., Protokoll V3.05) |  |  | im Feld getestet | modbus | Die Geräteadresse (Unit-ID) heißt in der Anleitung des Wechselrichters „COM-Adresse“. Ab Werk ist sie meist 1, der Assistent schlägt sie vor; jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen. |
| Growatt | SPA |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) heißt in der Anleitung des Wechselrichters „COM-Adresse“. Ab Werk ist sie meist 1, der Assistent schlägt sie vor; jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | SPF/SPE Off-Grid |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) heißt in der Anleitung des Wechselrichters „COM-Adresse“. Ab Werk ist sie meist 1, der Assistent schlägt sie vor; jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |
| Growatt | SPH/MIX |  |  | ungeprüft | modbus | Die Geräteadresse (Unit-ID) heißt in der Anleitung des Wechselrichters „COM-Adresse“. Ab Werk ist sie meist 1, der Assistent schlägt sie vor; jedes Gerät am selben Bus braucht eine eigene.; Nachts schläft der Wechselrichter und antwortet nicht: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Mit einem Shine-WLAN- oder LAN-Dongle geht Modbus TCP ab Firmware 3.1.1.1, oft auf Port 502 oder 1502; sonst nimmt man einen RS485-Netzwerkadapter und den Modus „RTU über TCP“ oder „Modbus TCP“. |

## Huawei-Wechselrichter (SUN2000)

Huawei-Wechselrichter SUN2000 (MAP0, M1, M0, L0) mit Batterie und Stromzähler über Modbus (Netzwerk oder RS485). Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Huawei | SUN2000 M1 / M0 / L0 |  |  | ungeprüft | modbus | Modbus TCP muss am Wechselrichter freigeschaltet sein. Dafür braucht es den Installateurzugang; fragen Sie notfalls Ihren Installateur.; Im Netzwerk ist der Port 502. Greift schon ein anderes Programm auf den Wechselrichter zu, kann es zu Störungen kommen.; Alternativ schließen Sie den RS485-Anschluss an (meist 9600 Baud, 8N1).; Ab Werk ist die Adresse 1; der Assistent schlägt sie vor. Ist am Wechselrichter eine andere eingestellt, tragen Sie diese ein.; Netzwerte gibt es nur mit dem Smart Power Sensor von Huawei am Wechselrichter.; Für diese Reihe sind die Register von Zähler und Batterie nicht durch eine Herstellerunterlage belegt. Vergleichen Sie diese Werte besonders genau. |
| Huawei | SUN2000 MAP0 (Hybrid) |  |  | ungeprüft | modbus | Modbus TCP muss am Wechselrichter freigeschaltet sein. Dafür braucht es den Installateurzugang; fragen Sie notfalls Ihren Installateur.; Im Netzwerk ist der Port 502. Greift schon ein anderes Programm auf den Wechselrichter zu, kann es zu Störungen kommen.; Alternativ schließen Sie den RS485-Anschluss an (meist 9600 Baud, 8N1).; Ab Werk ist die Adresse 1; der Assistent schlägt sie vor. Ist am Wechselrichter eine andere eingestellt, tragen Sie diese ein.; Netzwerte gibt es nur mit dem Smart Power Sensor von Huawei am Wechselrichter. |

## Kostal-Geräte

Kostal-Wechselrichter (PIKO IQ, PLENTICORE, PIKO CI) und Smart Energy Meter über Modbus TCP. Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Kostal | KOSTAL Smart Energy Meter G1/G2 |  |  | ungeprüft | modbus | Schalten Sie in der Weboberfläche des Smart Energy Meters den Modbus-TCP-Slave ein (Port 502). Die vorgeschlagene Unit-ID 1 ist angenommen.; Die Netzwerte stimmen für die Bilanz, wenn der Zähler am Hausanschluss sitzt. Sitzt er woanders, wählen Sie die Rollen ab. |
| Kostal | PIKO CI |  |  | ungeprüft | modbus | Schalten Sie in der Weboberfläche des Wechselrichters Modbus TCP ein. Ab Werk gelten Port 1502 und Unit-ID 71.; Die Leistung am Zähler des Wechselrichters hat keine Rolle in der Bilanz, weil ihr Vorzeichen vom Einbauort des Zählers abhängt. |
| Kostal | PIKO IQ / PLENTICORE |  |  | ungeprüft | modbus | Schalten Sie in der Weboberfläche des Wechselrichters Modbus TCP ein. Ab Werk gelten Port 1502 und Unit-ID 71.; Das Profil muss zur Byte-Reihenfolge passen, die am Wechselrichter eingestellt ist: ab Werk „little-endian (CDAB)“, sonst das Profil mit SunSpec-Reihenfolge. Der Test prüft das.; Die Leistung am Zähler des Wechselrichters hat keine Rolle in der Bilanz, weil ihr Vorzeichen vom Einbauort des Zählers abhängt. |
| Kostal | PIKO IQ / PLENTICORE (SunSpec-Reihenfolge) |  |  | ungeprüft | modbus | Schalten Sie in der Weboberfläche des Wechselrichters Modbus TCP ein. Ab Werk gelten Port 1502 und Unit-ID 71.; Das Profil muss zur Byte-Reihenfolge passen, die am Wechselrichter eingestellt ist: ab Werk „little-endian (CDAB)“, sonst das Profil mit SunSpec-Reihenfolge. Der Test prüft das.; Die Leistung am Zähler des Wechselrichters hat keine Rolle in der Bilanz, weil ihr Vorzeichen vom Einbauort des Zählers abhängt. |

## Stromzähler

Elektronische Haushaltszähler (eHZ) und andere Stromzähler mit optischer Schnittstelle (SML, D0) über einen USB-Infrarot-Lesekopf.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| erkennt Geräte selbst |  |  |  |  |  |  |

## MPP Solar / Voltronic (PI30)

Hybrid- und Inselwechselrichter mit dem Protokoll PI30 (MPP Solar, Voltronic Axpert, PIP und baugleiche) über RS232, direkt oder über einen seriellen Netzwerkadapter. Nur lesen. Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| MPP Solar / Voltronic | PI30 (Axpert, MPP Solar, PIP, MAX …) |  |  | ungeprüft | serial (pi30), tcp (pi30) | Der Wechselrichter spricht RS232 mit 2400 Baud, 8 Datenbits, keine Parität, 1 Stoppbit. Verbinden Sie seine RS232-Buchse (RJ45 oder DB9) mit dem Rechner, bei Bedarf über einen USB-Seriell-Wandler. Das mitgelieferte USB-Kabel (USB-HID) wird noch nicht unterstützt. Pro Schnittstelle ein Wechselrichter.; Stellen Sie am seriellen Netzwerkadapter 2400 Baud, 8 Datenbits, keine Parität und 1 Stoppbit ein und verbinden Sie ihn mit der RS232-Buchse des Wechselrichters. |
| MPP Solar / Voltronic | PI30 Revo (Sorotec Revo und baugleiche) |  |  | ungeprüft | serial (pi30), tcp (pi30) | Nur wählen, wenn der Hersteller ‚Revo‘ nennt; im Zweifel das Profil PI30.; Der Wechselrichter spricht RS232 mit 2400 Baud, 8 Datenbits, keine Parität, 1 Stoppbit. Verbinden Sie seine RS232-Buchse (RJ45 oder DB9) mit dem Rechner, bei Bedarf über einen USB-Seriell-Wandler. Das mitgelieferte USB-Kabel (USB-HID) wird noch nicht unterstützt. Pro Schnittstelle ein Wechselrichter.; Stellen Sie am seriellen Netzwerkadapter 2400 Baud, 8 Datenbits, keine Parität und 1 Stoppbit ein und verbinden Sie ihn mit der RS232-Buchse des Wechselrichters. |

## Peacefair PZEM-Module

Peacefair-Messmodule PZEM-003/017 (Gleichstrom) und PZEM-004T V3 (Wechselstrom) über Modbus (serielle Schnittstelle oder Netzwerk). Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Peacefair | PZEM-003 / PZEM-017 |  |  | ungeprüft | modbus | Das Modul arbeitet mit 9600 Baud, 8 Datenbits, keine Parität und 2 Stoppbits. Die Geräteadresse hat es ab Werk auf 1; ändern lässt sie sich nur mit einem anderen Programm über Modbus, denn das Modul hat weder Taster noch Anzeige und confluxius schreibt nicht ins Gerät. Bei einem Netzwerkadapter stellen Sie diese Werte am Adapter selbst ein. Mehrere Module an einem RS485-Bus brauchen jedes eine eigene Adresse. |
| Peacefair | PZEM-004T V3 |  |  | ungeprüft | modbus | Das Modul arbeitet mit 9600 Baud, 8 Datenbits, keine Parität und einem Stoppbit. Die Geräteadresse hat es ab Werk auf 1; ändern lässt sie sich nur mit einem anderen Programm über Modbus, denn das Modul hat weder Taster noch Anzeige und confluxius schreibt nicht ins Gerät. Eine TTL-Leitung ist kein Bus: Nehmen Sie für jedes Modul einen eigenen USB-TTL-Adapter.; Das Wechselstrom-Modul braucht 5 V an seiner TTL-Schnittstelle: Verbinden Sie 5 V, RX, TX und GND mit dem USB-TTL-Adapter. Es hängt am Netz (bis 260 V): Der Einbau gehört in die Hand einer Elektrofachkraft. |

## Schüco-Wechselrichter

Schüco-Wechselrichter über RS485, direkt oder über einen seriellen Netzwerkadapter.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Schüco | SGI 3502 |  |  | im Feld getestet | serial (schueco), tcp (schueco) | Adresse am Gerät einstellen (1 bis 99); jedes Gerät am Bus braucht eine eigene.; Der Bus braucht einen Abschluss am letzten Gerät.; Der Wechselrichter ist nachts stromlos: an der Instanz availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30} und in der Konfiguration einen Standort setzen.; Stellen Sie am Netzwerkadapter 9600 Baud, 8 Datenbits, keine Parität und 1 Stoppbit ein und hängen Sie ihn an den RS485-Bus der Wechselrichter. |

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

## SMA Energy Meter

SMA Energy Meter (EMETER-10, 1.0, 2.0) und Sunny Home Manager 2.0: liest die Messwerte des Zählers aus dem Speedwire-Multicast im Heimnetz. Das Gerät wird nie angesprochen.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| erkennt Geräte selbst |  |  |  |  |  |  |

## SolarEdge-Wechselrichter

SolarEdge-Wechselrichter für Häuser mit Stromzähler und Batterie über Modbus (Netzwerk oder RS485). Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| SolarEdge | SE (mit Batterie) |  |  | ungeprüft | modbus | Modbus TCP ist ab Werk ausgeschaltet. Schalten Sie es in SolarEdge Go oder am Display des Wechselrichters ein.; Modbus TCP geht nur über das Netzwerkkabel, nicht über WLAN. Der Port ist 1502, die Adresse 1.; Der Wechselrichter lässt nur eine Verbindung zu. Liest schon ein anderes Programm mit, schlägt der Test fehl.; Alternativ schließen Sie den RS485-Anschluss an (ab Werk 115200 Baud, 8N1; Protokoll SunSpec).; Netzwerte gibt es nur mit einem Stromzähler am Wechselrichter, der Bezug und Einspeisung misst.; Gelesen wird eine Batterie. Die PV-Leistung wird aus Wechselrichter und Batterie berechnet; bei zwei Batterien stimmt sie nicht. |
| SolarEdge | SE (ohne Batterie) |  |  | ungeprüft | modbus | Modbus TCP ist ab Werk ausgeschaltet. Schalten Sie es in SolarEdge Go oder am Display des Wechselrichters ein.; Modbus TCP geht nur über das Netzwerkkabel, nicht über WLAN. Der Port ist 1502, die Adresse 1.; Der Wechselrichter lässt nur eine Verbindung zu. Liest schon ein anderes Programm mit, schlägt der Test fehl.; Alternativ schließen Sie den RS485-Anschluss an (ab Werk 115200 Baud, 8N1; Protokoll SunSpec).; Netzwerte gibt es nur mit einem Stromzähler am Wechselrichter, der Bezug und Einspeisung misst.; Wählen Sie dieses Profil nur, wenn keine Batterie am Wechselrichter hängt. Sonst wäre die PV-Leistung falsch. |

## Sungrow-Hybridwechselrichter

Sungrow-Hybridwechselrichter der Reihe SH für Häuser (RS, RT, T, RL, TA, SA) über Modbus (Netzwerk oder RS485). Noch an keinem Gerät geprüft.

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Sungrow | SH (Hybrid) |  |  | ungeprüft | modbus | Im Netzwerk verbinden Sie sich mit dem LAN-Anschluss des Wechselrichters oder mit dem Stick WiNet-S (Port 502). Über den iHomeManager geht es nicht.; Alternativ schließen Sie den RS485-Anschluss an (9600 Baud, 8N1).; Ab Werk ist die Adresse 1; der Assistent schlägt sie vor.; Netz- und Verbrauchswerte gibt es nur mit einem Smart Meter, der direkt am Wechselrichter angeschlossen ist. |

## Tasmota

Schalter und Sensoren mit Tasmota-Firmware über das Netzwerk (HTTP).

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| erkennt Geräte selbst |  |  |  |  |  |  |

## Victron (GX)

Victron-Systeme über den Modbus-TCP-Server eines GX-Geräts (Cerbo GX, Venus GX, CCGX).

| Hersteller | Modell | Firmware von | Firmware bis | Verifikation | Varianten | Einrichtungshinweise |
| --- | --- | --- | --- | --- | --- | --- |
| Victron Energy | Batteriewächter (SmartShunt, BMV) |  |  | im Feld getestet | modbus | Schalten Sie im GX unter Einstellungen → Integrationen den Modbus TCP Server ein (Port 502). Jeder Dienst des GX hat eine eigene Unit-ID: Das Gesamtsystem antwortet unter 100, die übrigen Nummern zeigt der GX unter Modbus TCP Server → Verfügbare Dienste. |
| Victron Energy | Gesamtsystem |  |  | im Feld getestet | modbus | Schalten Sie im GX unter Einstellungen → Integrationen den Modbus TCP Server ein (Port 502). Jeder Dienst des GX hat eine eigene Unit-ID: Das Gesamtsystem antwortet unter 100, die übrigen Nummern zeigt der GX unter Modbus TCP Server → Verfügbare Dienste. |
| Victron Energy | MPPT-Laderegler |  |  | im Feld getestet | modbus | Schalten Sie im GX unter Einstellungen → Integrationen den Modbus TCP Server ein (Port 502). Jeder Dienst des GX hat eine eigene Unit-ID: Das Gesamtsystem antwortet unter 100, die übrigen Nummern zeigt der GX unter Modbus TCP Server → Verfügbare Dienste. |

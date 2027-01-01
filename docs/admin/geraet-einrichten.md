# Gerät einrichten

Der Assistent legt ein Gerät an, **ohne dass die Plattform neu gestartet werden muss**. Er steht in der Weboberfläche unter *Geräte* → „+ Gerät einrichten“ (`/geraete/neu`). Auch Ändern und Entfernen eines Geräts geht im laufenden Betrieb (siehe unten).

Welche Arten von Geräten der Assistent anbietet und welche Angaben er verlangt, bestimmt das jeweilige Plugin; der Assistent selbst liefert nur die gemeinsamen Schritte (Anschluss, Erkennen, Test, Name). Welche Geräte mitgeliefert sind, zeigt das [Inhaltsverzeichnis](#inhalt). Wie ein Plugin sich im Assistenten beschreibt (`wizard = Setup(...)`, Anschlussarten, Voreinstellungen), steht im Handbuch für Plugin-Entwickler unter „Einrichtung im Assistenten“; ein Plugin ohne diese Beschreibung erscheint nicht im Assistenten, bleibt aber über die Konfigurationsdatei nutzbar.

Im ersten Schritt wählen Sie das Gerät. Die Kacheln stehen in den Abschnitten *Wechselrichter und Speicher*, *Stromzähler und Messmodule*, *Schalter und Netzwerkgeräte* und *Dienste und Berechnungen*, bei Plugins ohne Angabe auch unter *Weitere*. Das Suchfeld darüber blendet alle anderen aus; es findet den Hersteller und, wo das Plugin sie kennt, auch das Modell vom Typenschild (zum Beispiel „SDM630“). Fehlt Ihr Gerät, hilft die Kachel „Mein Gerät fehlt“ am Ende.

Bei **Modbus-Geräten an einer seriellen Schnittstelle** (RS485- oder TTL-Adapter) erscheinen nach der Wahl des Anschlusses die Felder **Baudrate**, **Parität** und **Stoppbits**. Vorbelegt sind die üblichen Werte des Geräts. Maßgeblich ist, was am Gerät eingestellt ist: Weicht es ab, tragen Sie den Wert des Geräts ein, sonst antwortet es nicht. Benutzt schon ein anderes Gerät diese Leitung, fehlen die Felder: Alle Geräte an einer Leitung brauchen dieselben Einstellungen, und es gelten die vorhandenen. Nach dem Anlegen lassen sich diese Angaben nicht mehr ändern; stimmt eine nicht, [entfernen](geraet-aendern-entfernen.md#entfernen) Sie das Gerät und richten es neu ein.

## Inhalt

**Wechselrichter und Speicher**

- [Batterie über Bluetooth (Power Queen, Hysincere)](bluetooth.md)
- [Mehrere Akkus als eine Batterie, Vergleich mit einem Strommessgerät am Batteriekabel (Shunt)](batteriegruppe.md)
- [Daly Smart BMS (Akku-Management)](#daly-smart-bms-akku-management)
- [Fronius-Anlagen](#fronius-anlagen)
- [GoodWe-Wechselrichter](#goodwe-wechselrichter)
- [Growatt-Wechselrichter](#growatt-wechselrichter)
- [Huawei-Wechselrichter (SUN2000)](#huawei-wechselrichter-sun2000)
- [Kostal-Geräte](#kostal-geräte)
- [MPP Solar / Voltronic (PI30)](#mpp-solar--voltronic-pi30)
- [Schüco-Wechselrichter](#schüco-wechselrichter)
- [SMA-Wechselrichter](#sma-wechselrichter)
- [SolarEdge-Wechselrichter](#solaredge-wechselrichter)
- [Sungrow-Hybridwechselrichter](#sungrow-hybridwechselrichter)
- [Victron (GX)](#victron-gx)

**Stromzähler und Messmodule**

- [Stromzähler (eHZ, Lesekopf am USB)](#stromzähler)
- [Carlo-Gavazzi-Zähler (EM24 Ethernet)](#carlo-gavazzi-zähler-em24-ethernet)
- [Eastron-SDM-Zähler](#eastron-sdm-zähler)
- [Emlog (Datenlogger)](#emlog-datenlogger)
- [Peacefair-Module (PZEM)](#peacefair-module-pzem)
- [SMA Energy Meter und Sunny Home Manager](#sma-energy-meter-und-sunny-home-manager)

**Schalter, Netzwerkgeräte und Dienste**

- [MQTT-Gerät](#mqtt-gerät)
- [Shelly](#shelly)
- [Tasmota](#tasmota)

**Für alle Geräte**

- [Serielle Anschlüsse benennen (Linux)](#serielle-anschlüsse-benennen-linux)
- [Was beim Anlegen geschieht](#was-beim-anlegen-geschieht)
- [Was der Test berührt](#was-der-test-berührt)
- [Netzwerkgeräte: nur Adressen im Heimnetz](#netzwerkgeräte-nur-adressen-im-heimnetz)
- [Wo das Passwort eines Geräts bleibt](#wo-das-passwort-eines-geräts-bleibt)
- [Geräte mit einem ungeprüften Profil](#geräte-mit-einem-ungeprüften-profil)
- [Profil eines Geräts anpassen](#profil-eines-geräts-anpassen)
- [Ein fehlendes Gerät einreichen](#ein-fehlendes-gerät-einreichen)
- [Ändern und entfernen](#ändern-und-entfernen)
- [Nicht im Assistenten](#nicht-im-assistenten)

<!-- Neue Geräte: in die passende Gruppe unten alphabetisch einsortieren und hier verlinken. -->

## Wechselrichter und Speicher

### Daly Smart BMS (Akku-Management)

Das **Daly Smart BMS** überwacht einen Lithium-Akku. confluxius liest über dessen UART-Schnittstelle Gesamtspannung, Strom, Ladezustand, Zellspannungen, Temperaturen, Zustand, Zyklen, Alarme und Fehlercode und **schreibt nie**. Das Profil stammt allein aus dem Protokolldokument des Herstellers (V1.2) und ist **ungeprüft**: Der Assistent verlangt nach dem Test den Vergleich eines Werts mit dem Gerät (siehe „Geräte mit einem ungeprüften Profil“).

1. **Gerätetyp** „Daly Smart BMS“. Es gibt nur ein Profil, Sie wählen keines aus.
2. **Verbindung:** entweder **seriell** (USB-UART-Adapter mit 3,3-V-Pegel an den UART-Anschluss des BMS: TX, RX, GND; der TX-Ausgang des BMS ist laut Hersteller ein offener Kollektor, bei Lesefehlern hilft ein Pull-up am Adapter) oder **im Netzwerk** über eine UART-WLAN-Brücke. Die Leitung ist fest 9600 Baud, 8 Datenbits, keine Parität, 1 Stoppbit. Ein BMS je Schnittstelle.
3. **Test:** confluxius fragt das BMS, auf wie viele Zellen es eingestellt ist (3 bis 32), und legt genau diese Zellspannungen an; die Zahl steht als „Zellen laut BMS“ unter den Werten. Danach folgt der Vergleich eines Werts (ungeprüftes Profil).
4. **Akku:** Die **Anzahl der Zellen** lassen Sie normalerweise leer. Eintragen (3 bis 32) müssen Sie sie nur, wenn das BMS keine gültige Zahl meldet; dann liest confluxius alle 32 Zellen, die fehlenden bleiben leer, und das Protokoll meldet `daly_cell_count_invalid`. Eine eingetragene Zahl hat Vorrang; weicht das BMS davon ab, steht `daly_cell_count_differs` im Protokoll. Eine eingetragene Zahl legt die Zellen beim Start auch dann an, wenn das BMS noch nicht antwortet; ohne sie erscheinen die Werte erst nach der ersten Antwort. Der Schritt fragt außerdem den Takt ab.
5. **Name** wie bei den anderen Geräten.

confluxius fragt die Zellzahl beim Start und danach einmal in der Stunde. Stellen Sie das BMS auf eine andere Zellzahl um, übernimmt confluxius sie spätestens nach einer Stunde (oder sofort nach einem Neustart). Die Zahl ändern oder löschen Sie unter Geräte → Bearbeiten → Einstellungen; sinkt sie, verschwinden die überzähligen Zellen aus der Anzeige (ihre Daten bleiben), und sie kommen zurück, wenn die Zahl wieder steigt.

Der Strom ist positiv beim Laden und negativ beim Entladen, die Leistung ist Spannung mal Strom. Die Restkapazität steht in Amperestunden im Namen.

Die Alarme meldet das BMS als Bits in sieben Bytes; confluxius zeigt jedes Byte als Zahl, 0 heißt kein Alarm: **Alarme Spannung** (Zell- und Gesamtspannung zu hoch oder zu niedrig), **Alarme Temperatur** (beim Laden und Entladen), **Alarme Strom und Ladezustand**, **Alarme Abweichung** (zwischen Zellen), **Fehler MOSFET**, **Fehler Elektronik** und **Fehler Messung und Schutz** (unter anderem der Kurzschlussschutz). Welches Bit was bedeutet, steht im Protokolldokument des Herstellers bei Data ID 0x98. Der **Fehlercode** ist ein eigenes Byte dahinter.

### Fronius-Anlagen

Fronius-Anlagen werden über die **Solar API** gelesen (HTTP im Netzwerk), **nie beschrieben**. Das Plugin stammt allein aus den Unterlagen von Fronius und ist **ungeprüft**: Es wurde an keinem Gerät ausprobiert. Vergleichen Sie nach dem Anlegen einen Wert mit der Weboberfläche oder der App von Fronius. Rückmeldungen sind besonders willkommen: in der Geräteliste über **Rückmeldung zum Gerät geben**.

#### Unterstützte Anlagen

- Anlagen mit einem Datalogger (Datamanager oder Hybridmanager), zum Beispiel mit Wechselrichtern der Reihen Galvo, Symo, Primo, Eco, Symo Hybrid und IG hinter einem Datamanager
- GEN24-Wechselrichter

Für **Tauro** und **Tauro ECO** ist die Solar API in den vorliegenden Unterlagen nicht beschrieben. confluxius schließt sie nicht aus, sagt aber nicht zu, dass sie antworten.

#### Vorbereiten: Solar API einschalten

Beim GEN24 ist die Solar API bei neueren Geräten (ab Softwarepaket 1.14.1) und nach einem Zurücksetzen auf Werkseinstellungen **ausgeschaltet**. Schalten Sie sie in der Weboberfläche des Geräts unter **Kommunikation → Solar API** ein. Geben Sie dem Gerät im Router eine feste IP-Adresse.

#### Anlegen

1. **Gerätetyp** „Fronius“.
2. **Anschluss.** IP-Adresse des Datamanagers oder des GEN24, Port 80.
3. **Abfrage.** Alle **15 Sekunden** (einstellbar, mindestens 10). Zwischen zwei Anfragen liegen mindestens 4 Sekunden, wie Fronius es vorgibt.
4. **Test**, **Name und Rollen**, **Anlegen**. Die vorgeschlagenen Rollen können Sie dort ändern oder auf „Keine Rolle“ setzen.

Ein Eintrag steht für alles, was unter dieser Adresse antwortet: einen Datalogger mit seinen Wechselrichtern oder einen GEN24. Mehrere GEN24 legen Sie einzeln an. Ein Modell wählen Sie nicht: confluxius übernimmt, was die Anlage meldet.

#### Welche Werte es gibt

| Wert | Bedeutung | Vorhanden |
| --- | --- | --- |
| PV-Leistung | Erzeugung; 0 W, wenn kein Wechselrichter läuft | immer |
| Netzleistung | positiv = Bezug, negativ = Einspeisung | mit Zähler |
| Hausverbrauch | positiv = Verbrauch, wie die Anlage ihn meldet | mit Zähler |
| Eigenverbrauchsanteil, Autarkiegrad | in Prozent | mit Zähler |
| Akkuleistung | positiv = Laden, negativ = Entladen; 0 W, wenn kein Akku aktiv ist | mit Akku |
| Ertrag gesamt | in kWh | immer; beim GEN24 erst ab Softwarepaket 1.14 mit Wert |
| Ertrag heute, Ertrag dieses Jahr | in kWh | bei Anlagen mit Datalogger; ein GEN24 meldet sie nicht |
| je Wechselrichter: Modell, Seriennummer, Status | als Text; kommen wenige Sekunden nach den ersten Werten und werden alle 5 Minuten erneuert | Modell immer, der Rest soweit gemeldet |
| je Wechselrichter: Ladezustand | in Prozent | wo gemeldet |

Ein GEN24 nennt über die Solar API **weder Modell noch Firmware**; als Modell steht „GEN24“ da. Bei Anlagen mit Datalogger ist die angezeigte Firmware die des Dataloggers.

Hat die Anlage einmal einen Zähler, einen Akku oder einen Wechselrichter gemeldet, bleiben die zugehörigen Werte erhalten, solange confluxius läuft. Fehlt etwas vorübergehend, ist der Wert „nicht verfügbar“. Nach einem Neustart richtet sich die Auswahl wieder nach dem, was die Anlage dann meldet.

#### Rollen in der Energiebilanz

confluxius vergibt von selbst **Erzeugung (PV)** an die PV-Leistung, **Netz** an die Netzleistung und **Akku** an die Akkuleistung. Den Hausverbrauch rechnet die Bilanz selbst.

Haben Sie in confluxius schon einen anderen Zähler mit den Rollen für Netzbezug und Einspeisung, zählt die Bilanz doppelt. Setzen Sie dann in der Geräteliste unter **Werte bearbeiten** → Spalte „Rolle in der Energiebilanz“ bei einem der beiden die Rolle auf **„Keine Rolle“**. Dasselbe gilt für die PV-Erzeugung, wenn ein weiteres Gerät dieselben Wechselrichter misst, und für mehrere GEN24, die denselben Zähler melden.

### GoodWe-Wechselrichter

GoodWe-Wechselrichter werden über **Modbus** gelesen und **nie beschrieben**. Die Profile stammen allein aus den Registerlisten von GoodWe und sind **ungeprüft**: Sie wurden an keinem Gerät ausprobiert. Vergleichen Sie nach dem Anlegen einige Werte mit dem Display oder der App von GoodWe. Rückmeldungen sind besonders willkommen.

#### Welches Profil

| Gerät | Profil |
| --- | --- |
| Wechselrichter ohne Speicher: XS, DNS, MS, SDT G2 | XS / DNS / MS / SDT G2 |
| Hybrid-Wechselrichter mit Hochvolt-Speicher: ET, EH | ET / EH (Hybrid) |

Wählen Sie das Profil nach dem **Typenschild**. Passt es nicht zum Gerät, zeigt die Profilprüfung keine Werte und meldet, dass das Gerät die Register nicht kennt; das richtige Profil schlägt der Assistent nicht vor.

Nicht unterstützt sind die großen Reihen MT und SMT, die Niedervolt-Hybride ES, EM und SBP, der Anlagenregler SEC3000C und der WLAN- oder LAN-Stick von GoodWe.

#### Anschließen und anlegen

Verbunden wird über den **RS485-Anschluss** des Wechselrichters: mit einem USB-RS485-Adapter oder einem Netzwerk-Seriell-Wandler. Ab Werk gelten **9600 Baud** (8N1) und die **Adresse 247**.

1. **Gerätetyp** „GoodWe-Wechselrichter“, dann das **Profil**.
2. **Anschluss** und **Adresse**. Der Assistent schlägt die Werkseinstellung **247** vor.
3. **Test**, **Name**, **Anlegen**.

Ein Wechselrichter ohne Speicher ist ohne Sonne abgeschaltet und antwortet dann nicht; legen Sie ihn bei Tageslicht an.

#### Welche Werte es gibt

| Profil | Werte |
| --- | --- |
| XS / DNS / MS / SDT G2 | AC-Leistung, Ertrag gesamt und heute, Status, Temperatur, Modell |
| ET / EH (Hybrid) | PV-Leistung und PV-Ertrag, AC-Leistung, Batterie (Leistung, geladen, entladen, Ladezustand), Netzleistung, Netzbezug und Einspeisung, Hausverbrauch, Status, Temperatur, Modell |

Netzwerte gibt es beim Hybrid nur mit dem Smart Meter am Wechselrichter.

#### Rollen in der Energiebilanz

PV, Batterie, Netzbezug und Netzeinspeisung geben ihre Rolle vor. **Die Netzleistung des Hybrids hat keine Rolle** und wird so angezeigt, wie der Wechselrichter sie meldet: Die Unterlage nennt nicht, welches Vorzeichen Bezug bedeutet. Das Vorzeichen der Batterieleistung (positiv = Laden) folgt dem gemeldeten Batteriezustand.

#### Noch offen

Ohne Gerät nicht prüfbar waren: ob die Registeradressen genau wie in den Unterlagen gelten, ob der SDT G2 dieselben Register wie XS und MS benutzt, wie nicht vorhandene PV-Eingänge eines Hybrids antworten und ob ältere Firmware die Netz- und Zählerwerte kennt. Bleiben einzelne Werte „nicht verfügbar“, liegt es wahrscheinlich an einer dieser Annahmen.

### Growatt-Wechselrichter

Der Wechselrichter wird gelesen; beschrieben wird bei den Klassen MIC/MIN TL-X und S-Serie nur die **Leistungsgrenze** (siehe unten). Sein Profil stammt aus der Herstellerunterlage (Growatt Modbus RTU Protocol, V1.39; für ältere Geräte mit Firmware „G.“ die Version V3.05). Das Profil der Reihe **MIC/MIN TL-X** ist **an einem Gerät geprüft** (MIC 1500TL-X, Dezember 2026, confluxius 0.5.0, über RS485), das der **S-Serie (Firmware G.)** an zwei Geräten (Firmware G.1.8, DTC 210, Dezember 2026, confluxius 0.5.0, über RS485). Die übrigen Reihen sind **ungeprüft**: Der Assistent fragt nach dem Test, ob das Display oder die App des Geräts ungefähr dieselben Werte zeigt (siehe „Geräte mit einem ungeprüften Profil“).

1. **Gerätetyp** „Growatt-Wechselrichter“.
2. **Geräteklasse.** Sie müssen die Klasse Ihres Wechselrichters wählen (steht auf dem Typenschild). Die Klassen unterscheiden sich in den Registern, die gelesen werden; nach dem Test vergleicht confluxius die Kennung des Geräts (DTC) mit der Klasse und **warnt**, wenn sie nicht passt, bricht aber nicht ab. Zur Wahl stehen:

   | Klasse | Gerät | Kennung (DTC) | Anfragen je Durchlauf |
   | --- | --- | --- | --- |
   | MIC/MIN TL-X | einphasig, ohne Akku | 5200, 5201 | 1 |
   | MAX/MID/MAC TL3-X | dreiphasig, ohne Akku (auch MAX 1500V) | 5000, 5001, 5003, 5500 bis 5502 | 1 |
   | MOD TL3-X | dreiphasig, ohne Akku | 5002 | 1 |
   | MIN TL-XH | einphasig, mit Akku | 5100 | 2 |
   | MOD/MID TL3-XH | dreiphasig, mit Akku | 5400, 5401 | 2 |
   | SPH/MIX | einphasig, mit Akku | 3501 bis 3504 | 2 |
   | SPA | Speicher-Wechselrichter, AC-gekoppelt (ohne eigenen PV-Eingang) | 3701, 3715, 3716, 3735 | 2 |
   | SPF/SPE Off-Grid | netzunabhängig, mit Akku (SPF 3000 bis 6000, SPF 5000 ES, SPE 8000 bis 12000 ES) | 3400 bis 3403, 20105, 64541 | 2 |
   | S-Serie, z. B. 750S und 1650S (Firmware G., Protokoll V3.05) | ältere Geräte, deren Firmware mit „G.“ beginnt (zum Beispiel G.1.8); einphasig gelesen, ohne Akku | 001xx bis 010xx (wird angezeigt, erkannt wird an der Firmware) | 3 |

   Bei den Klassen mit Akku kommen Ladezustand, Akkuspannung sowie Lade- und Entladeleistung dazu. Netzbezug, Netzeinspeisung und Hausverbrauch melden die Hybride (MIN TL-XH, MOD/MID TL3-XH, SPH/MIX) und der SPA; der SPF/SPE Off-Grid hat nur Messwerte seines Netzeingangs. Der SPA hat keinen eigenen PV-Eingang und deshalb keine PV-Werte (er meldet aber die Energie einer externen PV-Anlage neben ihm). Bei den Hybriden mit zwei Akkuwandlern zeigen Ladezustand, Spannung und Leistung nur den ersten Wandler. Zwei Anfragen mit der Pause dauern etwa 2 Sekunden. Die Kennungen von MAC, MAX, MID XH, MIX, SPA, SPF (3400 bis 3403) stammen aus einer ungeprüften Liste, bei diesen Geräten kann die Warnung trotz richtiger Wahl erscheinen. Dass der MOD TL3-X (5002) und der SPE (64541) dieselben Register wie ihre Klasse haben, belegt die Unterlage nicht, es ist das Wort der Community-Liste; bei diesen beiden Geräten zeigt der Test, ob die Werte stimmen. Beim SPF/SPE Off-Grid steht die Akkuleistung mit Vorzeichen (Entladen positiv, Laden negativ). **Nicht unterstützt** sind der dreiphasige SPA (Kennung 3725), WIT (seine eigene Eingangstabelle ab Register 8000 steht nicht in der Unterlage), das MIN TL-XH2 (es antwortet nur auf Register ab 30000) und ältere Reihen, die weder V1.39 noch V3.05 sprechen; wer sie wählt oder anschließt, bekommt keine passende Klasse. **Ältere Geräte mit Firmware „G.“** (Protokoll V3.05 von 2013) kennen keinen DTC und haben ihre Werte ab Register 0; für sie gibt es die Klasse „S-Serie (Firmware G.)“. Sie liest Status, PV1/PV2 (auch deren Energie heute und gesamt), Ausgangsleistung, Frequenz, Spannung und Strom des Netzes (eine Phase), Energie heute und gesamt, Temperatur sowie Fehler- und Warncode, mit einer Sekunde Pause zwischen den Anfragen. Geräte nach der späteren Fassung V3.14 melden außerdem eine Gerätekennung (DTC) in der alten Zählung: 210 etwa heißt zwei PV-Eingänge, einphasig, ohne Transformator. confluxius zeigt sie an, prüft sie aber nicht, weil ältere Geräte sie nicht kennen. Ein Gerät mit einer anderen Firmware bekommt bei dieser Klasse eine Warnung.
3. **Anschluss.** Drei Wege:
   - **RS485-Schnittstelle** (USB-Adapter an den RS485-Klemmen des Wechselrichters). Die Leitung ist 9600 Baud, 8N1.
   - **Netzwerk, „Modbus TCP“.** Ein Shine-WLAN- oder LAN-Dongle (Firmware 3.1.1.1 oder neuer, Port meist 502 oder 1502) oder ein RS485-Netzwerkadapter, der selbst Modbus TCP spricht.
   - **Netzwerk, „RTU über TCP“.** Ein RS485-Netzwerkadapter im transparenten Modus (EW11, HF2211 und ähnliche), der die Telegramme nur durchreicht. Adapter haben oft einen eigenen Port, etwa 8899.

   Hängt schon ein Gerät an diesem Adapter, benutzt das zweite die vorhandene Verbindung, wenn die Betriebsart dieselbe ist.
4. **Adresse** (Unit-ID): Sie heißt in der Anleitung des Wechselrichters „COM-Adresse“, ab Werk meist 1; der Assistent schlägt 1 vor. Auch über den USB-Anschluss fragt confluxius das Gerät unter dieser Adresse ab. Jedes Gerät am selben Bus braucht eine eigene.
5. **Test.** Das Gerät wird einmal abgefragt. Die Seite zeigt die gelesenen Werte und die Kennung (DTC, Firmware, Seriennummer). Passt der DTC nicht zur gewählten Klasse (MIC/MIN TL-X: 5200 oder 5201; MAX/MID/MAC TL3-X: 5000, 5001, 5003 oder 5500 bis 5502; SPH/MIX: 3501 bis 3504; MIN TL-XH: 5100; MOD TL3-X: 5002; MOD/MID TL3-XH: 5400 oder 5401; SPA: 3701, 3715, 3716 oder 3735; SPF/SPE Off-Grid: 3400 bis 3403, 20105 oder 64541; S-Serie (Firmware G.): Firmware beginnt mit „G.“), erscheint eine **Warnung**, die den Test nicht abbricht.
6. **Prüfung** (freiwillig, ungeprüftes Profil), **Name** und **Anlegen.**

Der Wechselrichter braucht zwischen zwei Anfragen mindestens 0,85 Sekunden; das Profil sorgt dafür. Der Takt ist deshalb mindestens 5 Sekunden (Vorgabe 10), damit ein Durchlauf hineinpasst und andere Geräte am selben Bus zum Zug kommen. Je Klasse liest confluxius etwa 25 bis 35 Werte (bei den dreiphasigen Klassen mit Spannung und Strom je Phase L1 bis L3); wie viele Anfragen das sind, zeigt die Tabelle oben. **Nachts** schläft das Gerät und antwortet nicht: Setzen Sie an der Instanz `availability: {offline_at_night: true, after_sunset_minutes: -30, before_sunrise_minutes: -30}` und in der Konfiguration einen Standort, dann wird das nicht als Fehler gezählt.

#### Leistungsgrenze

Bei den Klassen **MIC/MIN TL-X** und **S-Serie (Firmware G.)** liest confluxius einmal pro Minute (bei einem langsameren Takt mit diesem) die Leistungsgrenze des Wechselrichters (Register „Active P Rate“), in einer eigenen Anfrage außerhalb des normalen Durchlaufs, und zeigt sie als „Leistungsgrenze“ in Prozent der Nennleistung an. Ab Werk steht dort „nicht begrenzt“.

Sie können die Grenze über die **Ausgänge** des Geräts setzen, wenn die Steuerung eingeschaltet ist und Sie den Ausgang freigegeben haben, von Hand oder aus einer Automation:

- erlaubt sind 0 bis 100 % in ganzen Prozent; 100 % hebt die Begrenzung praktisch auf. Zurück auf „nicht begrenzt“ lässt sich die Grenze nicht setzen;
- **höchstens alle 5 Minuten** ein neuer Wert. Der Wechselrichter kann die Grenze dauerhaft speichern; ob er das tut, hängt von einer Einstellung im Gerät ab, die confluxius weder liest noch ändert. Zu häufiges Schreiben würde seinen Speicher abnutzen;
- steht im Gerät schon der gewünschte Wert, schreibt confluxius nichts und meldet „unverändert“.

Weitere Einstellungen des Wechselrichters (Blindleistung, Leistungsfaktor, Einspeisebegrenzung) beschreibt confluxius nicht.

**Die Leistung folgt mit Verzögerung.** „Bestätigt“ heißt, dass die neue Grenze im Wechselrichter steht, nicht, dass die Leistung schon gesunken ist. In Messungen an einem MIC 1000 und einem MIC 1500 stand der Wert nach wenigen Sekunden im Gerät, die Leistung erreichte die Grenze aber erst nach etwa zweieinhalb bis drei Minuten. Nach dem Aufheben stieg sie sofort wieder an und war nach gut einer halben Minute noch nicht ganz auf dem alten Stand. Andere Modelle können sich anders verhalten. Beurteilen Sie die Wirkung an der AC-Leistung, und lassen Sie eine Automation nicht schon nach Sekunden nachregeln.

**Die Leistungsgrenze fehlt beim Gerät?** Dann haben Sie es mit einer Version vor 0.6.0 eingerichtet, und seine [Profildatei](#profil-eines-geräts-anpassen) kennt sie noch nicht. Entfernen Sie das Gerät und richten Sie es mit derselben Kennung neu ein; der Verlauf setzt sich dann fort (siehe [Gerät entfernen](geraet-aendern-entfernen.md)).

**Eigenes Programm:** Eine Regelung außerhalb von confluxius kann die Grenze über die Programmierschnittstelle setzen, siehe [Befehle über die API](steuerung.md#befehle-über-die-api).

**Was geprüft ist:** Ein Anwender hat die Grenze mit confluxius an einem MIC 1000 und einem MIC 1500 gesetzt und wieder aufgehoben; beides wirkte. An der S-Serie ist das noch nicht ausprobiert. Ob die Grenze einen Neustart des Wechselrichters übersteht, ist ebenfalls nicht geprüft.

### Huawei-Wechselrichter (SUN2000)

Huawei-Wechselrichter werden über **Modbus** gelesen und **nie beschrieben**. Die Profile sind **ungeprüft**: Sie wurden an keinem Gerät ausprobiert. Vergleichen Sie nach dem Anlegen einige Werte mit der App von Huawei. Rückmeldungen sind besonders willkommen.

#### Welches Profil

| Typenschild | Profil | Grundlage |
| --- | --- | --- |
| SUN2000 oder SUN5000 mit **MAP0** | SUN2000 MAP0 (Hybrid) | Schnittstellenbeschreibung von Huawei für diese Reihe |
| SUN2000 **KTL-M1**, KTL-M0, KTL-L0 | SUN2000 M1 / M0 / L0 | Wechselrichterwerte nach Huawei; Zähler und Batterie siehe unten |

**Beim Profil M1 / M0 / L0 sind Zähler- und Batteriewerte nicht durch eine Herstellerunterlage für diese Reihe belegt.** Die Register stammen aus der Unterlage der Reihe MAP0 und aus einer öffentlichen Registerliste der Community.

Nicht genannt und darum nicht unterstützt sind unter anderem die Reihe **L1** und die großen Anlagen. Meldet das Gerät ein anderes Modell als das Profil, weist der Test darauf hin.

#### Anschließen und anlegen

- **Modbus TCP muss am Wechselrichter freigeschaltet sein.** Dafür braucht es den Installateurzugang.
- **Netzwerk:** Port 502. Greift schon ein anderes Programm auf den Wechselrichter zu, kann es zu Störungen kommen.
- **RS485:** mit einem USB-RS485-Adapter oder einem Netzwerk-Seriell-Wandler, meist 9600 Baud (8N1).

1. **Gerätetyp** „Huawei-Wechselrichter (SUN2000)“, dann das **Profil**.
2. **Anschluss** und **Adresse**: in der Regel **1**, vom Assistenten vorgeschlagen. Die Adresse 0, die Huawei für den direkten Netzwerkanschluss nennt, lässt confluxius nicht zu.
3. **Test**, **Name**, **Anlegen**.

#### Welche Werte es gibt

PV-Leistung und PV-Ertrag, AC-Leistung und Abgabe des Wechselrichters, Batterie (Leistung, geladen, entladen, Ladezustand, Status, Temperatur), Netzleistung, Netzbezug und Einspeisung, Temperatur, Modell. Den Hausverbrauch berechnet die Energiebilanz.

**Netzwerte gibt es nur mit dem Smart Power Sensor von Huawei.** Ohne Batterie oder Sensor bleiben die zugehörigen Werte leer. Meldet Ihr Wechselrichter ohne Sensor trotzdem eine Netzleistung von dauerhaft 0 W, nehmen Sie diesem Wert die Rolle, damit die Energiebilanz ihn nicht als echt verwendet.

#### Rollen in der Energiebilanz

PV, Batterie (positiv = Laden) und Netz (positiv = Bezug) geben ihre Rolle vor. Der Zähler zählt die Einspeisung positiv; confluxius dreht das Vorzeichen um. Dass der Zähler so zählt, stammt aus der Registerliste der Community, nicht aus der Unterlage von Huawei: **Prüfen Sie beim ersten Mal, ob das Vorzeichen stimmt.**

### Kostal-Geräte

Wechselrichter **PIKO IQ**, **PLENTICORE** und **PIKO CI** sowie der **KOSTAL Smart Energy Meter** (G1, G2) werden über **Modbus TCP** gelesen und **nie beschrieben**. Die Profile stammen allein aus den Unterlagen von Kostal und sind **ungeprüft**: Sie wurden an keinem Gerät ausprobiert. Vergleichen Sie nach dem Anlegen einige Werte mit der Weboberfläche des Geräts oder der App von Kostal. Rückmeldungen sind besonders willkommen.

#### Welches Profil

| Gerät | Profil | Port | Unit-ID |
| --- | --- | --- | --- |
| PIKO IQ, PLENTICORE, Byte-Reihenfolge „little-endian (CDAB)“ (ab Werk) | PIKO IQ / PLENTICORE | 1502 | 71 |
| PIKO IQ, PLENTICORE, Byte-Reihenfolge „big-endian (ABCD)“, auch „SunSpec“ | PIKO IQ / PLENTICORE (SunSpec-Reihenfolge) | 1502 | 71 |
| PIKO CI | PIKO CI | 1502 | 71 |
| Smart Energy Meter | KOSTAL Smart Energy Meter G1/G2 | 502 | 1 (angenommen) |

Wählen Sie das Profil nach dem **Typenschild**. Passt die Byte-Reihenfolge eines PIKO IQ oder PLENTICORE nicht zum Profil, warnt der Test im Assistenten und nennt das passende Profil. Ändern Sie die Einstellung später am Gerät, müssen Sie auch das Profil ändern. Beim PIKO CI ist eine Warnung bei falscher Wahl nicht zugesichert.

#### Vorbereiten

- **Wechselrichter:** Modbus TCP in der Weboberfläche einschalten.
- **Smart Energy Meter:** den Modbus-TCP-Slave in seiner Weboberfläche einschalten.
- Geben Sie beiden im Router eine feste IP-Adresse.

#### Anlegen

1. **Gerätetyp** „Kostal-Geräte“, dann das **Profil**.
2. **Anschluss.** IP-Adresse; den Port schlägt der Assistent passend zum Profil vor.
3. **Unit-ID**, ebenfalls vorgeschlagen.
4. **Test**, **Name**, **Anlegen**.

Wechselrichter und Zähler legen Sie als zwei Geräte an. Gelesen wird in der Vorgabe alle 10 Sekunden (mindestens 5).

Schreiben Sie die Konfiguration von Hand, nennen Sie beim Wechselrichter `port: 1502` in der Ressource; ohne Angabe gilt 502.

#### Welche Werte es gibt

| Gerät | Werte |
| --- | --- |
| PIKO IQ, PLENTICORE | Status, PV-Leistung und PV-Ertrag, AC-Leistung, Hausverbrauch, Batterie (Leistung, geladen, entladen, Ladezustand, Temperatur), Leistung am Zähler des Wechselrichters, Erträge (gesamt, heute, dieses Jahr), Firmware, Produktname |
| PIKO CI | Status, PV-Leistung, AC-Leistung, Hausverbrauch, Leistung am Zähler des Wechselrichters, Erträge, Firmware, Produktname |
| Smart Energy Meter | Netzleistung (positiv = Bezug), Netzbezug und Netzeinspeisung gesamt, Firmware (Versionen 1.0 bis 5.99), Produktname |

Eine Anlage ohne Batterie zeigt beim PIKO IQ und PLENTICORE die Batteriewerte trotzdem, mit 0 oder „nicht verfügbar“. Kennt eine ältere Firmware einen Wert nicht, fehlt dieser; die übrigen werden weiter gelesen. Der **Hausverbrauch** ist beim Wechselrichter die Summe mehrerer Register (aus PV, Netz und beim PLENTICORE aus der Batterie): Fehlt eines davon, fehlt auch er.

#### Rollen in der Energiebilanz

Die Wechselrichter geben Rollen für PV und Batterie vor, der Smart Energy Meter die Rollen für Netzleistung, Netzbezug und Netzeinspeisung. **Die Leistung am Zähler des Wechselrichters hat keine Rolle:** Ihr Vorzeichen hängt davon ab, ob dieser Zähler beim Hausverbrauch oder am Netzanschluss sitzt. Sitzt der Smart Energy Meter nicht am Hausanschluss, setzen Sie seine Rollen auf „Keine Rolle“.

#### Noch offen

Ohne Gerät nicht prüfbar waren: ob die Registeradressen genau wie in den Unterlagen gelten, das Vorzeichen der Batterieleistung, die Byte-Reihenfolge des PIKO CI (angenommen wie beim PLENTICORE ab Werk), ob beim PLENTICORE auch der Status der eingestellten Byte-Reihenfolge folgt (angenommen), wie der PIKO CI seinen Status ablegt (die Unterlage nennt eine 16-Bit-Zahl in zwei Registern; gelesen wird das erste) und die Unit-ID des Smart Energy Meters. Bleibt nur der Status „nicht verfügbar“, liegt es wahrscheinlich an einer dieser Annahmen. Zeigt ein Gerät offensichtlich unsinnige Werte, prüfen Sie zuerst das Profil: Eine vertauschte Byte-Reihenfolge ergibt nicht immer „nicht verfügbar“, manchmal auch falsche, scheinbar mögliche Zahlen. Das trifft auch die **Energiebilanz**: Unmöglich große Zählerstände werden verworfen, ein fälschlich winziger aber nicht, und nach der Rückkehr zum richtigen Profil kann der ganze Zählerstand einmal als neuer Ertrag gezählt werden.

### MPP Solar / Voltronic (PI30)

Wechselrichter von **MPP Solar** und **Voltronic** mit dem Protokoll **PI30** (Axpert KS/MKS/MAX, PIP-GK/MK, HS/MS/MSX und baugleiche Geräte anderer Marken) liest confluxius über die serielle Schnittstelle: Netz, Ausgang, Batterie, Solarfeld, Betriebsart, Warnungen, Nennwerte und den Ertragszähler. Es wird **nur gelesen**, confluxius schreibt nie in das Gerät. Die Profile stammen allein aus den Protokolldokumenten des Herstellers und sind **ungeprüft**: Der Assistent verlangt nach dem Test den Vergleich eines Werts mit dem Gerät (siehe „Geräte mit einem ungeprüften Profil“).

1. **Gerätetyp** „MPP Solar / Voltronic (PI30)“, dann das **Profil**: **PI30** für fast alle Geräte; **PI30 Revo** nur, wenn der Hersteller „Revo“ nennt (Sorotec Revo und baugleiche). Im Zweifel nehmen Sie PI30.
2. **Anschluss:** entweder **seriell** (RS232-Buchse des Wechselrichters, RJ45 oder DB9, am Rechner, bei Bedarf über einen USB-Seriell-Wandler) oder **im Netzwerk** über einen seriellen Netzwerkadapter im Modus „Seriell über TCP“. Die Leitung ist fest **2400 Baud**, 8 Datenbits, keine Parität, 1 Stoppbit. Ein Wechselrichter je Schnittstelle.
3. **Test:** confluxius fragt Protokoll, Seriennummer und Firmware ab und zeigt sie an. Meldet das Gerät ein anderes Protokoll als PI30 (zum Beispiel PI16), warnt der Test.
4. **Name** wie bei den anderen Geräten.

**Noch nicht unterstützt:**

- Das **USB-Kabel mit HID-Schnittstelle**, das manche Geräte mitbringen, ist noch nicht unterstützt. Nutzen Sie die serielle Schnittstelle (RS232) oder einen Adapter.
- **Parallelbetrieb:** Mehrere parallel geschaltete Wechselrichter werden nicht unterstützt.

**Was Sie wissen sollten:**

- Antwortet das Gerät auf eine Abfrage mit `NAK` (es kennt den Befehl nicht), bleiben genau die Werte dieser Abfrage leer; die übrigen Werte werden weiter gelesen. Das betrifft zum Beispiel den zweiten Solareingang und den PV-Gesamtertrag, die nicht jedes Modell hat.
- **Störung aktiv** zählt nur die Fehlerbits, in denen sich alle PI30-Dokumente einig sind. Die einzelnen Warnungen (Netzausfall, Übertemperatur, Lüfter blockiert, Batterie hoch oder niedrig, Überlast) stehen als eigene Werte da und lösen „Störung aktiv“ nicht aus. Das Profil „PI30 Revo“ kennt diese Abfrage nicht und hat deshalb keine „Störung aktiv“.
- Das Revo meldet nur eine **Batterie-Ladeleistung**, keine Entladung. Deshalb geht es nicht als Batterieleistung in die Energiebilanz ein. Beim Profil PI30 ist die Batterieleistung vorzeichenbehaftet (Laden positiv).
- Der **PV-Gesamtertrag** wird nur alle fünf Minuten gelesen, die Nennwerte stündlich; die übrigen Werte im eingestellten Takt.
- Antwortet das Gerät auf die Firmware-Abfrage mit einem Leerzeichen (`VERFW: 00123.01`), zeigt der Verbindungstest die Firmware als unbekannt an; das ist harmlos.

### Schüco-Wechselrichter

1. **Gerätetyp** „Schüco-Wechselrichter“.
2. **Anschluss.** Der RS485-Adapter, oder im Netzwerk ein serieller Netzwerkadapter am RS485-Bus („RS485 über Netzwerk“; dort 9600 Baud, 8 Datenbits, keine Parität, 1 Stoppbit einstellen). Hängt schon ein Wechselrichter an diesem Bus, steht dort „Schüco-Bus …: wird mitbenutzt“ mit dem Namen der Verbindung: Der zweite und jeder weitere Wechselrichter benutzt die vorhandene Ressource, es entsteht kein zweiter Eintrag. Die Übertragungseinstellungen (9600 8N1) kommen aus dem Geräteprofil.
3. **Adresse.** Jeder Wechselrichter hat eine eigene Busadresse (am Gerät oder in der Anleitung). „Bus abfragen“ fragt die Adressen 1 bis 8 nacheinander ab. **Dabei wird auf dem Bus gesendet**; die Seite warnt davor, und es passiert nur auf Ihren Klick. Nachts schweigen die Wechselrichter, dann bleibt die Eingabe von Hand. Hängt schon ein anderes Gerät an derselben Verbindung, nennt der Assistent jede Adresse, die es belegt, und geht dort nicht weiter: Zwei Geräte unter einer Adresse würden dasselbe Gerät doppelt lesen. Auch beim Ändern der Adresse in der Geräteliste lehnt confluxius eine belegte ab.
4. **Test.** Das Gerät wird einmal abgefragt, auf einer Wegwerf-Konfiguration (siehe „Was der Test berührt“). Die Seite zeigt Modell, Firmware, Seriennummer (soweit das Gerät sie liefert), das passende Profil und die gelesenen Werte. Antwortet das Gerät nicht, kann man es mit **„Trotzdem anlegen“** anlegen: Nachts ist das normal, confluxius sucht das Gerät am Tag wieder. Benutzt schon ein laufendes Gerät den Anschluss, fragt der Test über dessen Verbindung: Die Anfragen kommen nacheinander mit denen des laufenden Geräts, und was der Test erlebt (etwa eine falsche Adresse), zählt nicht gegen das laufende Gerät. Misslingt der Test dort, bietet der Assistent „Trotzdem anlegen“ auch bei einem ungeprüften Profil an: Die Verbindung funktioniert ja, also schweigt das Gerät selbst (etwa nachts) oder die Adresse stimmt nicht. Das Profil prüfen Sie dann später in der Geräteliste.
5. **Name und Rollen.** Die Erzeugung (PV) ist schon vom Profil vorgegeben.
6. **Zusammenfassung** und **Gerät anlegen.**

### SMA-Wechselrichter

SMA-Geräte werden über Modbus TCP (Netzwerk) gelesen, **nie beschrieben**. Die Profile stammen allein aus den Registerlisten von SMA und sind **ungeprüft**: Kein Profil wurde bisher an einem Gerät ausprobiert. Nach dem Test fragt der Assistent, ob Display, Weboberfläche oder App des Geräts ungefähr dieselben Werte zeigen; die Prüfung ist freiwillig (siehe „Geräte mit einem ungeprüften Profil“). Rückmeldungen dazu sind besonders willkommen.

#### Unterstützte Geräte

| Profil im Assistenten | Geräte | Liste gilt ab Firmware |
| --- | --- | --- |
| Sunny Boy 3.0–6.0 (SB-1AV-41) | SB3.0-1AV-41, SB3.6-1AV-41, SB4.0-1AV-41, SB5.0-1AV-41, SB6.0-1AV-41 | 4.01.15.R |
| Sunny Tripower Smart Energy 5.0–10.0 | STP5.0-3SE-40, STP6.0-3SE-40, STP8.0-3SE-40, STP10.0-3SE-40 | 3.01.09.R |
| Sunny Boy Storage 3.7–6.0 | SBS3.7-10, SBS5.0-10, SBS6.0-10 (auch US) | 3.12.33.R |
| Sunny Island 4.4M / 6.0H / 8.0H | SI4.4M, SI6.0H, SI8.0H (-12 und -13) | 3.40.03.R |
| Sunny Island X 30 / 50 | SI30-20, SI50-20 (auch US) | 3.04.80.R |
| Sunny Tripower Storage X 30 / 50 | STPS30-20, STPS50-20 (auch US) | 3.02.33.R |

**Nicht unterstützt** sind unter anderem der klassische Sunny Tripower (5000TL-20 bis 12000TL-20) und der Sunny Tripower X ohne Speicher (STP 12 bis 50), weil dafür keine Modbus-Registerliste vorliegt, sowie Sunny Tripower 60 und Sunny Highpower (nur SunSpec). Bei älterer Firmware können Werte fehlen; confluxius prüft die Firmware nicht.

#### Vorbereiten: Modbus TCP einschalten

Ab Werk ist die Modbus-Schnittstelle am SMA-Gerät ausgeschaltet. Melden Sie sich an der Weboberfläche des Geräts an (dafür ist in der Regel der **Installateur**-Zugang nötig) und schalten Sie bei den Geräteparametern unter der externen Kommunikation den **Modbus-TCP-Server** ein (Port 502). Die Namen der Menüs unterscheiden sich je nach Gerät; maßgeblich ist die Anleitung Ihres Geräts. Geben Sie dem Gerät im Router eine feste IP-Adresse.

Die RS485-Schnittstelle dieser Geräte spricht kein Modbus und wird nicht unterstützt.

#### Anlegen

1. **Gerätetyp** „SMA-Wechselrichter“.
2. **Geräteklasse** nach dem Typenschild (Tabelle oben).
3. **Anschluss.** IP-Adresse des Geräts, Port 502.
4. **Adresse** (Unit-ID). Der Assistent schlägt **3** vor, die Werkseinstellung von SMA.
5. **Test.** confluxius liest den Gerätetyp und **warnt**, wenn er nicht zur gewählten Klasse passt, und schlägt die passende vor. Ein Test dauert einige Sekunden, weil zwischen den Anfragen eine Pause liegt.
6. **Prüfung** (freiwillig, ungeprüftes Profil), **Name und Rollen**, **Anlegen**.

Abgefragt wird alle **30 Sekunden** (einstellbar, mindestens 20). Ein Durchlauf besteht aus etwa zehn bis dreizehn Anfragen und dauert gut zehn Sekunden. confluxius liest höchstens fünf Werte je Anfrage und wartet zwischen zwei Anfragen eine Sekunde. Geben Sie einzelnen Werten einen eigenen Takt, kann eine Anfrage auch mehr Werte tragen.

#### Abstand zwischen den Anfragen

Damit das Gerät stabil arbeitet, nennt SMA höchstens fünf Werte je Datenübertragung und einen Mindestabstand zwischen den Übertragungen: **1 Sekunde** für Sunny Island X und Sunny Tripower Storage X, aber **10 Sekunden** für Sunny Boy, Sunny Tripower Smart Energy, Sunny Boy Storage und Sunny Island. **Bei diesen vier Familien weicht confluxius davon ab** und liest ebenfalls im Abstand von einer Sekunde, weil ein Durchlauf sonst rund zwei Minuten dauert. Ob die Geräte das vertragen, ist an keinem Gerät geprüft.

Antwortet Ihr Gerät unzuverlässig, reagiert seine Weboberfläche träge oder stören sich andere Programme, die dasselbe Gerät lesen, halten Sie SMAs Abstand ein. Das geht in der YAML-Datei, mit einem passend längeren Takt:

```yaml
integrations:
  - id: dach
    plugin: sma
    profile: tripower_se
    variant: modbus
    connection: {resource: sma_dach, address: 3, min_pause_seconds: 10}
    settings: {interval_seconds: 180}
```

Der Verbindungstest im Assistenten liest immer im Abstand von einer Sekunde.

#### Welche Werte es gibt

Alle Profile: Status (ok, warning, fault, off), AC-Leistung, Spannung, Strom und Leistung je Phase, Netzfrequenz, Gesamtertrag.

| Zusätzlich | Sunny Boy | STP Smart Energy | Sunny Boy Storage | Sunny Island | Sunny Island X | STP Storage X |
| --- | --- | --- | --- | --- | --- | --- |
| Phasen | nur L1 | L1 bis L3 | nur L1 | L1 bis L3 | L1 bis L3 | L1 bis L3 |
| Tagesertrag | ja | ja | ja | – | ja | – |
| Temperatur innen | ja | ja | ja | – | ja | ja |
| PV-Eingänge 1 und 2 | ja | ja, dazu die Summe | – | – | – | – |
| Akku (Ladezustand, Spannung, Strom, Temperatur, Leistung, Energie) | – | ja | ja | ja | ja | ja |
| Netzbezug und Einspeisung | ja | ja | ja | ja | ja | – |

Beim Sunny Island zeigen L2 und L3 nur in einem dreiphasigen Verbund Werte.

**Kein Wert** heißt: Das Gerät meldet selbst, dass es nichts hat. Das ist normal für Netzbezug und Einspeisung ohne SMA-Energiezähler, für nicht vorhandene Phasen und bei PV-Wechselrichtern nachts für viele Messwerte. Die PV-Leistung des STP Smart Energy ist die Summe beider Eingänge. Fehlt einer, wird keine neue Summe gebildet: Es bleibt der letzte Wert stehen, als nicht aktuell markiert (ohne früheren Wert bleibt das Feld leer). Die Bilanz rechnet ihn nicht mit: Solange er fehlt, zeigt die Momentanbilanz keine PV-Erzeugung und auch keinen daraus berechneten Hausverbrauch.

Ungeprüft sind insbesondere die Richtung (das Vorzeichen) von AC-Leistung und Akkustrom bei den Batterie-Wechselrichtern und das Verhalten nachts. Vergleichen Sie diese Werte mit der App des Geräts.

#### Rollen in der Energiebilanz

confluxius vergibt von selbst:

- **Erzeugung (PV):** beim Sunny Boy AC-Leistung und Gesamtertrag, beim STP Smart Energy die PV-Leistung (Summe der Eingänge; seine AC-Leistung enthält den Akku).
- **Akku laden und entladen:** Leistung und Energie bei allen Geräten mit Akku.

**Netzbezug und Einspeisung bekommen keine Rolle.** Diese Werte stammen vom SMA-Energiezähler der Anlage, und jedes SMA-Gerät meldet denselben Zähler; bei zwei Geräten würde die Bilanz doppelt zählen. Wollen Sie die Werte nutzen und haben Sie keinen anderen Zähler mit diesen Rollen in confluxius, geben Sie sie **genau einem** Gerät:

- beim Anlegen im Schritt **Name und Rollen**, oder
- später in der Geräteliste unter **Werte bearbeiten** → Spalte „Rolle in der Energiebilanz“:
  „Netzbezug“ auf „Netzbezug“ und „Netzbezug gesamt“, „Netzeinspeisung“ auf „Netzeinspeisung“ und „Netzeinspeisung gesamt“.

Wer das Gerät in der YAML-Datei einträgt, schreibt dort:

```yaml
integrations:
  - id: dach
    plugin: sma
    profile: tripower_se
    variant: modbus
    connection: {resource: sma_dach, address: 3}
    entities:
      grid_import_power: {role: grid_import}
      grid_export_power: {role: grid_export}
      grid_import_energy: {role: grid_import}
      grid_export_energy: {role: grid_export}
```

### SolarEdge-Wechselrichter

SolarEdge-Wechselrichter werden über **Modbus** (SunSpec) gelesen und **nie beschrieben**. Die Profile sind **ungeprüft**: Sie wurden an keinem Gerät ausprobiert. Vergleichen Sie nach dem Anlegen einige Werte mit der App von SolarEdge. Rückmeldungen sind besonders willkommen.

#### Welches Profil

| Anlage | Profil | Werte |
| --- | --- | --- |
| **ohne** Batterie am Wechselrichter | SolarEdge SE (ohne Batterie) | PV, Wechselrichter, Netz |
| **mit** Batterie am Wechselrichter | SolarEdge SE (mit Batterie) | PV (berechnet), Batterie, Wechselrichter, Netz |

Gedacht sind die Profile für Wechselrichter bis etwa 33 kW. Große Anlagen mit mehreren Leistungsteilen werden nicht unterstützt.

#### Batterie und PV-Leistung

Gelesen werden Leistung, Ladezustand, geladene und entladene Energie, Temperatur und Status **einer** Batterie.

Der Wechselrichter misst PV und Batterie zusammen. confluxius rechnet deshalb **PV-Leistung = DC-Leistung des Wechselrichters + Batterieleistung** (Laden positiv). Der Hausverbrauch in der Energiebilanz fällt dadurch um die Verluste des Wechselrichters etwas höher aus. **Bei zwei Batterien stimmt die PV-Leistung nicht.**

Wie die Zahlen der Batterie abgelegt sind und dass positive Leistung Laden bedeutet, stammt aus anderen quelloffenen Programmen, nicht aus der Unterlage von SolarEdge. **Prüfen Sie beim ersten Mal, ob Ladezustand und Richtung stimmen.**

#### Anschließen und anlegen

- **Modbus TCP ist ab Werk ausgeschaltet.** Schalten Sie es in SolarEdge Go oder am Display ein.
- **Netzwerk:** nur über Kabel, nicht über WLAN. Port **1502**.
- **Nur eine Verbindung:** Liest schon ein anderes Programm mit (zum Beispiel eine Wallbox oder eine andere Steuerung), kommt confluxius nicht dazu.
- **RS485:** ab Werk 115200 Baud (8N1), Protokoll SunSpec.

1. **Gerätetyp** „SolarEdge-Wechselrichter“, dann das **Profil**.
2. **Anschluss** und **Adresse**: in der Regel **1**, vom Assistenten vorgeschlagen.
3. **Test**, **Name**, **Anlegen**.

#### Netz und Zähler

Netzwerte gibt es nur mit einem Stromzähler am Wechselrichter. Gelesen wird der **erste** Zähler. **Er muss Bezug und Einspeisung messen.** Misst er nur die Erzeugung oder den Verbrauch, nehmen Sie den Netzwerten die Rolle; welcher Art er ist, zeigt der Wert „Art des Zählers“.

Der Zähler zählt die Einspeisung positiv; confluxius dreht das Vorzeichen um (positiv = Bezug). Diese Richtung stammt aus anderen quelloffenen Programmen, nicht aus der Unterlage von SolarEdge: **Prüfen Sie beim ersten Mal, ob das Vorzeichen stimmt.**

### Sungrow-Hybridwechselrichter

Sungrow-Hybridwechselrichter werden über **Modbus** gelesen und **nie beschrieben**. Das Profil stammt allein aus der Protokollbeschreibung von Sungrow und ist **ungeprüft**: Es wurde an keinem Gerät ausprobiert. Vergleichen Sie nach dem Anlegen einige Werte mit dem Display oder der App von Sungrow. Rückmeldungen sind besonders willkommen.

#### Welche Geräte

Unterstützt sind die Hybridwechselrichter für Häuser der Reihe **SH**: RS, RT, T, RL, TA und SA. Nicht unterstützt sind die Gewerbemodelle SH50CX bis SH125CX, die MG-Reihe und Wechselrichter ohne Speicheranschluss (SG-Reihe). Meldet das Gerät ein anderes Modell, weist der Test darauf hin.

#### Anschließen und anlegen

- **Netzwerk:** der LAN-Anschluss des Wechselrichters oder der Stick **WiNet-S**, Port 502. Über den iHomeManager geht es nicht.
- **RS485:** mit einem USB-RS485-Adapter oder einem Netzwerk-Seriell-Wandler, ab Werk 9600 Baud (8N1).

1. **Gerätetyp** „Sungrow-Hybridwechselrichter“.
2. **Anschluss** und **Adresse**. Der Assistent schlägt die Werkseinstellung **1** vor.
3. **Test**, **Name**, **Anlegen**.

Die Werte kommen alle 30 Sekunden, denn zwischen zwei Anfragen an das Gerät liegt eine Sekunde Pause.

#### Welche Werte es gibt

PV-Leistung und PV-Ertrag, AC-Leistung und Abgabe des Wechselrichters, Batterie (Leistung, geladen, entladen, Ladezustand, Gesundheit, Temperatur), Netzleistung, Netzbezug und Einspeisung, Hausverbrauch, Status, Temperatur, Modell.

**Netz- und Verbrauchswerte gibt es nur mit einem Smart Meter, der direkt am Wechselrichter angeschlossen ist.**

#### Rollen in der Energiebilanz

PV, Batterie, Netz (positiv = Bezug) und Hausverbrauch geben ihre Rolle vor. Die Batterieleistung (positiv = Laden) bekommt ihre Richtung aus dem Energiefluss, den der Wechselrichter meldet.

#### Noch offen

Ohne Gerät nicht prüfbar waren: ob alle Reihen jedes dieser Register kennen und ob der Stick WiNet-S dieselben Werte liefert wie der LAN-Anschluss. Beides hängt auch von der Firmware ab. Bleiben einzelne Werte „nicht verfügbar“, liegt es wahrscheinlich daran.

### Victron (GX)

Victron-Systeme werden über ein **GX-Gerät** (Cerbo GX, Venus GX, Color Control GX) per **Modbus TCP** gelesen und **nie beschrieben**. Die Profile stammen aus Victrons Registerliste („CCGX Modbus-TCP register list“ 3.81) und sind **an einem Gerät geprüft**: Ein Anwender hat alle drei im Dezember 2026 mit confluxius 0.6.0 unverändert an seinem Cerbo GX gelesen und mit der Anzeige verglichen (Gesamtsystem, MPPT-Laderegler, Batteriewächter). Vergleichen Sie trotzdem nach dem Anlegen einige Werte mit der Remote Console oder dem VRM-Portal.

#### Ein Gerät je Dienst

Der GX ist das Tor zu den Victron-Geräten dahinter. Jeder **Dienst** des GX antwortet unter einer eigenen **Unit-ID** und wird in confluxius ein eigenes Gerät; alle teilen sich die eine Verbindung zum GX:

| Profil | Was es liest | Unit-ID |
| --- | --- | --- |
| Gesamtsystem | Batterie (Spannung, Strom, Leistung, Ladezustand, Zustand, entnommene Ladung, Restlaufzeit), Netz L1–L3, Verbrauch L1–L3, PV-Leistung (DC), Seriennummer (MAC des GX) | 100, schlägt der Assistent vor |
| MPPT-Laderegler | Batteriespannung, Ladestrom, Ladephase, PV-Spannung, PV-Strom, PV-Leistung, Ertrag heute, Fehlercode | vom GX vergeben, je Regler eine |
| Batteriewächter (SmartShunt, BMV) | Spannung, Strom, Temperatur (ohne Fühler 0 °C), entnommene Ladung, Ladezustand, Restlaufzeit | vom GX vergeben |

Auch eine Batterie mit eigenem BMS am CAN-Bus des GX (etwa Pylontech) erscheint als Batterie-Dienst und lässt sich mit dem Profil „Batteriewächter“ lesen. Restlaufzeit und entnommene Ladung liefert sie meist nicht; diese Werte bleiben dann leer.

#### Anschließen und anlegen

1. Schalten Sie am GX unter **Einstellungen → Integrationen → Modbus TCP Server** den Server ein (bei älterer Firmware: **Einstellungen → Dienste → Modbus TCP**). Port 502.
2. Lesen Sie dort unter **Verfügbare Dienste** die Unit-ID jedes Ladereglers und des Batteriewächters ab. Seit Venus 2.60 vergibt der GX diese Nummern selbst; sie stehen nirgends sonst.
3. Legen Sie je Dienst ein Gerät an: **Gerätetyp** „Victron (GX)“, das **Profil**, die **Verbindung** (Netzadresse des GX) und die **Unit-ID**, dann **Test**, **Name**, **Anlegen**. Ab dem zweiten Gerät tragen Sie dieselbe Adresse ein: Der Assistent erkennt die bestehende Verbindung zum GX, das Gerät nutzt sie mit, und der Test fragt über sie. Eine falsche Unit-ID zeigt der Test, ohne die laufenden Geräte zu stören.

#### Was gelesen wird

confluxius fragt nur Register ab, für die Victron einen Wert nennt, und überbrückt keine Lücken. Werte, die nicht jedes Gerät hat (Temperatur, Restlaufzeit), fragt es einzeln ab. Fehlt einem Gerät ein Wert, bleibt dieser „nicht verfügbar“, die übrigen kommen trotzdem.

Die **Restlaufzeit** steht in Stunden. Während die Batterie lädt oder ruht (Strom 0 A), meldet der GX keine Restlaufzeit; der Wert ist dann „nicht verfügbar“. Die **entnommene Ladung** ist wie in VictronConnect negativ: −134,2 Ah heißt, seit der letzten Vollladung wurden 134,2 Ah entnommen. Die **Temperatur** des Batteriewächters gibt es nur mit einem Temperaturfühler. Ohne Fühler meldet der GX nicht „kein Wert“, sondern 0 °C (an einem SmartShunt ohne Fühler so beobachtet); confluxius kann das nicht von echten 0 °C unterscheiden und zeigt 0 °C. In der Geräteliste steht die Temperatur ab Werk nicht unter den angezeigten Werten (siehe [Angezeigte Werte ändern](geraet-aendern-entfernen.md#angezeigte-werte-ändern)); bei Exporten wählen Sie sie ohne Fühler am besten ab. Die **PV-Leistung** des Ladereglers kommt aus dem 32-Bit-Register und reicht damit auch für große Regler über 6,5 kW.

#### Noch offen

Nicht dabei sind der MultiPlus und andere Wechselrichter (`vebus`), Generator, Tanks und das Schreiben (etwa ESS-Sollwerte). Geprüft sind an einem Cerbo GX das Gesamtsystem, ein MPPT-Laderegler und ein Batteriewächter; ob jeder GX alle Werte so liefert, wie die Liste sie beschreibt, ist offen.

## Stromzähler und Messmodule

### Stromzähler

**Dieses Plugin liest nur einen Infrarot-Lesekopf, der per USB (seriell) am Gerät steckt.** Es hört dem Zähler über die serielle Schnittstelle zu. Leseköpfe mit WLAN (zum Beispiel der Hichi-Lesekopf oder der WattWächter, die meist Tasmota-Firmware tragen) gehören **nicht** dazu: Sie sind keine serielle Schnittstelle, sondern Geräte im Netzwerk, die ihre Werte selbst entschlüsseln. Das Plugin Tasmota liest von solchen Geräten nur Temperatur, Luftfeuchte, Luftdruck und den Energiemesser einer Steckdose, **nicht** die Zählerwerte eines Lesekopfs (Bezug, Einspeisung, Leistung): Ein Lesekopf mit WLAN wird von confluxius **noch nicht** unterstützt.

**Am Gerät erprobt** (im Dauerbetrieb, SML über USB-Lesekopf, 9600 8N1):

- **Landis+Gyr** (eHZ): Bezug gesamt (1.8.0), Einspeisung gesamt (2.8.0) und Zählerkennung. Die Momentanleistung sendet der Zähler erst nach Eingabe der PIN am Zähler.
- **Iskraemeco** (Iskra): zusätzlich Wirkleistung gesamt und je Phase, Spannung und Strom je Phase, Netzfrequenz und Phasenwinkel.

Andere Zähler mit SML oder D0 erkennt der Assistent ebenso; welche Werte erscheinen, hängt davon ab, was der Zähler sendet.

1. **Gerätetyp** „Stromzähler (eHZ)“.
2. **Anschluss.** Die Liste zeigt die seriellen Schnittstellen des Geräts. Belegte Anschlüsse sind ausgegraut und nennen, wer sie benutzt (eine Ressource der Plattform oder ein anderes Programm). „Liste aktualisieren“ liest neu, zum Beispiel nach dem Einstecken des Lesekopfes. Jeder USB-Adapter nennt seine USB-Buchse (zum Beispiel „USB-Buchse 1.2“); haben Sie einem Anschluss einen eigenen Namen gegeben, steht er fett als Überschrift dieses Anschlusses (siehe [Serielle Anschlüsse benennen](#serielle-anschlüsse-benennen-linux)).
3. **Erkennen.** confluxius hört auf der Schnittstelle nur zu und probiert gängige Einstellungen durch (Baudrate, Format). Das kann bis zu einer Minute dauern. Es wird **nichts gesendet**. Bei Erfolg zeigt die Seite Format (SML oder D0), Übertragung (zum Beispiel `9600 8N1`), Zählerkennung, Hersteller und die gefundenen Werte. Kommt kein Telegramm, nennt die Seite die üblichen Ursachen (Lesekopf sitzt falsch, Kabel, PIN am Zähler, Schnittstelle belegt) und bietet „Noch einmal versuchen“.
4. **Name und Rollen.** Der Name erscheint in der Geräteliste; aus ihm entsteht die Kennung in der Konfiguration (`Netzübergabe` → `netzuebergabe`, bei Doppelung mit angehängtem Zähler `_2`). Die Rollen (Netzbezug, Netzeinspeisung) sind vorgeschlagen und änderbar; „Keine Rolle“ ist möglich. Der Vorschlag passt für den Hauszähler; welche Rolle ein Zähler für Wärmepumpe, Wallbox oder Solaranlage braucht, steht unter [Energie](oberflaeche.md#auswertung).
5. **Zusammenfassung** und **Gerät anlegen.** Danach zeigt die Geräteliste „… wurde angelegt: läuft“.

### Carlo-Gavazzi-Zähler (EM24 Ethernet)

Der dreiphasige Energiezähler **Carlo Gavazzi EM24 Ethernet** (Bestellnummern EM24DIN…E1…) wird über **Modbus TCP** an seiner eigenen Netzwerkbuchse gelesen und **nie beschrieben**: Tarif, Wandlerverhältnisse, Netzwerkeinstellungen und Zählerstände bleiben unangetastet. Das Profil stammt aus der Protokollbeschreibung des Herstellers und ist **an einem Gerät geprüft**: Ein Anwender hat es im Dezember 2026 mit confluxius 0.5.0 unverändert an seinem EM24 gelesen und mit dem Zähler verglichen.

1. **Gerätetyp** „Carlo-Gavazzi-Zähler“. Es gibt ein Profil, der Test erkennt das Modell an der Kennung des Zählers.
2. **Anschluss.** IP-Adresse des Zählers und Port, ab Werk **502**.
3. **Adresse** (Unit ID). Der Assistent schlägt 1 vor.
4. **Test**, **Name** und **Anlegen.** Vergleichen Sie trotzdem einmal Bezug, Einspeisung und Gesamtleistung mit dem Display.

#### Welche Werte es gibt

| Wert | Bedeutung |
| --- | --- |
| Spannung L1, L2, L3 und zwischen den Phasen | in V |
| Strom L1, L2, L3 | in A |
| Wirk-, Schein- und Blindleistung je Phase und gesamt | in W, VA, var; Wirkleistung bei Bezug positiv, bei Einspeisung negativ |
| Leistungsfaktor je Phase und gesamt | −1 bis 1, negativ bei kapazitiver Last |
| Netzfrequenz | in Hz |
| Energie Bezug gesamt und je Phase, Energie Einspeisung gesamt | in kWh, steigende Zähler |

Mit Strom- oder Spannungswandlern meldet der Zähler die Werte auf der Primärseite. Tarif-, Teil- und Mittelwertzähler, Phasenfolge und Betriebsstunden liest confluxius nicht. Der EM24 mit RS485 statt Netzwerkbuchse wird noch nicht unterstützt.

Der Assistent vergibt **keine Rolle**: Ob der Zähler am Netzanschluss, an der PV-Anlage oder an einem Verbraucher sitzt, wissen nur Sie. Vergeben Sie die Rolle nach dem Einrichten in der Geräteliste unter **Werte bearbeiten** → Spalte „Rolle in der Energiebilanz“.

### Eastron-SDM-Zähler

Die Energiezähler der Reihe Eastron SDM werden über Modbus gelesen, nie beschrieben (auch das Relais des SDM320C wird nicht geschaltet). Die Profile stammen aus den Herstellerunterlagen. Der **SDM630** ist **an einem Gerät geprüft**: Ein Anwender hat ihn im Dezember 2026 mit dem unveränderten Profil gelesen und die Wirkleistung verglichen. Die anderen Modelle sind **ungeprüft**: Vergleichen Sie dort die Werte nach dem Test mit dem Display des Zählers (siehe „Geräte mit einem ungeprüften Profil“).

1. **Gerätetyp** „Eastron-Zähler (SDM)“.
2. **Modell.** Steht auf dem Gehäuse:

   | Modell | Phasen | Baudrate ab Werk | Anfragen je Durchlauf |
   | --- | --- | --- | --- |
   | SDM120 | einphasig | 2400 | 8 |
   | SDM220 | einphasig | 9600 | 8 |
   | SDM230 | einphasig | 2400 | 8 |
   | SDM320C | einphasig, mit Relais | 9600 | 8 |
   | SDM630 | dreiphasig (auch einphasig angeschlossen) | 9600 | 9 |

   Der Prepaid-Zähler **SDM320Y** wird nicht unterstützt. Gelesen werden Spannung, Strom, Wirk-, Schein- und Blindleistung, Leistungsfaktor, Frequenz und die Energie (Bezug, Einspeisung, gesamt); beim SDM630 je Phase und gesamt, dazu die Spannungen zwischen den Phasen, die Summe der Ströme und der Neutralleiterstrom.
3. **Anschluss.** Ein RS485-Adapter an den Klemmen A und B des Zählers, oder ein Netzwerkadapter im Modus „Modbus TCP“ oder „RTU über TCP“ (wie beim Growatt-Wechselrichter).
4. **Adresse** (Unit-ID), ab Werk 1; der Assistent schlägt sie vor. Baudrate, Parität und Adresse stellt man im Setup-Menü des Zählers ein; dort steht auch, was gerade gilt. Die Vorgaben des Assistenten sind die Werkseinstellungen (8 Datenbits, keine Parität, 1 Stoppbit). Steht am Zähler etwas anderes, zum Beispiel 19200 statt 9600 Baud, tragen Sie es im Schritt „Anschluss“ ein. Meldet der Test „Das Gerät antwortet nicht“, vergleichen Sie zuerst diese Werte. **Mehrere Zähler an einem Bus** brauchen dieselbe Baudrate und Parität und jeder eine eigene Adresse. Bei 2400 Baud dauert ein Durchlauf je Zähler ein bis zwei Sekunden; bei mehreren Zählern am Bus lohnt eine höhere Baudrate oder ein längerer Takt.
5. **Test.** Beim SDM120 vergleicht confluxius das Zählerkennzeichen und **warnt**, wenn ein anderes Modell antwortet. Die anderen Modelle lassen sich so nicht erkennen: Wählen Sie das Modell sorgfältig.
6. **Prüfung** (freiwillig, nur bei ungeprüftem Profil), **Name** und **Anlegen.** Vergleichen Sie die gezeigten Werte wirklich mit dem Display. Zeigt die Frequenz keinen gültigen Wert und stehen Spannung oder Strom auf (fast) 0, sendet der Zähler die beiden Register eines Werts vermutlich in umgekehrter Reihenfolge („Register Order“, nur über Modbus umstellbar); dann passt das Profil nicht, antworten Sie „Nein, stimmt nicht“.

**Rollen** vergibt der Assistent hier nicht, denn nur Sie wissen, wo der Zähler sitzt. Vergeben Sie sie nach dem Einrichten in der Geräteliste unter **Werte bearbeiten** → Spalte „Rolle in der Energiebilanz“:

- **Netzanschluss:** der Wirkleistung die Rolle „Netzleistung (Bezug positiv)“, oder den Energien „Netzbezug“ und „Netzeinspeisung“.
- **PV-Anlage:** die Rolle „Erzeugung (PV)“ auf die Energie, die bei Erzeugung wächst: bei üblichem Anschluss (positiv heißt Bezug) ist das **„Energie Einspeisung“**, bei andersherum angeschlossenem Zähler „Energie Bezug“. Nicht auf die Wirkleistung legen, solange sie beim Erzeugen negativ ist: Die Bilanz zählt bei dieser Rolle nur positive Leistung, es käme 0 heraus.
- **Einzelner Verbraucher** (Wallbox, Wärmepumpe): keine Rolle, wenn er hinter dem Hauszähler sitzt. Hat er einen eigenen Netzanschluss mit eigenem Zähler, bekommt nur der Bezug die Rolle „Netzbezug“ (siehe [Energie](oberflaeche.md#auswertung)).

Energierollen gehören nur auf „Energie Bezug“ und „Energie Einspeisung“, nie auf „Energie gesamt“, auch wenn die Auswahl sie dort anbietet: Die Gesamtenergie kann je nach Messart am Zähler auch sinken. Ist der Zähler **vertauscht angeschlossen**, kehren sich das Vorzeichen der Leistung und die beiden Energien um. Dass positive Leistung Bezug heißt, ist aus den Unterlagen abgeleitet; prüfen Sie es an Ihrem Zähler.

### Emlog (Datenlogger)

Der **Emlog** (Electronic Meter Log) sammelt die Werte von bis zu drei Stromzählern und zeigt sie auf einer Weboberfläche. confluxius fragt den Logger im Heimnetz über seine HTTP-Schnittstelle ab und **schreibt nie**. Das Profil stammt allein aus der Unterlage des Herstellers und ist **ungeprüft**: Der Assistent verlangt nach dem Test den Vergleich eines Werts mit dem Gerät (siehe „Geräte mit einem ungeprüften Profil“).

1. **Gerätetyp** „Emlog“, dann das **Profil**: „Zähler 1“, „Zähler 2“ oder „Zähler 3“, je nachdem, welchen Zähler des Loggers Sie anlegen. **Ein Emlog mit mehreren Zählern:** Legen Sie jeden Zähler als eigenes Gerät an, mit der **gleichen Adresse** und je dem Profil „Zähler 1“, „Zähler 2“ oder „Zähler 3“. confluxius verwendet dabei die vorhandene Verbindung weiter und trägt die Nummer des Zählers als Adresse des Geräts ein; Benutzer und Passwort gelten dann vom ersten Gerät. Der Assistent weist beim Test darauf hin.
2. **Verbindung:** die Adresse des Loggers im Heimnetz (Voreinstellung Port 80). Hat Ihr Emlog ein Passwort für die Weboberfläche, tragen Sie die Zugangsdaten ein.
3. **Test:** Der Assistent liest den Zähler einmal. Er kann das Modell nicht erkennen.

Angezeigt werden die Zählerstände für Bezug und Lieferung (gesamt und je Tarif, in kWh), die Leistungen für Bezug und Lieferung (gesamt und je Phase, in W) und die **Netzleistung** (Bezug minus Lieferung, Bezug positiv). Sie können ihr im Assistenten die Rolle „Netzleistung“ geben, damit sie in die Bilanz eingeht. Abgefragt wird alle 20 Sekunden (einstellbar). Beträge, Währung, Tages-, Monats- und Jahreswerte und die Firmware des Loggers werden nicht gelesen.

**Noch offen:** Ob Ihr Emlog die Werte so liefert, wie die Unterlage sie zeigt (als Zahlen), und ob es ein Passwort verlangt, steht erst nach einem Versuch am echten Gerät fest. Fehlt ein Wert (zum Beispiel die Tarife bei einem Zähler ohne Tarifumschaltung), bleibt dieser Wert aus und die übrigen werden gelesen; die zugehörige Anzeige bleibt dann leer. Fehlt die Lieferung ganz, gibt es auch keine Netzleistung.

### Peacefair-Module (PZEM)

Die Messmodule **PZEM-003/017** (Gleichstrom) und **PZEM-004T V3** (Wechselstrom) von Peacefair werden über **Modbus RTU** gelesen und **nie beschrieben**: Alarmschwellen, Adresse, Zurücksetzen der Energie und Kalibrierung bleiben unangetastet. Die Profile stammen allein aus den Unterlagen des Herstellers und sind **ungeprüft**: Der Assistent verlangt nach dem Test den Vergleich eines Werts mit dem Gerät (siehe „Geräte mit einem ungeprüften Profil“).

#### Welches Profil

| Modul | Strom | Anschluss | Einstellung ab Werk |
| --- | --- | --- | --- |
| **PZEM-003** (Profil „PZEM-003 / PZEM-017“) | Gleichstrom bis 300 V, 10 A mit eingebautem Messwiderstand (Shunt) | RS485 | 9600 Baud, 8 Datenbits, keine Parität, **2 Stoppbits** |
| **PZEM-017** (dasselbe Profil) | Gleichstrom bis 300 V, 50 bis 300 A mit externem Messwiderstand (Shunt) | RS485 | wie oben |
| **PZEM-004T V3** (Profil „PZEM-004T V3“) | Wechselstrom 80 bis 260 V, 10 A (oder 100 A mit Wandler) | **TTL**, 5 V | 9600 Baud, 8 Datenbits, keine Parität, **1 Stoppbit** |

Ältere Fassungen des PZEM-004T (V1 und V2) arbeiten mit einem anderen Protokoll und werden nicht unterstützt.

#### Anschließen und anlegen

1. **Gerätetyp** „Peacefair PZEM-Module“, dann das **Profil**. Der Test kann das Modell nicht erkennen: Wählen Sie das Profil nach dem Modul.
2. **Anschluss.** Die DC-Module sprechen RS485: ein RS485-Adapter an den Klemmen des Moduls, oder ein Netzwerkadapter im Modus „Modbus TCP“ oder „RTU über TCP“ (wie beim Eastron-Zähler). **Die RS485-Seite ist passiv: Das Modul braucht von außen 5 V (100 mA).** Misst es weniger als 7 V, versorgt ein 5-V-Netzteil am Micro-USB-Anschluss das Modul; nehmen Sie dafür nicht den USB-Anschluss eines PCs, der Hersteller warnt vor Schäden. Ohne diese Versorgung antwortet das Modul nicht.
3. **PZEM-004T V3: TTL statt RS485.** Das Modul hat eine passive TTL-Schnittstelle: Es braucht 5 V am Anschluss, sonst antwortet es nicht. Verbinden Sie **5 V, RX, TX und GND** mit einem **USB-TTL-Adapter**; der erscheint als serielle Schnittstelle und wird im Assistenten wie ein RS485-Adapter gewählt. (Die Unterlage nennt an einer Stelle „RS485“, beschreibt aber die TTL-Schnittstelle; maßgeblich ist TTL.) **Das Modul hängt am Netz (bis 260 V): Der Einbau gehört in die Hand einer Elektrofachkraft.**
4. **Adresse** (Unit-ID), ab Werk 1, vom Assistenten vorgeschlagen (erlaubt sind 1 bis 247). Die Module haben weder Taster noch Anzeige: Eine andere Adresse lässt sich nur mit einem anderen Programm über Modbus einstellen (confluxius schreibt nicht ins Gerät), dabei darf nur ein Modul am Bus hängen. Die Vorgaben des Assistenten sind die Werkseinstellungen; achten Sie auf die **Stoppbits** (2 beim Gleichstrom-, 1 beim Wechselstrom-Modul). **Mehrere DC-Module an einem RS485-Bus** brauchen jedes eine eigene Adresse. Beim PZEM-004T gibt es keinen Bus: Eine TTL-Leitung führt zu einem Modul, nehmen Sie für jedes Modul einen eigenen USB-TTL-Adapter. Bei einem **Netzwerkadapter** gelten die Vorgaben des Assistenten nicht von selbst: Stellen Sie 9600 Baud, 8 Datenbits, keine Parität und 2 Stoppbits am Adapter selbst ein.
5. **Test**, **Prüfung** (freiwillig, ungeprüftes Profil), **Name** und **Anlegen.** Vergleichen Sie die gezeigten Werte wirklich mit einem Messgerät.

#### Welche Werte es gibt

| Wert | Bedeutung | Modul |
| --- | --- | --- |
| Spannung | in V | beide |
| Strom | in A | beide |
| Leistung | in W | beide |
| Energie | in kWh, steigender Zähler (die Unterlage nennt als Bereich 0 bis 9999 kWh) | beide |
| Netzfrequenz | in Hz | nur PZEM-004T |
| Leistungsfaktor | 0 bis 1 | nur PZEM-004T |

Die Alarmzustände der Module liest confluxius nicht: Sie sind Einstellungen des Geräts. Die Module messen nur eine Richtung; es gibt keine negativen Werte.

#### Rollen in der Energiebilanz

Der Assistent vergibt **keine Rolle**, denn nur Sie wissen, wo das Modul sitzt (Batterie, Solarfeld, ein einzelner Verbraucher). Meist braucht ein Gleichstrom-Modul keine Rolle. Vergeben Sie bei Bedarf eine nach dem Einrichten in der Geräteliste unter **Werte bearbeiten** → Spalte „Rolle in der Energiebilanz“.

#### Noch offen

Weil kein Gerät zum Vergleich vorlag, ist unbekannt, ob die Energie nach 9999 kWh wieder bei 0 beginnt und ob jeder RS485-Netzwerkadapter zwei Stoppbits verträgt. Rückmeldungen sind willkommen (siehe „Rückmeldung zum Profil“).

### SMA Energy Meter und Sunny Home Manager

Der **SMA Energy Meter** (EMETER-10 sowie die Fassungen 1.0 und 2.0) und der **Sunny Home Manager 2.0** senden ihre Messwerte ungefragt in Ihr Heimnetz, per **Multicast** an die Gruppe `239.12.255.254`, Port 9522 (Speedwire). confluxius hört dort nur zu: Es **sendet nie** etwas an den Zähler und schreibt nichts in ihn. Das Profil ist **im Feld getestet**: Ein Anwender hat es im Dezember 2026 mit confluxius 0.7.1 an einem **EMETER-10** (Firmware 1.2.4.R) gelesen und Bezug, Zählerstand sowie Spannung, Strom und Leistung je Phase mit einer anderen Ablesung (evcc) verglichen; sie stimmten überein. Die **Einspeisung** ist an einem Gerät noch nicht bestätigt. Der EMETER-10 sendet **keine Netzfrequenz**; dieser Wert bleibt bei ihm leer. Einen eigenen Prüfschritt gibt es bei diesem Zähler nicht. In der Geräteliste gibt es **Rückmeldung zum Gerät geben**. Vergleichen Sie die Werte mit der Anzeige des Zählers oder der SMA-Weboberfläche.

#### Voraussetzungen

- **Dasselbe Netz.** Multicast kommt nicht über einen Router, ein VPN oder eine Netzwerkbrücke in ein anderes Netz. confluxius und der Zähler müssen im selben Heimnetz hängen.
- **Multicast am Zähler eingeschaltet lassen.** Es ist ab Werk an; stellen Sie es dort nicht aus. Eine Einrichtung über eine einzelne Zieladresse (Unicast) wird nicht unterstützt.
- **Virtuelle Maschine oder Docker:** Der Rechner muss die Multicast-Pakete des Heimnetzes auch wirklich sehen. Eine VM braucht eine **Netzwerkbrücke** (nicht NAT), ein Docker-Container das Host-Netzwerk (`--network host`). Sonst kommt nichts an.
- **Mehrere Netzwerkanschlüsse** (etwa LAN und WLAN am selben Rechner): Der Assistent wählt die Schnittstelle nicht selbst, das System entscheidet. Kommt nichts an, tragen Sie die IPv4-Adresse der Schnittstelle im Netz des Zählers als `interface` in der Konfigurationsdatei ein (Ressource `kind: multicast`, siehe „Multicast-Ressourcen“ in [Ressourcen und Verbindungen](ressourcen-und-verbindungen.md#multicast-ressourcen)). Suche und Test des Assistenten benutzen dann diese Schnittstelle.
- Andere Programme auf demselben Rechner (zum Beispiel evcc) lesen denselben Multicast weiter mit; der Anschluss wird geteilt.
- **Die Pakete sind nicht gegen Fälschung geschützt.** Wer in Ihrem Heimnetz senden darf, kann sich als der Zähler ausgeben. confluxius verwirft unmögliche Werte, aber keine glaubhaft gefälschten; ein zu hoch gefälschter Zählerstand sperrt die echten, niedrigeren Stände. Lassen Sie nur Geräte ins Netz, denen Sie vertrauen, bevor Sie mit diesen Werten schalten.

#### Anlegen

1. **Gerätetyp** „SMA Energy Meter“.
2. **Verbindung** („Zähler im Heimnetz suchen“). Gruppe und Port sind fest vorgegeben, es gibt nichts auszufüllen; die Seite hat nur die Schaltfläche **Zähler suchen**. Die Netzwerkschnittstelle wählt das System; bei LAN und WLAN zugleich siehe „Voraussetzungen“.
3. **Zähler erkennen.** confluxius hört fünf Sekunden auf der Gruppe zu und zeigt die gefundenen Zähler als Liste mit dem **Ende der Seriennummer**. Zähler, die Sie schon eingerichtet haben, sind markiert. Wählen Sie Ihren Zähler. Findet der Assistent nichts, nennt er mögliche Ursachen (Multicast am Zähler, anderes Netz, falsche Schnittstelle, VM ohne Netzwerkbrücke) und bietet „Erneut suchen“ an; mit **Seriennummer selbst eingeben** tragen Sie die Seriennummer (steht auf dem Typenschild des Geräts) von Hand ein. Den Zähler sehen Sie dann erst im Test.
4. **Test.** Der Assistent hört auf die Pakete dieses Zählers und zeigt die gelesenen Werte. Ein Hinweis erinnert Sie, die Rollen für Netzbezug und Einspeisung nur an **einem** Gerät zu vergeben, wenn auch ein SMA-Wechselrichter dieselben Netzwerte liefert (siehe „Rollen in der Energiebilanz“).
5. **Name**, **Zusammenfassung** und **Gerät anlegen.** Der vorgeschlagene Name enthält nur die letzten vier Ziffern der Seriennummer, weil der Name auch im Log und in Benachrichtigungen steht. Danach meldet der Assistent „`<Name>` wurde angelegt: läuft.“

Der Zähler wird an seiner **Seriennummer** erkannt: Jedes Gerät nimmt nur die Pakete seiner Seriennummer. Zwei Zähler im selben Netz legen Sie als zwei Geräte an; die Werte des einen erscheinen nie beim anderen. Pakete anderer SMA-Geräte im Netz, zum Beispiel der Wechselrichter, überhört confluxius ohne Eintrag im Log.

#### Welche Werte es gibt

Gezeigt werden nur Werte, die das Gerät sendet; fehlt ein Wert in den Paketen (das Protokolldokument von SMA nennt zum Beispiel keine Netzfrequenz, ältere Zähler senden sie möglicherweise nicht), bleibt er leer, nie 0.

| Wert | Bedeutung |
| --- | --- |
| Bezug und Einspeisung, Leistung | in W; je als eigener Wert |
| Bezug und Einspeisung, gesamt | Zählerstände in kWh |
| Blind- und Scheinleistung, Blind- und Scheinenergie | je Richtung, in var, VA, kvarh und kVAh |
| Leistungsfaktor, Netzfrequenz | gesamt bzw. in Hz |
| Leistung, Strom, Spannung und Leistungsfaktor je Phase L1, L2, L3 | in W, A, V |

Der Zähler sendet etwa jede Sekunde. confluxius veröffentlicht je Wert höchstens alle **10 Sekunden** (Einstellung „Veröffentlichungsintervall“, 0 veröffentlicht jedes Paket); Leistungen werden dabei gemittelt, Zählerstände behalten den letzten Wert.

#### Rollen in der Energiebilanz

Vorgeschlagen sind die Rollen **Netzbezug** und **Netzeinspeisung** für Leistung und Zählerstand. **Vergeben Sie diese Rollen nur an einem Gerät.** Liefert auch ein SMA-Wechselrichter in confluxius dieselben Netzwerte (siehe „SMA-Wechselrichter“), würde die Bilanz doppelt zählen. Nehmen Sie dann bei einem der beiden Geräte die Rolle weg: in der Geräteliste unter **Werte bearbeiten** → Spalte „Rolle in der Energiebilanz“ auf „Keine Rolle“.

#### Wenn nichts ankommt

Fällt der Empfang aus (der Zähler ist aus, das Netz getrennt), zeigt die Geräteliste das Gerät als nicht verfügbar, und eine Meldung bei Ausfall kann Sie benachrichtigen. Das gilt auch, wenn nur dieser Zähler schweigt und andere SMA-Geräte weiter senden. Kommt von Anfang an nichts an, prüfen Sie der Reihe nach: Zähler und Rechner im selben Netz, Multicast am Zähler eingeschaltet, die richtige Netzwerkschnittstelle (bei LAN und WLAN zugleich: `interface` in der Konfigurationsdatei), bei VM oder Docker die Netzwerkbrücke bzw. das Host-Netzwerk, und ob eine Firewall den UDP-Port 9522 blockiert.

**Hinweis zum Mitlesen:** Mit `tcpdump` oder Wireshark auf dem confluxius-Rechner sehen Sie die Multicast-Pakete des Zählers nur, solange ein Programm der Gruppe `239.12.255.254` beigetreten ist, etwa wenn confluxius läuft oder die Suche im Assistenten offen ist. Sonst liefern Switch und Betriebssystem die Pakete gar nicht an den Rechner. Wundern Sie sich also nicht, wenn der Mitschnitt zunächst leer bleibt.

#### Mitschnitt für eine Rückmeldung

Zum Prüfen oder für eine Fehlermeldung können Sie die Pakete Ihres Zählers aufzeichnen. Das Werkzeug `tools/sma/em_capture.py` aus dem Quellverzeichnis hört nur zu und schreibt eine Zeile je Paket (als Hex-Text), in der die **Seriennummer durch eine erfundene ersetzt** ist (`1900000001`, bei einem zweiten Zähler `1900000002`, …):

```
python tools/sma/em_capture.py --seconds 10 mitschnitt.txt
python tools/sma/em_capture.py --seconds 10 --interface 192.168.1.20 mitschnitt.txt
```

Das Werkzeug zeigt danach, wie viele Pakete von wie vielen Zählern kamen. Die Datei enthält sonst unveränderte Messwerte; sehen Sie sie an, bevor Sie sie weitergeben.

## Schalter, Netzwerkgeräte und Dienste

### MQTT-Gerät

Das „MQTT-Gerät“ macht aus Nachrichten eines Brokers (zum Beispiel Mosquitto) normale Werte. Sie erscheinen in der Geräteliste, lassen sich exportieren und dienen Automationen als Auslöser und Bedingung.

1. **Broker.** Name des Geräts, Adresse und Port des Brokers, bei Bedarf Benutzername und Passwort. „Verbindung testen“ meldet, ob der Broker erreichbar ist und die Anmeldung annimmt.
2. **Mithören.** Zehn Sekunden lang wird gezeigt, was ankommt. `#` steht für alles, `haus/#` für alles unter `haus`. Es werden höchstens 200 Themen angezeigt; bei mehr wählen Sie einen engeren Filter. Es wird nichts gesendet.
3. **Werte.** Kreuzen Sie an, was Sie brauchen; bei JSON-Nachrichten einzelne Felder. Name, Art (Zahl oder Text) und Einheit lassen sich anpassen. Mit „Wert von Hand anlegen“ tragen Sie ein Thema selbst ein.

Später ändern Sie die Werte in der Geräteliste über „MQTT-Themen“. Art und Einheit eines gespeicherten Werts bleiben.

- **Broker im Heimnetz oder auf demselben Rechner.** Läuft der Broker auf demselben Rechner wie confluxius, tragen Sie `127.0.0.1` oder `localhost` ein. Adressen im Internet werden nicht angenommen.
- **TLS** richten Sie in der YAML-Datei ein (siehe „MQTT empfangen“ in [Ressourcen und Verbindungen](ressourcen-und-verbindungen.md)).
- **Für Regeln zählt der Wechsel.** Der erste Wert nach einem Neustart oder einem Verbindungsausfall ist nur der Ausgangspunkt, auch wenn der Broker ihn gespeichert hat.
- **Wer senden darf, kann schalten.** Schützen Sie den Broker mit Anmeldung, bevor Sie seine Werte zum Schalten verwenden.

### Shelly

> 🎬 **Video:** [Shelly Plus 1PM einrichten](https://youtu.be/hA7OBY9uu0E) (YouTube)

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

### Tasmota

Geräte mit Tasmota-Firmware (zum Beispiel ein Sonoff Basic oder ein Sonoff mit Temperaturfühler) richten Sie genauso ein wie einen Shelly: Gerätetyp „Tasmota“, Adresse des Geräts, Port (leer lassen für 80), ein Web-Passwort am Gerät ist bisher **nicht an einem echten Gerät geprüft** (Tasmota erwartet es womöglich als Teil der Adresse statt als Anmeldung); ohne Web-Passwort läuft es. confluxius liest die Relais (ein Schalter je Relais) und alle Fühler, die das Gerät meldet (Temperatur, Luftfeuchte, Luftdruck). Eine Steckdose mit Energiemesser liefert dazu Leistung, Spannung, Strom und die Energie gesamt (in kWh); ein Energiemesser mit mehreren Phasen liefert nur die Energie gesamt. Die Relais lassen sich schalten. Nicht dabei sind Dimmer, Rollläden und Farbe.

## Serielle Anschlüsse benennen (Linux)

Stecken mehrere gleiche USB-Adapter am Gerät, sehen sie in der Liste fast gleich aus. Zwei Hilfen:

- **USB-Buchse.** Jeder USB-Adapter nennt die Buchse, in der er steckt, etwa „USB-Buchse 1.2“. Ziehen Sie einen Adapter kurz ab und aktualisieren Sie die Liste, sehen Sie, welche Zeile verschwindet.
- **Eigener Name.** Eine udev-Regel legt unter `/dev` einen Namen an, etwa `/dev/zaehler-heizung`. confluxius zeigt ihn als Überschrift des Anschlusses und speichert ihn als Gerätepfad. So bleibt die Zuordnung auch dann richtig, wenn Linux die Adapter nach einem Neustart anders nummeriert (`ttyUSB0`, `ttyUSB1`, …).

Ein mit `ln -s` angelegter Name verschwindet beim nächsten Neustart; nur eine udev-Regel bleibt. So legen Sie eine an:

1. Merkmale des Adapters lesen (Beispiel `ttyUSB0`):

       udevadm info -a -n /dev/ttyUSB0 | grep -E 'idVendor|idProduct|serial' | head -n 3

   Ein USB-Adapter liefert zum Beispiel `ATTRS{idVendor}=="10c4"`, `ATTRS{idProduct}=="ea60"` und `ATTRS{serial}=="0035"`.
2. Eine Regeldatei anlegen, zum Beispiel `sudo nano /etc/udev/rules.d/99-confluxius.rules`, mit einer Zeile je Anschluss:

       # USB-Adapter, erkannt an der Seriennummer (bleibt richtig, egal in welcher Buchse er steckt)
       SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", ATTRS{idProduct}=="ea60", ATTRS{serial}=="0035", SYMLINK+="zaehler-heizung"
       # Adapter ohne eigene Seriennummer: an der Buchse erkennen (KERNELS aus udevadm info, etwa "1-1.2")
       SUBSYSTEM=="tty", KERNELS=="1-1.2", SYMLINK+="zaehler-pv"
       # Die eingebaute serielle Schnittstelle des Raspberry Pi
       SUBSYSTEM=="tty", KERNEL=="ttyAMA0", SYMLINK+="schueco"

3. Regeln laden: `sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=tty`.
4. Prüfen: `ls -l /dev/zaehler-heizung` zeigt auf das Gerät, zum Beispiel `-> ttyUSB0`.

Danach im Assistenten „Liste aktualisieren“. Ein schon angelegtes Gerät behält seinen bisherigen Pfad; wer es auf den neuen Namen umstellen möchte, ändert `device` der Ressource in `confluxius.yaml`. Der Name gehört ganz nach `/dev` (nicht in einen Unterordner); `serial0` und `serial1` sind Namen des Raspberry Pi und werden nicht als eigene Namen gezeigt.

## Was beim Anlegen geschieht

1. Die Plattform prüft die **ganze** Konfiguration (beide Stufen, wie bei jeder Änderung). Ein Fehler wird mit Pfad und Hinweis gezeigt, nichts wird geändert.
2. Sie legt eine neue Konfigurationsversion an und aktiviert sie.
3. Sie öffnet die Ressource (den Anschluss) und startet die Instanz.
4. **Scheitert der Start, wird alles zurückgenommen:** Instanz und Ressource werden beendet, die vorherige Konfiguration wird als neue Version wieder aktiviert. Die Seite sagt, dass die Änderung zurückgenommen wurde, und behält Ihre Eingaben.
5. Ein Anschluss, der zwar angelegt, aber gerade nicht zu öffnen ist (Gerät abgezogen), ist **kein** Abbruch: Die Instanz steht dann auf „wird erneut versucht“, wie beim Start der Plattform.

Wartete vorher schon eine andere Änderung auf den Neustart (zum Beispiel ein geänderter Wert in `confluxius.yaml`), bleibt der Hinweis „Neustart nötig“ bestehen. Das Anlegen verbraucht ihn nicht.

Zwei Anwender, die gleichzeitig anlegen: Der zweite sieht „Die Konfiguration wurde inzwischen geändert“ und kann es erneut versuchen (die Oberfläche holt dabei die neue Version selbst).

## Was der Test berührt

Der Verbindungstest liest das Gerät in einer **Wegwerf-Instanz**: ein temporäres Verzeichnis mit einer Konfiguration für diese eine Ressource und diese eine Instanz und einem leeren Datenverzeichnis. Datenbank, Zustände, Historie und Konfiguration der laufenden Plattform bleiben unberührt; das Verzeichnis wird danach gelöscht. Bei einem seriellen Anschluss muss der Gerätename ein von der Plattform gemeldeter Anschluss sein (keine freien Pfade). Mitlesen und Test schließen sich gegenseitig aus („Es läuft schon ein Mitlesen oder Verbindungstest“).

Benutzt schon ein laufendes Gerät die Verbindung (ein zweiter Dienst eines Victron GX, ein zweites Gerät am selben RS485-Bus oder hinter demselben RTU-Gateway), öffnet die Wegwerf-Instanz keine eigene Verbindung, sondern **leiht sich die laufende**: Ihre Anfragen reihen sich in dieselbe Warteschlange ein wie die des laufenden Geräts. Fehler des Tests, etwa Zeitüberschreitungen bei einer falschen Adresse, zählen nicht zur Verfügbarkeit irgendeines Geräts, und die Verbindung bleibt offen. Ist die laufende Verbindung gerade getrennt, meldet der Test, dass das Gerät nicht erreichbar ist.

## Netzwerkgeräte: nur Adressen im Heimnetz

Die Adresse, die Sie eintippen, muss im **eigenen Netz** liegen: private Adressbereiche (`10.x.x.x`, `172.16.x.x` bis `172.31.x.x`, `192.168.x.x`), Link-Local (`169.254.x.x`) und die entsprechenden IPv6-Bereiche. Abgelehnt werden:

- `127.0.0.1`, `::1` und `localhost` (das wäre confluxius selbst oder ein anderer Dienst auf demselben Rechner),
- öffentliche Adressen und Namen, die dorthin zeigen (confluxius soll nicht als Werkzeug dienen, um andere Rechner im Internet anzusprechen),
- Adressen mit Zusatz (`fe80::1%eth0`),
- die Oberfläche von confluxius selbst (eigener Webport).

Ein Name wird aufgelöst; er gilt nur, wenn **alle** Adressen dahinter im Heimnetz liegen, und die Verbindung geht an genau die geprüfte Adresse. Die Meldungen sagen in Klartext, was nicht geht. Die Prüfung gilt für den Test **und** für das Anlegen.

**Was dann?** Ein Gerät mit einer anderen Adresse (etwa über ein VPN, das nicht im Heimnetz liegt) tragen Sie wie bisher in der Konfigurationsdatei ein (YAML); dort gibt es diese Grenze nicht. Dienste im Internet (zum Beispiel ein Wetterdienst) legt das Plugin selbst fest, Sie wählen sie nur aus einer Liste.

## Wo das Passwort eines Geräts bleibt

Das Passwort steht **nicht** in der Konfiguration, in keiner Konfigurationsversion und nicht im Log. Der Assistent schreibt es als Zeile `<kennung>_password: "…"` in die Datei `secrets.yaml` neben der Konfigurationsdatei (Zugriffsrechte wie beim Start eingeschränkt); die Konfiguration enthält nur den Verweis darauf. Scheitert das Anlegen, entfernt der Assistent die Zeile wieder. **Entfernen Sie das Gerät, verschwindet auch die Zeile.** Andere Zeilen und Kommentare in `secrets.yaml` bleiben unberührt.

Das Passwort geht vom Browser nur an die Aufrufe „Test“ und „Gerät anlegen“; es wird nie im Browser gespeichert.

## Geräte mit einem ungeprüften Profil

Manche Geräteprofile stammen aus Herstellerunterlagen und sind noch an keinem Gerät geprüft. Ein solches Gerät wird trotzdem gleich gelesen, **beschrieben wird es nie**. Nach dem Test fragt der Assistent im freiwilligen Schritt **Prüfung**, ob Ihr Gerät (Display oder Hersteller-App) ungefähr dieselben Werte zeigt: „Ja, stimmt“ bestätigt das Profil an diesem Gerät, „Nein, stimmt nicht“ öffnet die Rückmeldung, „Später prüfen“ geht einfach weiter. Liefert das Gerät gerade keine Werte zum Vergleichen (nachts schweigen viele Wechselrichter), entfällt die Frage. Mit **Weiter** geht es immer mit diesem Profil weiter, auch wenn die Werte nicht stimmen oder das Gerät nicht antwortet; nach „Nein, stimmt nicht“ führt **Anderes Profil wählen** zurück zur Profilwahl, wenn das Gerät mehrere Profile hat. Nachholen können Sie die Prüfung jederzeit in der Geräteliste über **Profil prüfen und Rückmeldung geben**.

Die Bestätigung gilt nur für dieses Gerät und dieses Profil; sie ändert nichts am Lesen, nur an dem, was die Geräteliste dazu sagt. Ein Update des Programms ändert das Profil eines eingerichteten Geräts nicht (siehe „Profil eines Geräts anpassen“); ändert sich die Firmware, weist die Geräteliste auf eine neue Prüfung hin.

Auch wenn Ihr Gerät damit einwandfrei läuft, gilt das Profil weiter als ungeprüft, und die Kachel im Assistenten sagt weiter „Noch an keinem Gerät geprüft“: Ihre Bestätigung bleibt auf Ihrem Rechner. Schicken Sie uns deshalb eine Rückmeldung; erst damit kann der Entwickler das Profil in einer späteren Fassung als geprüft kennzeichnen.

### Rückmeldung zum Profil

Im Schritt **Prüfung** bietet der Assistent die Schaltfläche **Rückmeldung zum Profil geben** nach Ihrer Antwort an (bei „Nein, stimmt nicht“ öffnet sich der Dialog von selbst) und bei einem Gerät, das nicht antwortet, ebenso die Geräteliste bei jedem Gerät mit einem ungeprüften Profil. Ist das Profil dort noch nicht bestätigt, heißt die Schaltfläche **Profil prüfen und Rückmeldung geben**: Sie zeigt zuerst einige aktuelle Werte des laufenden Geräts mit der Frage, ob Ihr Gerät ungefähr dasselbe zeigt. „Ja, stimmt“ bestätigt das Profil und speichert die Bestätigung am Gerät (es startet dafür kurz neu), „Nein, stimmt nicht“ stellt die Rückmeldung auf „Läuft nicht“, „Später prüfen“ schließt. Der Dialog zeigt einen fertigen Bericht: Plugin und Profil mit Prüfsumme, Programmversion, Modell und Firmware, die Schnittstelle (Baudrate, Datenbits, Parität und Stoppbits oder den Port, dazu Protokoll und Geräteadresse am Bus), die verglichenen Werte mit ihrem Urteil, darunter alle weiteren Werte des Geräts (als Code, so wie das Profil sie liest, etwa `battery` oder `false`; ein Wert ohne Lesung als „not_read“) und die Warnungen der Identitätsprüfung. Jeder Wert steht in einer Zeile (`name=wert`); sein Urteil steht nur dabei, wenn er nicht plausibel ist. Sie wählen „Läuft“, „Läuft teilweise“ oder „Läuft nicht“ und können eine Anmerkung hinzufügen; sie steht im Bericht ganz oben, direkt unter dem Urteil. Den Bericht schicken Sie im Bereich **Direkt senden** mit **Senden**: Ihr Browser überträgt genau den angezeigten Text an www.confluxius.com, von dort geht er per E-Mail an **profile@confluxius.com**, und der Dialog bestätigt den Versand. Tragen Sie, wenn Sie möchten, eine **E-Mail-Adresse für Rückfragen** ein; sie steht nicht im Bericht, geht nur mit der Sendung mit und wird in confluxius nicht gespeichert. Scheitert das Senden (ohne Internetverbindung oder wenn die Seite nicht antwortet), sagt der Dialog das und zeigt erst dann darunter **Ohne Internet: per E-Mail oder als Datei** mit **E-Mail öffnen** als Hauptweg, **Bericht kopieren** und **Als Datei speichern**; dafür brauchen Sie keine Adresse. Alle Wege enthalten denselben vollständigen Text, gekürzt wird nie; gesendet wird nur auf Ihren Klick. Was die Website damit macht, steht in ihrer Datenschutzerklärung. Ist der Bericht zu lang für einen E-Mail-Link (etwa bei vielen Zellen eines Batteriespeichers oder einer langen Anmerkung), sagt der Dialog das vorher: **E-Mail öffnen** legt den Bericht dann in die Zwischenablage, und die E-Mail bittet darum, ihn einzufügen (Strg+V).

**Rohdaten und die letzten 24 Stunden.** Stimmen Werte nicht, hilft, was das Gerät tatsächlich geliefert hat; deshalb liegen die Rohdaten jedem Bericht bei. Der Bericht nennt zu jedem Wert die Registeradresse oder Anfrage, den gelesenen Rohwert, den dekodierten Wert und das Ergebnis jeder Abfrage des letzten Lesedurchlaufs. Lassen sie sich nicht laden, steht im Bericht „Rohwerte: nicht verfügbar“. Läuft das Gerät schon eine Weile, folgen vor den Rohdaten die **Werte der letzten 24 Stunden** aus der Stundenstatistik: je Wert kleinster, mittlerer und größter Wert, bei Zählern der Zuwachs. Daran sieht man falsche Faktoren, Vorzeichen und stehende Zähler; bei einem gerade angelegten Gerät fehlt dieser Abschnitt. Nie enthalten sind: die Seriennummer, der Inhalt von Textfeldern, Netzwerkadressen, Zugangsdaten und Gerätenamen. Ihre Anmerkung steht vor diesen langen Abschnitten. Ein solcher Bericht ist meist zu lang für einen E-Mail-Link; scheitert das direkte Senden, nutzen Sie **Bericht kopieren** oder **Als Datei speichern**. Es wird nichts zusätzlich vom Gerät gelesen und nichts von selbst verschickt.

**Rückmeldung zum Stromzähler.** Bei einem Stromzähler am Lesekopf (SML oder D0) bietet die Geräteliste **Rückmeldung zum Zähler geben** an. Der Bericht nennt zu jedem OBIS-Code den gesendeten Wert mit Skalierer und Einheit; **Telegramm beilegen** ist vorausgewählt und fügt das letzte Telegramm an. Die Zählernummer und jeder andere Text außer der Firmware sind darin unkenntlich gemacht. Beigelegt wird nur, was der Zähler seit dem letzten Start von confluxius gesendet hat. Senden können Sie ihn wie die Rückmeldung zum Profil: direkt oder per E-Mail.

**Geräte mit einem geprüften Profil.** Auch dort gibt es in der Geräteliste **Rückmeldung zum Gerät geben**, mit demselben Bericht. Nutzen Sie sie, wenn Werte nicht stimmen, zum Beispiel bei einem anderen Modell der Reihe oder nach einem Firmware-Update. Eine Prüfung verlangt confluxius bei diesen Geräten nicht.

**Shelly und Tasmota.** Diese Geräte haben keine Profildatei, confluxius lernt sie vom Gerät. Auch für sie gibt es **Rückmeldung zum Gerät geben**, mit den gelesenen Werten, ihren Rohwerten und dem Pfad in der Antwort des Geräts. Der Name des Geräts steht nicht darin. Trägt ein Tasmota-Sensor einen eigenen Namen oder einen Teil seiner Bluetooth-Adresse, steht dort `sensor_1`, `sensor_2` und so weiter.

**Rückmeldung zu einer Fronius-Anlage.** Hier heißt die Schaltfläche in der Geräteliste **Rückmeldung zum Gerät geben**. Der Bericht nennt die gelesenen Werte mit dem Feld der Solar API, aus dem sie stammen, und den letzten Fehler. **Antworten des Geräts beilegen** ist vorausgewählt und fügt die letzten Antworten der Solar API an. Darin bleiben nur bekannte technische Felder lesbar; alles andere, zum Beispiel Seriennummern, Namen und Orte, ist durch `<text>` oder `<number>` ersetzt.

**Ohne Rückmeldung.** Ein **MQTT-Gerät** hat keinen Bericht, denn seine Werte legen Sie selbst fest.

Es wird nichts automatisch gesendet, und der Bericht enthält weder Seriennummern noch Netzwerkadressen, Gerätenamen oder Zugangsdaten. Auch in Modell, Firmware und Anmerkung werden Adressen und lange Kennungen entfernt. Prüfen Sie den Text trotzdem, bevor Sie ihn abschicken. Ob ein Profil danach als geprüft gilt, entscheidet der Entwickler; die Oberfläche ändert den Prüfstatus nie selbst.

## Profil eines Geräts anpassen

Zu manchen Geräten wissen Sie mehr als das Plugin: Sie kennen ein weiteres Register, oder ein Wert stimmt an Ihrem Gerät nicht ganz. Dafür bekommt jedes Gerät mit einem Geräteprofil beim Anlegen eine **eigene Profildatei**:

`<Konfigurationsverzeichnis>/device-profiles/device-<Kennung>.yaml`

Geräte, die schon vor dieser Funktion eingerichtet waren, bekommen ihre Datei beim ersten Start nach dem Update. Der Ordner `device-profiles/` entsteht erst mit der ersten Datei; solange kein Gerät ein Profil benutzt, fehlt er.

| Installation | Konfigurationsverzeichnis |
| --- | --- |
| Linux, mit `install.sh` eingerichtet | `/etc/confluxius` |
| Docker | der Ordner, der als `/config` eingehängt ist |
| aus den Quellen | siehe „Was im Konfigurationsverzeichnis liegt“ in [Betrieb aus den Quellen](betrieb-aus-quellen.md) |

Unter Linux gehört der Ordner dem Dienstkonto. Ansehen und bearbeiten Sie die Datei als dieses Konto, damit Besitzer und Rechte erhalten bleiben, und starten Sie danach neu:

```
sudo ls /etc/confluxius/device-profiles/
sudo -u confluxius nano /etc/confluxius/device-profiles/device-<Kennung>.yaml
sudo systemctl restart confluxius
```

Mit Docker liegt die Datei im Ordner `config/device-profiles/` auf dem Rechner und gehört der UID 1000. Starten Sie nach dem Bearbeiten den Container neu (`docker restart confluxius` oder im Container Manager).

Die Geräteliste nennt die Datei am Gerät. Sie ist eine Kopie des Profils aus dem Plugin, mit dem Block `origin` davor, den Sie nicht ändern. **Von da an liest confluxius das Gerät nur noch nach dieser Datei.** Ein Update des Programms ändert sie nie; gibt es im Plugin einen neueren Stand, weist die Geräteliste darauf hin. Nur neu angelegte Geräte bekommen ihn. Profildateien gibt es bei allen Geräten mit Herstellerprofil: Carlo Gavazzi, Daly, Eastron, Emlog, GoodWe, Growatt, Huawei, Kostal, MPP Solar, Peacefair, Schüco-Wechselrichter, SMA, SolarEdge, Sungrow und Victron. Andere Geräte (zum Beispiel Shelly, Tasmota, Fronius, Stromzähler am Infrarotkopf), Internetdienste, berechnete Werte und Exportziele haben keine.

### Ein weiteres Register und eine Korrektur

Beispiel an einem Eastron SDM120: die Blindenergie (Register 344) soll mitgelesen werden.

1. Unter `points:`, vor der Zeile `variants:`, den neuen Messwert beschreiben. Als `name` genügt ein Klartext:

   ```yaml
     reactive_total:
       entity: {name: Blindenergie gesamt (kvarh), entity_type: sensor, measurement_class: other}
       stages: {decode: {type: f32}, plausible: {min: -99999999, max: 99999999}}
   ```

2. Unter `variants:` → `modbus:` → `points:` seine Adresse ergänzen:

   ```yaml
         reactive_total: {address: 344, table: input}
   ```

3. Eine Korrektur ändert einen vorhandenen Eintrag. Verwirft confluxius zum Beispiel hohe Ströme als unplausibel, heben Sie die Grenze des Messwerts an:

   ```yaml
     current:
       entity: {name: entity.current, entity_type: sensor, measurement_class: current, unit: A}
       stages: {decode: {type: f32}, plausible: {min: 0, max: 200}}
   ```

   Einen festen Faktor rechnet `scale: {factor: 10}` zwischen `decode` und `plausible` ein.

4. confluxius neu starten.

Die Einrückung zählt: Neue Einträge stehen genau so weit eingerückt wie ihre Nachbarn. Welche Typen, Einheiten und Stufen es gibt, zeigen die anderen Einträge der Datei und die Plugin-Dokumentation.

Beachten Sie die Grenzen Ihres Geräts. Ein Eastron-Zähler liest nur ab geraden Registern und eine gerade Zahl davon; jedes Register, das nicht direkt an ein gelesenes anschließt, kostet eine eigene Anfrage. Fragen Sie nur Register ab, die in den Unterlagen Ihres Geräts stehen.

### Was danach gilt

- Die Geräteliste zeigt **„Profil lokal geändert – nur Lesen“**, sobald sich etwas daran ändert, was gelesen wird (Adressen, Typen, Faktoren, Grenzen). Eine Bestätigung am Gerät verlangt confluxius dann nicht: **Für die Werte stehen Sie selbst ein.** Vergleichen Sie sie mit dem Display. Namen, Einheiten und Messgrößenklassen (alles unter `entity`) zählen dabei nicht: Ändern Sie die Einheit eines vorhandenen Werts, bleibt das Gerät wie bisher bestätigt, und auch der schon gespeicherte Verlauf erscheint mit der neuen Einheit.
- Geschrieben wird mit einem geänderten Profil nie, auch nicht durch eine selbst ergänzte Zeile `write` (mit ihren Feldern `address` und `values`) und auch nicht, wenn Sie das Gerät bestätigt haben. Wie ein geprüftes Profil schreibt, steht in [Steuerung und Befehle](steuerung.md), Abschnitt „Modbus-Geräte schreiben“.
- Ist die Datei fehlerhaft, wird **dieses Gerät nicht gelesen**; Geräteliste und Protokoll nennen Datei, Zeile und Grund. Die anderen Geräte laufen weiter. `confluxius --check-config` prüft die Dateien vorab.
- **Zurück zum Plugin:** Datei löschen (oder umbenennen) und neu starten; confluxius legt sie neu aus dem heutigen Plugin an. Hat sich das Profil des Plugins inzwischen geändert und ist es ungeprüft, entfernen Sie das Gerät und legen es neu an, damit Sie es bestätigen können.
- Beim Entfernen eines Geräts wird die Datei umbenannt (`….removed-<Zeitpunkt>`), nicht gelöscht. Ein neu angelegtes Gerät bekommt eine frische; Ihre Änderungen übertragen Sie bei Bedarf von Hand.
- Die Dateien gehören zur [Sicherung](sicherung.md).

## Ein fehlendes Gerät einreichen

Kennt confluxius Ihr Gerät nicht, können Sie eine **Einreichungsdatei** erzeugen: Angaben zum Gerät, eine Aufnahme seiner Rohdaten und die Werte, die Sie gleichzeitig am Gerät abgelesen haben. Daraus lässt sich die Unterstützung bauen. Es wird nur gelesen, nichts wird automatisch gesendet.

### In der Oberfläche

**Geräte → + Gerät einrichten → „Mein Gerät fehlt“** (nur für Bediener):

1. **Gerät:** Hersteller und Modell, wenn bekannt Firmware und ein Link zur Anleitung, dazu eine Anmerkung, wenn Sie mögen.
2. **Anschluss:** „Sendet von selbst“ (Stromzähler, optischer Lesekopf; confluxius hört nur zu und probiert die gängigen Zählereinstellungen durch), „Antwortet nur auf Anfragen“ (Wechselrichter oder Regler an einem seriellen Bus mit eigenem Protokoll; Sie tragen Baudrate, Datenbits, Parität und Stoppbits aus der Anleitung ein, confluxius sendet nichts, und ein anderes Gerät muss während der Aufnahme abfragen, sonst ist nichts aufzunehmen: dann „Weiß ich nicht“ wählen; confluxius hört bis zu 60 Sekunden zu, behält bis zu 64 KB und schreibt sie in Stücken, getrennt an Pausen auf der Leitung, je mit der Zeit seit Beginn der Aufnahme in die Datei, etwa `0.512: 01 03 00 00 00 0a c5 cd`; so sind Anfragen und Antworten zu unterscheiden. Zählt die Schnittstelle viele Rahmen- oder Paritätsfehler (unter Linux, soweit der Treiber sie zählt; die Datei nennt sie unter `line_errors`) oder besteht die Aufnahme großteils aus den Bytes 00 oder FF, passen Baudrate oder Parität vermutlich nicht, und der Aufnahmeschritt sagt das), „Wechselrichter mit PI-Protokoll“ (Axpert, MPP Solar, PIP, Voltronic und Nachbauten, an einer seriellen Schnittstelle mit Vorgabe 2400 Baud oder über einen Netzwerkadapter an der seriellen Leitung mit Vorgabe Port 8899: confluxius fragt das Gerät selbst mit einer festen Liste von Abfragebefehlen der Protokolle PI30, PI16, PI17 und PI18 ab, stellt nichts ein und legt jede Antwort als Hex in die Datei; Seriennummern werden unkenntlich gemacht; die Aufnahme dauert bis zu zwei Minuten, andere Programme, die das Gerät abfragen, sollten so lange getrennt sein), Modbus TCP, Modbus RTU, Weboberfläche, anderer Anschluss oder „Weiß ich nicht“ (dann wird das Gerät nicht abgefragt und es gibt keinen Schritt „Aufnahme“; schreiben Sie, was Sie vom Typenschild wissen, in die Anmerkung). Bei „Anderer Anschluss“ ist es ebenso. Beim Weitergehen liest confluxius das Gerät einmal mit diesen Angaben und meldet, wenn es sich nicht lesen lässt (falsche Adresse, Anmeldung abgelehnt). Bei Modbus ohne eingetragenen Registerbereich sucht es nur die SunSpec-Tabelle; antwortet das Gerät, hat aber keine, sagt es das, und Sie tragen einen Bereich ein (die Startadresse steht in der Modbus-Beschreibung des Herstellers). Bei einem optischen Lesekopf wird nichts geprüft. Netzwerkgeräte müssen im Heimnetz liegen; die Oberfläche von confluxius selbst und `localhost` werden abgelehnt.
3. **Aufnahme:** Gleichzeitig tragen Sie die Werte ein, die Display oder App des Geräts zeigen, und drücken **Aufnehmen**. Zu jedem Wert gehört die Einheit; die Art (Zählerstand, Leistung, anderer Wert) ergibt sich daraus, Wh, kWh, MWh, m³ und l zählen als Zählerstand. Bei Modbus sind die abgelesenen Werte besonders wichtig, weil die Register nur Zahlen enthalten: Der Assistent bietet dafür gleich zwei Zeilen an (Leistung in W, Zählerstand in kWh) und fragt vor einer Aufnahme ohne Werte einmal nach; hat das Gerät kein Display und keine App, nehmen Sie mit **Ohne Werte aufnehmen** trotzdem auf. „Auch nach SunSpec suchen“ bedeutet: confluxius liest zusätzlich die Tabelle, die Geräte nach dem Standard SunSpec meist ab Adresse 40000 anlegen (nur lesend); im Zweifel angehakt lassen. Eingetragene Bereiche und SunSpec-Suche teilen sich höchstens 2000 Register; der Anschlussschritt zeigt, wie viele für SunSpec bleiben, und warnt, wenn keine mehr bleiben. Lehnt das Gerät einen Block ab (es kennt nicht alle Register darin), liest confluxius ihn erneut in Stücken von 8, dann 4, dann 2 Registern; so kostet eine Lücke höchstens ein Register daneben, und sie steht als eine Zeile in der Datei. Wie die SunSpec-Suche ausging, steht in der Datei unter `sunspec_search`: `found`, `not_found`, `no_room` (die Bereiche haben die 2000 Register aufgebraucht), `stopped` (das Gerät antwortete nicht mehr) oder `off` (nicht gesucht). Hört das Gerät während der Aufnahme auf zu antworten (drei Anfragen nacheinander ohne Antwort), bricht confluxius ab; was nicht mehr gelesen wurde, steht in der Datei als Bereich mit `not_read`.
4. **Zweite Aufnahme** (empfohlen, bei Modbus besonders): großen Verbraucher einschalten, Werte erneut ablesen und wiederholen. Höchstens drei Aufnahmen.
5. **Prüfen und anpassen:** der ganze Inhalt der Datei in einem Textfeld. Die Datei kann persönliche Daten enthalten (Seriennummern, Namen, Orte, Adressen): Lesen Sie sie durch und löschen oder ändern Sie, was nicht hinausgehen soll. Modbus-Register werden nicht nach Seriennummern durchsucht, nur die festen Felder einer SunSpec-Tabelle werden geleert; die Register stehen zehn je Zeile. Je weniger fehlt, desto leichter lässt sich das Gerät einbauen. Gespeichert wird genau der Text im Feld; er muss gültiges JSON bleiben.
6. **Speichern** und an **profile@confluxius.com** senden: Im Bereich **Direkt senden** schickt **Senden** die Datei über www.confluxius.com, auf Wunsch mit einer E-Mail-Adresse für Rückfragen. Scheitert das Senden, erscheint darunter **Ohne Internet: per E-Mail oder als Datei**: **E-Mail vorbereiten** öffnet eine Mail mit kurzem Text; fügen Sie dort den Bericht ein (**Bericht kopieren**, dann Strg+V) oder hängen Sie die mit **Datei speichern** erzeugte Datei an. Eine Anleitung des Geräts als PDF schicken Sie mit einer eigenen E-Mail.

Mitlesen, Verbindungstest und Aufnahme schließen sich gegenseitig aus. Die Aufnahmen liegen nur im Arbeitsspeicher: Sie sind weg, wenn Sie die Seite verlassen, confluxius neu startet oder zwei Stunden nichts damit geschieht; höchstens vier Entwürfe liegen gleichzeitig bereit, eine Aufnahme darf bis zu drei Minuten dauern. Ein Passwort wird nur für die Aufnahme benutzt und nirgends gespeichert. Was unten unter **Prüfen und abschicken** über Namen und ungeprüfte Dateien steht, gilt auch hier.

### Auf der Kommandozeile

Dasselbe geht ohne die Oberfläche.

### Was Sie bereitlegen

- Hersteller, Modell und, wenn bekannt, die Firmware.
- Den Link zur Anleitung oder Registerliste (`--document "Anleitung=https://…"`).
- **Werte vom Display oder aus der App**, abgelesen während der Aufnahme: `--reading "Bezug=1234,5:kWh"`. Besonders hilfreich ist ein Zählerstand. Bei Modbus sind sie fast unverzichtbar: Die Register enthalten nur Zahlen, erst die Werte zeigen, welche davon Leistung oder Zählerstand sind. Nehmen Sie möglichst die Leistung und einen Zählerstand.

### Aufrufen

Unter Linux (mit `install.sh` eingerichtet):

```
cd /tmp
sudo -u confluxius CONFLUXIUS_CONFIG_DIR=/etc/confluxius CONFLUXIUS_DATA_DIR=/var/lib/confluxius \
    /opt/confluxius/venv/bin/confluxius capture <Anschluss> …
```

Aus den Quellen: `confluxius capture <Anschluss> …`. Mit Docker nehmen Sie den Weg über die Oberfläche.

Jeder Aufruf für eine neue Datei braucht `--manufacturer` und `--model`.

| Anschluss | Aufruf |
| --- | --- |
| Zähler mit Infrarot-Lesekopf | `capture serial /dev/serial/by-id/…` (es wird nur zugehört) |
| Modbus TCP | `capture modbus-tcp 192.168.1.20 --unit 1 --range input:0:80` |
| Modbus RTU (RS485) | `capture modbus-rtu /dev/serial/by-id/… --unit 1 --baud 9600 --format 8N1 --sole-master --range holding:0:50` |
| Gerät mit Weboberfläche | `capture http "http://192.168.1.30/status"` (bei Anmeldung mit `--user NAME`) |
| alles andere | `capture other` (nur die Angaben) |

- **Registerbereiche** (`--range`, `holding` oder `input`) nehmen Sie aus den Unterlagen. Spricht Ihr Gerät den Standard SunSpec, genügt `--sunspec`. confluxius sucht keine Register und keine Geräteadressen ab. Bereiche und SunSpec-Suche zusammen lesen höchstens 2000 Register. Abgelehnte Blöcke werden in Stücken von 8, 4 und 2 Registern erneut gelesen; was nicht zu lesen war, steht als Zeile mit dem Fehler in der Datei, was nach einem Verstummen des Geräts nicht mehr gelesen wurde, als `not_read`. Die Register stehen zehn je Zeile.
- **RS485:** Am Bus darf **kein zweiter Master** hängen, auch nicht der Wechselrichter, der den Zähler sonst abfragt. Das bestätigen Sie mit `--sole-master`.
- **Weboberfläche:** Bei manchen Geräten **schaltet schon ein einfacher Aufruf**. Geben Sie nur Adressen ein, die etwas anzeigen. Möglich ist bisher nur `http://`, nicht `https://`.

### Zweite Aufnahme

Schalten Sie einen großen Verbraucher ein (zum Beispiel einen Wasserkocher) und nehmen Sie ein zweites Mal auf, mit denselben Angaben zum Anschluss und `--add DATEI`:

```
confluxius capture modbus-tcp 192.168.1.20 --unit 1 --range input:0:80 --add geraet-….json --label "Wasserkocher an" --reading "Leistung=2150:W"
```

Eine Datei fasst höchstens drei Aufnahmen.

### Prüfen und abschicken

`capture show DATEI` zeigt den ganzen Inhalt. confluxius ersetzt Zugangsdaten, Adressen und Kennungen, **soweit es sie erkennt**; Modbus-Register durchsucht es nicht, nur die Seriennummer und die Netzwerkdaten einer SunSpec-Tabelle werden geleert. Namen, die Sie dem Gerät oder seinen Kanälen selbst gegeben haben (zum Beispiel „Kühlschrank Keller“), können in der Datei bleiben. Lesen Sie die Datei selbst durch, bevor Sie sie weitergeben. Lassen die Bereiche mit `--sunspec` zu wenig Register für die SunSpec-Suche übrig, warnt `capture` vor der Aufnahme. Einzelne Modbus-Register schwärzen Sie beim Aufnehmen mit `--blank holding:100:8`; wurde in der SunSpec-Tabelle etwas zu Unrecht ersetzt, nehmen Sie es mit `--keep-register` zurück.

Nennt confluxius die Datei **ungeprüft** (`unchecked`), kann eine Seriennummer darin stehen: **Stellen Sie sie nicht öffentlich ins Netz.**

Schicken Sie die Datei an **profile@confluxius.com** (die Kommandozeile sendet nicht selbst; in der Oberfläche geht es direkt). Eine Anleitung als PDF hängen Sie bei Bedarf an dieselbe E-Mail an.

## Ändern und entfernen

Siehe [Geräte ändern und entfernen](geraet-aendern-entfernen.md): Adresse und Rollen ändern, Gerät entfernen (die Daten bleiben), Neustart-Knopf.

## Nicht im Assistenten

Der Assistent richtet nur Geräte ein, für die confluxius ein Plugin und ein Profil mitbringt; dazu gehören auch die Modbus-Geräte oben (seriell oder über das Netzwerk). Ein Gerät ohne Profil lässt sich im Assistenten nicht frei zusammenstellen, etwa mit selbst gewählten Modbus-Registern. Nutzen Sie dafür „Mein Gerät fehlt“ (siehe [Ein fehlendes Gerät einreichen](#ein-fehlendes-gerät-einreichen)); mit Ihrer Aufnahme kann ein Profil entstehen.

Geräte können Sie auch von Hand in die Konfigurationsdatei eintragen (siehe [Ressourcen und Verbindungen](ressourcen-und-verbindungen.md)). Solche Geräte zeigt die Geräteliste als „Gesperrt“; ändern und entfernen lassen sie sich nur in der Datei.

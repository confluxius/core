import { describe, expect, it } from "vitest";
import type { MeterMessage } from "../api/types";
import { buildMeterReport, meterMailtoLink, meterSubject, type MeterReportInput } from "../meterReport";
import { PASTE_HINT } from "../profileReport";

const MESSAGE: MeterMessage = {
  format: "sml",
  telegram: "1b1b1b1b01010101" + "ab".repeat(40),
  telegram_encoding: "hex",
  size: 48,
  values: [
    { code: "1-0:1.8.0*255", raw: "123456789", scaler: -4, unit: 30, point: "obis_1_0_1_8_0_255", text: false },
    { code: "1-0:16.7.0*255", raw: "-42", scaler: 1, unit: 27, point: null, text: false },
    { code: "1-0:96.90.2*1", raw: null, scaler: 0, unit: null, point: null, text: true },
    { code: "1-0:0.2.0*0", raw: "1.07", scaler: 0, unit: null, point: null, text: true },
  ],
  received_at: "2026-12-12T09:00:05Z",
  dropped: 3,
  failed: 0,
};

function input(patch: Partial<MeterReportInput> = {}): MeterReportInput {
  return {
    programVersion: "0.4.0",
    pluginVersion: null,
    message: MESSAGE,
    withTelegram: true,
    known: ["EMH 12345678"],
    verdict: "partly",
    note: "",
    date: "2026-12-12",
    ...patch,
  };
}

describe("buildMeterReport", () => {
  it("heads the report with verdict, format, version and date", () => {
    const lines = buildMeterReport(input()).split("\n");
    for (const line of ["Rückmeldung zum Stromzähler: Läuft teilweise", "Format: SML", "Programmversion: 0.4.0", "Datum: 2026-12-12"]) {
      expect(lines).toContain(line);
    }
  });

  it("writes every value with what was sent", () => {
    const lines = buildMeterReport(input()).split("\n");
    for (const line of [
      "1-0:1.8.0*255 = 12345.6789 Wh · Rohwert 123456789 · Skalierer -4 · Einheit 30 → obis_1_0_1_8_0_255",
      "1-0:16.7.0*255 = -420 W · Rohwert -42 · Skalierer 1 · Einheit 27",
      "1-0:96.90.2*1 · Text, nicht beigelegt",
      "1-0:0.2.0*0 = 1.07",
      "Verworfene Telegramme: 3",
    ]) {
      expect(lines).toContain(line);
    }
  });

  it("writes an SML telegram in lines of 32 bytes", () => {
    const lines = buildMeterReport(input()).split("\n");
    const at = lines.indexOf("Telegramm (48 Byte, empfangen 09:00:05 UTC):");
    expect(at).toBeGreaterThan(0);
    expect(lines[at + 1]).toBe(`1b 1b 1b 1b 01 01 01 01 ${"ab ".repeat(24).trim()}`);
    expect(lines[at + 2]).toBe("ab ".repeat(16).trim());
  });

  it("writes a D0 telegram as text", () => {
    const d0: MeterMessage = { ...MESSAGE, format: "d0", telegram: "/ISK5X\r\n\r\n1.8.0(1.5*kWh)\r\n!\r\n", telegram_encoding: "text" };
    const text = buildMeterReport(input({ message: d0 }));
    expect(text).toContain("Format: D0");
    expect(text).toContain("/ISK5X\n\n1.8.0(1.5*kWh)\n!");
  });

  it("says when the telegram could not be masked or was not wanted", () => {
    expect(buildMeterReport(input({ message: { ...MESSAGE, telegram: null } }))).toContain(
      "Telegramm nicht beigelegt (konnte nicht unkenntlich gemacht werden).",
    );
    const without = buildMeterReport(input({ withTelegram: false }));
    expect(without).not.toContain("Telegramm (");
    expect(without).not.toContain("1b 1b");
    expect(without).toContain("1-0:1.8.0*255");
  });

  it("says that there was no telegram, but not while that is unknown", () => {
    const sentence = "Bisher kein gültiges Telegramm empfangen.";
    expect(buildMeterReport(input({ message: null }))).toContain(sentence);
    expect(buildMeterReport(input({ message: undefined }))).not.toContain(sentence);
  });

  it("names plugin version and firmware in the head", () => {
    const lines = buildMeterReport(input({ pluginVersion: "1.2.0" })).split("\n");
    expect(lines).toContain("Plugin: meter 1.2.0");
    expect(lines).toContain("Firmware: 1.07");
  });

  it("names the plugin of an SMA device and keeps the eHZ report as it was", () => {
    const sma = buildMeterReport(
      input({ plugin: "sma_energy_meter", pluginVersion: "0.1.0", message: { ...MESSAGE, format: "speedwire" } }),
    ).split("\n");
    expect(sma[0]).toBe("Rückmeldung zum Zähler: Läuft teilweise");
    expect(sma).toContain("Plugin: sma_energy_meter 0.1.0");
    expect(sma).toContain("Format: SPEEDWIRE");
    const ehz = buildMeterReport(input({ plugin: "meter", pluginVersion: "0.1.0" })).split("\n");
    expect(ehz[0]).toBe("Rückmeldung zum Stromzähler: Läuft teilweise");
    expect(ehz).toContain("Plugin: meter 0.1.0");
  });

  it("writes a D0 value with the text the meter sent", () => {
    const value = { code: "1-0:1.8.0*255", raw: "1234500", scaler: 0, unit: 30, point: null, text: false, sent: "001234.5*kWh" };
    const text = buildMeterReport(input({ message: { ...MESSAGE, values: [value] } }));
    expect(text.split("\n")).toContain("1-0:1.8.0*255 = 1234500 Wh · gesendet 001234.5*kWh");
    expect(text).not.toContain("Rohwert");
  });

  it("puts the note right below the verdict", () => {
    const lines = buildMeterReport(input({ note: "Zeigt zu wenig" })).split("\n");
    expect(lines[0]).toContain("Rückmeldung zum Stromzähler");
    expect(lines.slice(1, 5)).toEqual(["", "Anmerkung:", "Zeigt zu wenig", ""]);
  });

  it("keeps the name of the device out of the note", () => {
    expect(buildMeterReport(input({ note: "Der EMH 12345678 im Keller" }))).not.toContain("EMH 12345678");
  });
});

describe("meterMailtoLink", () => {
  it("names format and verdict in the subject and asks to paste a long report", () => {
    const long = input({ message: { ...MESSAGE, telegram: "ab".repeat(900) } });
    const link = decodeURIComponent(meterMailtoLink(long));
    expect(link).toContain("subject=Zählerrückmeldung: SML – Läuft teilweise");
    expect(link).toContain(PASTE_HINT);
    expect(decodeURIComponent(meterMailtoLink(input({ message: null })))).toContain(
      "subject=Zählerrückmeldung – Läuft teilweise",
    );
  });
});

describe("the report on a device that is asked", () => {
  const plant: MeterMessage = {
    format: "solar_api",
    telegram: "/solar_api/v1/GetInverterInfo.cgi · HTTP 200 · 9 Byte\n{}",
    telegram_encoding: "text",
    size: 9,
    values: [
      { code: "house_power", raw: "400.0", scaler: 0, unit: 27, point: null, text: false, sent: "P_Load -400.0" },
      { code: "last_error", raw: "frame_error", scaler: 0, unit: null, point: null, text: true, sent: null },
    ],
    received_at: "2026-12-26T20:00:05Z",
    dropped: 0,
    failed: 2,
  };

  it("speaks of a device and its answers, not of a meter", () => {
    const given = input({ plugin: "fronius", pluginVersion: "0.1.0", message: plant });
    const text = buildMeterReport(given);
    for (const line of [
      "Rückmeldung zum Gerät: Läuft teilweise",
      "Format: Solar API",
      "Plugin: fronius 0.1.0",
      "house_power = 400.0 W · gesendet P_Load -400.0",
      "last_error = frame_error",
      "Fehlgeschlagene Abfragen: 2",
      "Antworten (9 Byte, empfangen 20:00:05 UTC):",
      "/solar_api/v1/GetInverterInfo.cgi · HTTP 200 · 9 Byte",
    ]) {
      expect(text.split("\n")).toContain(line);
    }
    expect(text).not.toMatch(/Zähler|Telegramm/);
    expect(meterSubject(given)).toBe("Geräterückmeldung: Solar API – Läuft teilweise");
    expect(buildMeterReport({ ...given, message: null })).toContain("Bisher keine Antwort des Geräts empfangen.");
  });
});

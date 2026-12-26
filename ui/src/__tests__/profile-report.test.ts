import { describe, expect, it } from "vitest";
import { FEEDBACK_ADDRESS, buildReport, mailFits, mailtoLink, scrub, type ProfileReportInput } from "../profileReport";
import type { RawValues } from "../api/types";

function input(patch: Partial<ProfileReportInput> = {}): ProfileReportInput {
  return {
    plugin: "growatt",
    profile: "mod_tl3x",
    variant: "rtu",
    contentHash: "abc123",
    programVersion: "0.1.0",
    pluginVersion: "1.2.0",
    model: "MOD 10000TL3-X",
    firmware: "GH1.0",
    attachment: "serial",
    points: [
      { point: "pv_power", value: "4200", unit: "W", verdict: "plausible", compared: true },
      { point: "grid_voltage", value: "231.5", unit: "V", verdict: "plausible", compared: false },
    ],
    warnings: ["model_mismatch"],
    verdict: "works",
    note: "",
    date: "2026-12-03",
    ...patch,
  };
}

function body(link: string): string {
  const query = link.slice(link.indexOf("?") + 1);
  return new URLSearchParams(query).get("body") ?? "";
}

describe("buildReport", () => {
  it("names plugin, profile, hash, verdict and every point with value and unit", () => {
    const text = buildReport(input());
    for (const part of ["growatt", "mod_tl3x", "abc123", "pv_power", "4200 W", "grid_voltage", "231.5 V", "model_mismatch"]) {
      expect(text).toContain(part);
    }
    expect(text).toContain("Läuft");
  });

  it("names the settings of the serial line and the bus address", () => {
    const link = { adapter: "modbus_rtu", baudrate: 19200, bytesize: 8, parity: "N", stopbits: 1, address: "1" };
    expect(buildReport(input({ link })).split("\n")).toContain("Schnittstelle: 19200 Baud, 8N1, Adresse 1, modbus_rtu");
  });

  it("names the port of a network connection, and nothing where nothing is known", () => {
    expect(buildReport(input({ link: { adapter: "modbus_tcp", port: 502 } }))).toContain("Schnittstelle: Port 502, modbus_tcp");
    expect(buildReport(input({ link: { adapter: "" } }))).not.toContain("Schnittstelle");
    expect(buildReport(input())).not.toContain("Schnittstelle");
  });

  it("keeps an address out of the model", () => {
    const text = buildReport(input({ model: "Growatt 192.168.1.7" }));
    expect(text).not.toContain("192.168.1.7");
  });

  it("works without points", () => {
    const text = buildReport(input({ points: [], verdict: "fails" }));
    expect(text).toContain("Läuft nicht");
    expect(text).not.toContain("pv_power");
  });

  it("puts the note right below the verdict, set off from the rest", () => {
    const lines = buildReport(input({ note: "Läuft erst mit 19200 Baud" })).split("\n");
    expect(lines.slice(0, 6)).toEqual([
      "Rückmeldung zum Geräteprofil: Läuft",
      "",
      "Anmerkung:",
      "Läuft erst mit 19200 Baud",
      "",
      "Plugin: growatt 1.2.0",
    ]);
    expect(buildReport(input({ note: "  " }))).not.toContain("Anmerkung");
  });

  it("takes the whole note, scrubbed", () => {
    const text = buildReport(input({ note: "Zeile eins\nZeile zwei, Gerät 10.0.0.5" }));
    expect(text).toContain("Zeile eins\nZeile zwei");
    expect(text).not.toContain("10.0.0.5");
  });
});

describe("scrub", () => {
  it("removes addresses and serial numbers but keeps the model words", () => {
    const out = scrub("MOD 10.0.0.5 SN ABC12345678 fe80::1ff:fe23:4567:890a wr.local");
    expect(out).toContain("MOD");
    expect(out).not.toContain("10.0.0.5");
    expect(out).not.toContain("ABC12345678");
    expect(out).not.toContain("fe80::1ff:fe23:4567:890a");
    expect(out).not.toContain("wr.local");
    expect(out).toContain("[entfernt]");
  });
});

describe("mailtoLink", () => {
  it("goes to the feedback address with the subject", () => {
    const link = mailtoLink(input());
    expect(link.startsWith(`mailto:${FEEDBACK_ADDRESS}?subject=`)).toBe(true);
    const subject = new URLSearchParams(link.slice(link.indexOf("?") + 1)).get("subject");
    expect(subject).toBe("Profilrückmeldung: growatt mod_tl3x – Läuft");
  });

  it("asks to paste a report too long for a link, and names the profile", () => {
    const note = "a&b#c%d\n".repeat(700);
    expect(mailFits(input({ note }))).toBe(false);
    const text = body(mailtoLink(input({ note })));
    expect(text.length).toBeLessThanOrEqual(1500);
    expect(text).toContain("Strg+V");
    expect(text).not.toContain("a&b#c%d");
    expect(text).toContain("growatt");
    expect(text).toContain("mod_tl3x");
    expect(text).toContain("abc123");
    expect(text).toContain("Läuft");
  });
});

describe("review findings", () => {
  it("never throws when the cut of a long note falls inside an emoji", () => {
    for (let pad = 0; pad < 4; pad++) {
      const note = "x".repeat(900 + pad) + "😀".repeat(400);
      expect(() => mailtoLink(input({ note }))).not.toThrow();
    }
  });

  it("keeps the whole link under the limit of the Windows shell", () => {
    const note = "Zeile: ä ö ü\n".repeat(300);
    expect(mailtoLink(input({ note })).length).toBeLessThan(2000);
  });

  it("keeps a firmware with four numbers", () => {
    const text = buildReport(input({ firmware: "1.2.3.4" }));
    expect(text).toContain("Firmware: 1.2.3.4");
    expect(body(mailtoLink(input({ firmware: "3.1.2.5" })))).toContain("Firmware: 3.1.2.5");
  });
});

describe("compared and further values", () => {
  it("lists the compared values first and the others as further values", () => {
    const text = buildReport(input());
    const compared = text.indexOf("Mit Display oder App verglichen:");
    const further = text.indexOf("Weitere gelesene Werte:");
    expect(compared).toBeGreaterThan(-1);
    expect(further).toBeGreaterThan(compared);
    expect(text.indexOf("pv_power")).toBeGreaterThan(compared);
    expect(text.indexOf("pv_power")).toBeLessThan(further);
    expect(text.indexOf("grid_voltage")).toBeGreaterThan(further);
  });

  it("calls all values read when none was compared", () => {
    const points = input().points.map((p) => ({ ...p, compared: false }));
    const text = buildReport(input({ points }));
    expect(text).toContain("Gelesene Werte:");
    expect(text).not.toContain("verglichen:");
  });

  it("never cuts a report: too many values make it a report to paste", () => {
    const points = [
      { point: "pv_power", value: "4200", unit: "W", verdict: "plausible", compared: true },
      ...Array.from({ length: 200 }, (_, n) => ({ point: `other_value_${n}`, value: "1", unit: "W", verdict: "plausible", compared: false })),
    ];
    const text = body(mailtoLink(input({ points })));
    expect(text).toContain("Strg+V");
    expect(text).not.toContain("other_value_0");
    expect(text.length).toBeLessThanOrEqual(1500);
  });
});

const PI30 =
  "grid_voltage=230 V; grid_frequency=50 Hz; output_voltage=230 V; output_frequency=50 Hz; output_apparent_power=460 VA; output_power=400 W; output_load=10 %; bus_voltage=380 V; battery_voltage=52.1 V; battery_charge_current=10 A; battery_soc=85 %; heatsink_temperature=35 °C; pv1_current=3.5 A; pv1_voltage=350 V; battery_voltage_scc=52.2 V; battery_discharge_current=0 A; load_on=true; charging=true; charging_solar=true; charging_grid=false; pv1_power=180 W; battery_power=521 W; mode=battery; fault_inverter=false; warning_line_fail=true; warning_over_temperature=false; warning_fan_locked=false; warning_battery_high=false; warning_battery_low=false; warning_overload=false; fault_battery_open=false; fault_active=false; pv2_current=3 A; pv2_voltage=350 V; battery_rated_voltage=48 V; battery_recharge_voltage=48 V; battery_under_voltage=46 V; battery_bulk_voltage=56.4 V; battery_float_voltage=54 V; battery_type=agm; max_grid_charge_current=10 A; max_charge_current=10 A; output_priority=solar; charger_priority=utility; pv_energy_total=123.456 kWh";

function pi30Points(): ProfileReportInput["points"] {
  return PI30.split("; ").map((pair, n) => {
    const [point = "", shown = ""] = pair.split("=");
    const [value = "", unit] = shown.split(" ");
    return { point, value, unit: unit ?? null, verdict: "plausible", compared: n === 0 };
  });
}

describe("one report for mail, copy and file", () => {
  const pi30 = (patch: Partial<ProfileReportInput> = {}) =>
    input({ plugin: "mppsolar", profile: "pi30", variant: "tcp", contentHash: "ab".repeat(32), model: "PI30", points: pi30Points(), ...patch });

  it("puts the whole report of a PI30 into the mail", () => {
    expect(mailFits(pi30())).toBe(true);
    expect(body(mailtoLink(pi30()))).toBe(buildReport(pi30()));
    expect(mailtoLink(pi30()).length).toBeLessThan(2000);
  });

  it("writes one value a line and names its state only when it is not plausible", () => {
    const points = [
      { point: "pv_power", value: "4200", unit: "W", verdict: "plausible", compared: true },
      { point: "battery_type", value: null, unit: null, verdict: "not_read", compared: false },
      { point: "grid_voltage", value: "999", unit: "V", verdict: "out_of_range", compared: false },
    ];
    const text = buildReport(input({ points }));
    expect(text).toContain("\npv_power=4200 W\n");
    expect(text).toContain("\nbattery_type=– (not_read)\n");
    expect(text).toContain("\ngrid_voltage=999 V (out_of_range)");
    expect(text).not.toContain("plausible");
  });
});

describe("scrub gaps", () => {
  it("removes a purely numeric serial number of eight digits or more", () => {
    expect(scrub("SN 12345678")).not.toContain("12345678");
    expect(scrub("MOD 10000TL3-X")).toContain("10000TL3");
  });

  it("removes the names it is told about, also without a dot and in any case", () => {
    const out = scrub("Wechselrichter-Keller an wechselrichter-keller, Haus Müller", false, ["Wechselrichter-Keller", "Haus Müller"]);
    expect(out).not.toMatch(/keller/i);
    expect(out).not.toContain("Müller");
  });

  it("ignores very short names and regex characters in a name", () => {
    expect(scrub("a b c", false, ["a", ""])).toBe("a b c");
    expect(scrub("x (y) z", false, ["(y)"])).not.toContain("(y)");
  });
});

describe("the report keeps identifying text out of every field", () => {
  it("scrubs text values of points, but leaves numbers alone", () => {
    const text = buildReport(
      input({
        points: [
          { point: "serial_number", value: "ABC1234567890", unit: null, verdict: "plausible", compared: false },
          { point: "energy_total", value: "12345678", unit: "Wh", verdict: "plausible", compared: true },
          { point: "device_name", value: "wr-keller", unit: null, verdict: "plausible", compared: false },
        ],
        known: ["wr-keller"],
      }),
    );
    expect(text).not.toContain("ABC1234567890");
    expect(text).not.toContain("wr-keller");
    expect(text).toContain("12345678 Wh");
  });

  it("applies the known names to model, firmware and note, in the report and in the mail", () => {
    const given = input({ model: "Haus-Meyer MOD", firmware: "fw-meyer", note: "bei Meyer-Haus", known: ["Meyer"] });
    expect(buildReport(given)).not.toMatch(/meyer/i);
    expect(body(mailtoLink(given))).not.toMatch(/meyer/i);
  });
});

describe("the last 24 hours and the raw values in the report", () => {
  const RAWS: RawValues = {
    kind: "profile",
    blocks: [{ profile: "p", variant: "v", addressing: "field", defaults: {}, groups: [{ group: "main", started_at: null, error: null, requests: [] }], points: [], withheld: 0 }],
  };
  const DAY = [
    { point: "ac_power", unit: "W", minimum: "0", mean: "412", maximum: "3120", increase: null },
    { point: "energy_total", unit: "kWh", minimum: "100", mean: "101", maximum: "102", increase: "12.5" },
  ];

  it("puts the note before the day and the day before the raw values", () => {
    const text = buildReport({ ...BASE_FOR_DAY, note: "Display zeigt 800 W", day: DAY, raws: RAWS });
    const note = text.indexOf("Anmerkung:");
    const day = text.indexOf("Werte der letzten 24 Stunden (min / mittel / max, Zuwachs):");
    const raws = text.indexOf("Rohdaten");
    expect(note).toBeGreaterThan(-1);
    expect(note).toBeLessThan(day);
    expect(day).toBeLessThan(raws);
    expect(text).toContain("ac_power=0/412/3120 W");
    expect(text).toContain("energy_total=+12.5 kWh");
  });

  it("has no day section without statistics", () => {
    expect(buildReport({ ...BASE_FOR_DAY, day: [] })).not.toContain("24 Stunden");
    expect(buildReport({ ...BASE_FOR_DAY, day: null })).not.toContain("24 Stunden");
  });

  it("says when the raw values are missing", () => {
    expect(buildReport({ ...BASE_FOR_DAY, rawsMissing: true })).toContain("Rohwerte: nicht verfügbar");
    expect(buildReport({ ...BASE_FOR_DAY })).not.toContain("Rohwerte: nicht verfügbar");
  });
});

const BASE_FOR_DAY: ProfileReportInput = {
  plugin: "growatt",
  profile: "mod_tl3x",
  variant: "rtu",
  contentHash: "abc",
  programVersion: "0.4.0",
  pluginVersion: null,
  model: "MOD",
  firmware: "1",
  attachment: "serial",
  points: [{ point: "ac_power", value: "800", unit: "W", verdict: "plausible", compared: true }],
  warnings: [],
  verdict: "works",
  note: "",
  date: "2026-12-13",
};

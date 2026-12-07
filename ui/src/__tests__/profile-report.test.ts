import { describe, expect, it } from "vitest";
import { FEEDBACK_ADDRESS, buildReport, mailtoLink, scrub, type ProfileReportInput } from "../profileReport";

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

  it("keeps an address out of the model", () => {
    const text = buildReport(input({ model: "Growatt 192.168.1.7" }));
    expect(text).not.toContain("192.168.1.7");
  });

  it("works without points", () => {
    const text = buildReport(input({ points: [], verdict: "fails" }));
    expect(text).toContain("Läuft nicht");
    expect(text).not.toContain("pv_power");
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

  it("stays within 1500 characters with a long note full of special characters", () => {
    const note = "a&b#c%d\n".repeat(700);
    const text = body(mailtoLink(input({ note })));
    expect(text.length).toBeLessThanOrEqual(1500);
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

  it("keeps the compared values in the mail and drops the further ones first", () => {
    const points = [
      { point: "pv_power", value: "4200", unit: "W", verdict: "plausible", compared: true },
      ...Array.from({ length: 200 }, (_, n) => ({ point: `other_value_${n}`, value: "1", unit: "W", verdict: "plausible", compared: false })),
    ];
    const text = body(mailtoLink(input({ points })));
    expect(text).toContain("Verglichen: pv_power=4200 W");
    expect(text.length).toBeLessThanOrEqual(1500);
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

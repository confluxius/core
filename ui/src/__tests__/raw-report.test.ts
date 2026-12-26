import { describe, expect, it } from "vitest";
import type { RawBlock, RawPoint, RawValues } from "../api/types";
import { PASTE_HINT, buildReport, mailFits, mailtoLink, type ProfileReportInput } from "../profileReport";
import { rawSection } from "../rawReport";

function point(patch: Partial<RawPoint> = {}): RawPoint {
  return {
    point: "ac_power",
    group: "main",
    role: "measured",
    address: { table: "holding", address: 30775, width: 2 },
    decode: "s32",
    raw: [0, 4320],
    raw_kind: "words",
    truncated: false,
    decoded: "4320",
    value: "4320",
    unit: "W",
    quality: "valid",
    reason: null,
    refs: [],
    ...patch,
  };
}

function block(patch: Partial<RawBlock> = {}): RawBlock {
  return {
    profile: "sunny_boy",
    variant: "tcp",
    addressing: "register",
    defaults: { byte_order: "big", word_order: "big" },
    groups: [{ group: "main", started_at: "2026-12-12T09:00:05Z", error: null, requests: [] }],
    points: [point()],
    withheld: 0,
    ...patch,
  };
}

const line = (patch: Partial<RawPoint>, extra: Partial<RawBlock> = {}) =>
  rawSection(block({ ...extra, points: [point(patch)] }), []).at(-1);

describe("rawSection", () => {
  it("heads the section with the addressing and the orders", () => {
    expect(rawSection(block(), [])[0]).toBe(
      "Rohdaten (letzter Lesedurchlauf, Adressierung register, byte_order big, word_order big):",
    );
  });

  it("names every group and the result of each request", () => {
    const requests = [
      { request: "holding:30775", points: ["a", "b", "c", "d", "e", "f"], result: "ok" },
      { request: "holding:1", points: ["a"], result: "response_timeout" },
      { request: "holding:2", points: ["a"], result: "not_tried" },
      { request: "holding:3", points: ["a"], result: "empty" },
      { request: "holding:4", points: ["a"], result: "split" },
    ];
    const lines = rawSection(
      block({
        groups: [
          { group: "main", started_at: "2026-12-12T09:00:05Z", error: null, requests },
          { group: "daily", started_at: null, error: null, requests: [] },
        ],
      }),
      [],
    );
    for (const expected of [
      "Gruppe main, gelesen 09:00:05 UTC",
      "Abfrage holding:30775 (6 Punkte): ok",
      "Abfrage holding:1 (1 Punkt): response_timeout",
      "Abfrage holding:2 (1 Punkt): nicht mehr versucht",
      "Abfrage holding:3 (1 Punkt): keine Werte",
      "Abfrage holding:4 (1 Punkt): geteilt",
      "Gruppe daily, noch nicht gelesen",
    ]) {
      expect(lines).toContain(expected);
    }
  });

  it("writes one line per kind of point", () => {
    expect(line({})).toBe("ac_power = 4320 W · holding 30775 ×2 (s32) · Rohwert 0x0000 0x10E0 · dekodiert 4320");
    expect(
      line({
        point: "grid_frequency",
        address: { table: "holding", address: 30803, width: 2 },
        decode: "u32",
        raw: [0, 5002],
        decoded: "5002",
        value: "5002",
        unit: "Hz",
        quality: "implausible",
        reason: "out_of_range",
      }),
    ).toBe("grid_frequency = 5002 Hz (out_of_range) · holding 30803 ×2 (u32) · Rohwert 0x0000 0x138A · dekodiert 5002");
    // many decimal places are no serial number
    expect(line({ raw: [0x3e97, 0xe169], decode: "f32", decoded: "0.29664162", value: "0.29664162", unit: "A" })).toContain("dekodiert 0.29664162");
    expect(
      line({
        point: "ac_power_sf",
        role: "helper",
        address: { table: "holding", address: 40084, width: 1 },
        decode: "s16",
        raw: [65534],
        decoded: "-2",
        value: "-2",
        unit: null,
      }),
    ).toBe("ac_power_sf · Hilfswert · holding 40084 (s16) · Rohwert 0xFFFE · dekodiert -2");
    expect(
      line({
        point: "dc_power",
        address: { table: "holding", address: 30795, width: 2 },
        raw: null,
        raw_kind: "none",
        decoded: null,
        value: null,
        quality: null,
      }),
    ).toBe("dc_power = – · holding 30795 ×2 (s32) · nicht gelesen");
    expect(
      line({ point: "power", role: "computed", raw: null, raw_kind: "none", value: "1250", refs: ["current", "voltage"] }),
    ).toBe("power = 1250 W · berechnet aus current, voltage");
    expect(
      line({
        point: "product_name",
        address: { table: "holding", address: 40030, width: 16 },
        decode: "string",
        raw: null,
        raw_kind: "text_withheld",
        value: "AB",
        unit: null,
      }),
    ).toBe("product_name · holding 40030 ×16 (string) · Rohwert nicht beigelegt (Text)");
    expect(line({ role: "postprocess" })).toContain("· vom Plugin nachbearbeitet");
  });

  it("writes the place and the raw value of the other addressings", () => {
    const path = line(
      {
        point: "energy_import",
        address: { request: "/pages/getinformation.php", path: "Zaehlerstand_Bezug.Stand180" },
        decode: "f64",
        raw: "12345.6",
        raw_kind: "number",
        value: "12345.6",
        unit: "kWh",
      },
      { addressing: "path" },
    );
    expect(path).toBe(
      "energy_import = 12345.6 kWh · Anfrage /pages/getinformation.php · Pfad Zaehlerstand_Bezug.Stand180 · Rohwert 12345.6",
    );
    const field = { raw: "230.0", raw_kind: "number" as const };
    expect(line({ ...field, address: { command: "QPIGS", field: 3, char: null } }, { addressing: "field" })).toContain(
      'QPIGS Feld 3 · Rohwert "230.0"',
    );
    expect(line({ ...field, address: { command: "QPIWS", field: 0, char: 2 } }, { addressing: "field" })).toContain(
      "QPIWS Feld 0 Zeichen 2",
    );
    expect(
      line(
        { address: { command: "90", offset: 4, width: 2 }, decode: "u16", raw: "0f3c", raw_kind: "bytes" },
        { addressing: "offset" },
      ),
    ).toContain("Daten-ID 90 Byte 4 ×2 (u16) · Rohwert 0F 3C · dekodiert 4320");
    expect(line({ raw: [true, false, true], raw_kind: "bits" })).toContain("Rohwert 1 0 1");
  });

  it("cuts a long raw value and says that the platform cut it", () => {
    const long = line({ raw: Array.from({ length: 20 }, () => 1) });
    expect(long).toContain(`Rohwert ${"0x0001 ".repeat(16)}… (+4)`);
    expect(line({ truncated: true })).toContain("(gekürzt)");
  });

  it("counts what was kept back", () => {
    expect(rawSection(block({ withheld: 1 }), []).at(-1)).toBe("1 Punkt aus Datenschutzgründen weggelassen.");
    expect(rawSection(block({ withheld: 2 }), []).at(-1)).toBe("2 Punkte aus Datenschutzgründen weggelassen.");
  });

  it("scrubs text raw values and request keys, but keeps a path of a web page", () => {
    const unknown = rawSection(
      block({
        addressing: "elsewhere",
        groups: [
          {
            group: "main",
            started_at: null,
            error: null,
            requests: [{ request: "host.example.com:502", points: ["ac_power"], result: "ok" }],
          },
        ],
        points: [point({ address: null, raw: "10.0.0.5", raw_kind: "text" })],
      }),
      [],
    ).join("\n");
    expect(unknown).not.toContain("host.example.com");
    expect(unknown).not.toContain("10.0.0.5");
    expect(unknown).toContain("[entfernt]");
    const path = rawSection(
      block({
        addressing: "path",
        groups: [
          {
            group: "main",
            started_at: null,
            error: null,
            requests: [{ request: "/pages/getinformation.php", points: ["a"], result: "ok" }],
          },
        ],
        points: [],
      }),
      [],
    ).join("\n");
    expect(path).toContain("/pages/getinformation.php");
    const named = rawSection(block({ points: [point({ raw: "Kellerdach", raw_kind: "text" })] }), ["Kellerdach"]);
    expect(named.join("\n")).not.toContain("Kellerdach");
  });
});

function input(raws?: RawValues | null): ProfileReportInput {
  return {
    plugin: "sma",
    profile: "sunny_boy",
    variant: "tcp",
    contentHash: "abc",
    programVersion: "0.4.0",
    pluginVersion: "1.0.0",
    model: "SB",
    firmware: "1.0",
    attachment: "network",
    points: [],
    warnings: [],
    verdict: "fails",
    note: "Notiz",
    date: "2026-12-12",
    raws,
  };
}

describe("the report with raw values", () => {
  it("is unchanged without them", () => {
    expect(buildReport(input(null))).toBe(buildReport(input(undefined)));
    expect(buildReport(input(null))).not.toContain("Rohdaten");
  });

  it("puts the section after the note, where the long parts go", () => {
    const text = buildReport(input({ kind: "profile", blocks: [block()] }));
    expect(text).toContain("Rohdaten (letzter Lesedurchlauf");
    expect(text.indexOf("Rohdaten")).toBeGreaterThan(text.indexOf("Anmerkung:"));
  });

  it.each<RawValues>([{ kind: "none" }, { kind: "profile", blocks: [block({ groups: [], points: [] })] }])(
    "says when there is no run: %j",
    (raws) => {
      expect(buildReport(input(raws))).toContain(
        "Kein Lesedurchlauf im Speicher (Gerät noch nicht gelesen oder nicht gestartet).",
      );
    },
  );

  it("is not empty when the device does not answer", () => {
    const silent = block({
      groups: [
        {
          group: "main",
          started_at: "2026-12-12T09:00:05Z",
          error: "response_timeout",
          requests: [
            { request: "holding:1", points: ["a"], result: "response_timeout" },
            { request: "holding:9", points: ["b"], result: "not_tried" },
          ],
        },
      ],
      points: [point({ point: "a", raw: null, raw_kind: "none", value: null, decoded: null, quality: null })],
    });
    const text = buildReport(input({ kind: "profile", blocks: [silent] }));
    expect(text).toContain("Gruppe main, gelesen 09:00:05 UTC, Fehler: response_timeout");
    expect(text).toContain("nicht mehr versucht");
    expect(text).toContain("nicht gelesen");
  });

  it("goes the way of a long report into the mail", () => {
    const big = block({ points: Array.from({ length: 60 }, (_, n) => point({ point: `p${n}` })) });
    const long = input({ kind: "profile", blocks: [big] });
    expect(mailFits(long)).toBe(false);
    expect(decodeURIComponent(mailtoLink(long))).toContain(PASTE_HINT);
  });
});

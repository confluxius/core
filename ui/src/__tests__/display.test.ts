import { describe, expect, it } from "vitest";
import { createTranslator } from "../i18n";
import de from "../locales/de.json";
import en from "../locales/en.json";
import { buildValues } from "../stores/display";
import type { DeviceRecord, EntityRecord, StateRecord } from "../stores/devices";
import { nth } from "./helpers";

const { t } = createTranslator({ de, en }, () => "de");

function device(points: string[] | null): DeviceRecord {
  return {
    uid: "d",
    integration: "x",
    device_key: "k",
    name: "Gerät",
    manufacturer: null,
    model: null,
    display: points === null ? null : { points, source: "plugin", available: [] },
  };
}
function ent(point: string, extra: Partial<EntityRecord> = {}): EntityRecord {
  return {
    uid: `u_${point}`,
    entity_id: `e.${point}`,
    device_uid: "d",
    point,
    name_key: point,
    entity_type: "sensor",
    unit: null,
    measurement_class: null,
    ...extra,
  };
}
function st(point: string, value: unknown, quality = "valid"): [string, StateRecord] {
  return [`u_${point}`, { entity_uid: `u_${point}`, value_type: "x", value, received_at: "2026-11-24T10:00:00Z", quality }];
}
const states = (...x: [string, StateRecord][]) => Object.fromEntries(x);

describe("buildValues", () => {
  const plugs = [0, 1, 2, 3].flatMap((i) => [
    ent(`relay_${i}`, { entity_type: "switch" }),
    ent(`power_${i}`, { unit: "W", name_text: `Leistung ${i}` }),
  ]);
  const plugStates = (second = "valid") =>
    states(
      ...[0, 1, 2, 3].flatMap((i) => [
        st(`relay_${i}`, i % 2 === 0),
        st(`power_${i}`, i === 1 ? 5 : 20, i === 1 ? second : "valid"),
      ]),
    );

  it("shows four plugs with their state and the sum of the power", () => {
    const points = ["relay_0", "relay_1", "relay_2", "relay_3", "sum:power"];
    const v = buildValues(device(points), plugs, plugStates(), t);
    expect(v.map((x) => x.text)).toEqual(["an", "aus", "an", "aus", "65"]);
    expect(v.map((x) => x.kind)).toEqual(["onoff", "onoff", "onoff", "onoff", "power"]);
    expect(v[4]).toMatchObject({ name: "Summe", unit: "W", key: "sum:power" });
  });

  it("omits the sum when a contributor is stale", () => {
    const v = buildValues(device(["sum:power"]), plugs, plugStates("stale"), t);
    expect(v).toEqual([]);
  });

  it("omits the sum with only one contributor", () => {
    const v = buildValues(device(["sum:power"]), [nth(plugs, 1)], states(st("power_0", 3)), t);
    expect(v).toEqual([]);
  });

  it("shows a relay without power as on", () => {
    const v = buildValues(device(["relay_0"]), [ent("relay_0", { entity_type: "switch" })], states(st("relay_0", true)), t);
    expect(v).toHaveLength(1);
    expect(v[0]).toMatchObject({ text: "an", kind: "onoff", state: "ok" });
  });

  it("shows a calibrated roller with position and movement", () => {
    const roller = [
      ent("roller_0_position", { unit: "%", name_key: "shelly.point.roller_position" }),
      ent("roller_0_state", { name_key: "shelly.point.roller_state" }),
    ];
    const v = buildValues(
      device(["roller_0_position", "roller_0_state"]),
      roller,
      states(st("roller_0_position", 35), st("roller_0_state", "close")),
      t,
    );
    expect(v.map((x) => [x.text, x.unit, x.kind])).toEqual([
      ["35", "%", "percent"],
      ["fährt zu", "", "movement"],
    ]);
  });

  it("shows an uncalibrated roller with the movement only", () => {
    const roller = [
      ent("roller_0_position", { unit: "%", name_key: "shelly.point.roller_position" }),
      ent("roller_0_state", { name_key: "shelly.point.roller_state" }),
    ];
    const v = buildValues(
      device(["roller_0_position", "roller_0_state"]),
      roller,
      states(st("roller_0_position", null), st("roller_0_state", "stop")),
      t,
    );
    expect(v.map((x) => x.text)).toEqual(["steht"]);
  });

  it("translates the codes of generation 1 and 2", () => {
    const cases: [string, string, string][] = [
      ["shelly.point.roller_state", "stop", "steht"],
      ["shelly.point.roller_state", "open", "fährt auf"],
      ["shelly.point.roller_state", "close", "fährt zu"],
      ["shelly.point.cover_state", "open", "offen"],
      ["shelly.point.cover_state", "closed", "zu"],
      ["shelly.point.cover_state", "opening", "fährt auf"],
      ["shelly.point.cover_state", "closing", "fährt zu"],
      ["shelly.point.cover_state", "stopped", "steht"],
      ["shelly.point.cover_state", "calibrating", "kalibriert"],
      ["shelly.point.cover_state", "weird", "weird"],
      ["roller_state", "stop", "steht"],
      ["cover_state", "stopped", "steht"],
    ];
    for (const [key, code, text] of cases) {
      const v = buildValues(device(["m"]), [ent("m", { name_key: key })], states(st("m", code)), t);
      expect(nth(v, 0).text).toBe(text);
    }
  });

  it("shows a position of 0 only when the value is really 0", () => {
    const e = [ent("roller_0_position", { unit: "%" })];
    const zero = buildValues(device(["roller_0_position"]), e, states(st("roller_0_position", 0)), t);
    expect(zero).toHaveLength(1);
    expect(zero[0]).toMatchObject({ text: "0", unit: "%", kind: "percent" });
    expect(buildValues(device(["roller_0_position"]), e, {}, t)).toEqual([]);
  });

  it("skips a point without entity", () => {
    const v = buildValues(device(["gone", "relay_0"]), [ent("relay_0", { entity_type: "switch" })], states(st("relay_0", false)), t);
    expect(v.map((x) => x.key)).toEqual(["relay_0"]);
  });

  it("marks a value of bad quality as stale", () => {
    const v = buildValues(device(["power_0"]), [ent("power_0", { unit: "W" })], states(st("power_0", 7, "stale")), t);
    expect(v[0]).toMatchObject({ state: "stale", text: "7" });
  });

  it("follows the basic rule without a display: power before energy", () => {
    const meter = [ent("e", { unit: "kWh" }), ent("p", { unit: "W" }), ent("q", { unit: "W" })];
    const s = states(st("e", "12.5"), st("p", "-1240"), st("q", "5"));
    const v = buildValues(device(null), meter, s, t);
    expect(v).toHaveLength(1);
    expect(v[0]).toMatchObject({ key: "p", text: "-1240", unit: "W", kind: "power" });
    const onlyEnergy = buildValues(device(null), meter, states(st("e", "12500")), t);
    expect(onlyEnergy[0]).toMatchObject({ text: "12500", unit: "kWh" });
  });

  it("gives nothing without display and without values", () => {
    expect(buildValues(device(null), [ent("x")], {}, t)).toEqual([]);
    expect(buildValues({ ...device(null), display: undefined }, [ent("x", { unit: "W" })], {}, t)).toEqual([]);
  });

  it("converts a kW contributor into W for the sum", () => {
    const e = [ent("a", { unit: "W" }), ent("b", { unit: "W" }), ent("c", { unit: "kW" })];
    const v = buildValues(device(["sum:power"]), e, states(st("a", 10), st("b", 20), st("c", 1.5)), t);
    expect(v[0]).toMatchObject({ text: "1530", unit: "W" });
  });

  it("ignores an orphaned entity: no value of its own, no hold-up of the sum", () => {
    const e = [ent("a", { unit: "W" }), ent("b", { unit: "W" }), ent("c", { unit: "W", orphaned: true })];
    const s = states(st("a", 10), st("b", 20), st("c", 5, "stale"));
    expect(buildValues(device(["sum:power"]), e, s, t)[0]).toMatchObject({ text: "30" });
    expect(buildValues(device(["c"]), e, s, t)).toEqual([]);
    expect(buildValues(device(null), [nth(e, 2), nth(e, 0)], s, t)[0]).toMatchObject({ key: "a" });
  });

  it("omits the sum when a contributor has no state or no value", () => {
    const e = [ent("a", { unit: "W" }), ent("b", { unit: "W" }), ent("c", { unit: "W" })];
    expect(buildValues(device(["sum:power"]), e, states(st("a", 1), st("b", 2)), t)).toEqual([]);
    expect(buildValues(device(["sum:power"]), e, states(st("a", 1), st("b", 2), st("c", null)), t)).toEqual([]);
  });

  it("reads a switch delivered as text or number", () => {
    const e = [ent("r", { entity_type: "switch" })];
    for (const [value, text] of [["on", "an"], [1, "an"], ["off", "aus"], [0, "aus"]] as const) {
      expect(nth(buildValues(device(["r"]), e, states(st("r", value)), t), 0).text).toBe(text);
    }
  });

  it("marks a relay of bad quality as stale", () => {
    const v = buildValues(device(["r"]), [ent("r", { entity_type: "switch" })], states(st("r", true, "stale")), t);
    expect(v[0]).toMatchObject({ kind: "onoff", state: "stale" });
  });
});

describe("incomplete values", () => {
  it("marks a substituted value as incomplete", () => {
    const ents = [ent("a", { unit: "W" }), ent("b", { unit: "W" })];
    const [key, record] = st("a", "1");
    const sts = states([key, { ...record, flags: ["substituted"] }], st("b", "2"));
    const v = buildValues(device(["a", "b"]), ents, sts, t);
    expect(v.map((x) => x.incomplete)).toEqual([true, false]);
  });
});

describe("choice values", () => {
  const mode = ent("mode", { entity_type: "text", value_texts: { battery: "Batterie" } });
  const shown = (value: unknown, e = mode) => buildValues(device(["mode"]), [e], states(st("mode", value)), t)[0];

  it("shows the text of a code", () => {
    expect(shown("battery")).toMatchObject({ text: "Batterie", kind: "text" });
  });

  it("a number with a text for its value shows the text", () => {
    const rate = ent("mode", { entity_type: "number", unit: "%", value_texts: { "255": "nicht begrenzt" } });
    expect(shown(255, rate)).toMatchObject({ text: "nicht begrenzt", unit: "", kind: "text" });
    expect(shown("255", rate)).toMatchObject({ text: "nicht begrenzt", unit: "", kind: "text" });
  });

  it("a number without a text for its value stays a number", () => {
    const rate = ent("mode", { entity_type: "number", unit: "%", value_texts: { "255": "nicht begrenzt" } });
    expect(shown(60, rate)).toMatchObject({ text: "60", unit: "%", kind: "number" });
  });

  it("a code with a text keeps the unit of its value", () => {
    const coded = ent("mode", { entity_type: "text", unit: "x", value_texts: { battery: "Batterie" } });
    expect(shown("battery", coded)).toMatchObject({ text: "Batterie", unit: "x", kind: "text" });
  });

  it("a power without a text for its value stays a power", () => {
    const power = ent("mode", { unit: "W", value_texts: { "255": "x" } });
    expect(shown(60, power)).toMatchObject({ text: "60", unit: "W", kind: "power" });
  });

  it("shows a code without a text as it is", () => {
    expect(shown("unknown_code")).toMatchObject({ text: "unknown_code", kind: "text" });
  });

  it("shows a value named like an object property as it is", () => {
    expect(shown("constructor")).toMatchObject({ text: "constructor", kind: "text" });
    expect(shown("toString", ent("mode", { entity_type: "text" }))).toMatchObject({ text: "toString" });
  });

  it("shows a message of the device as yes/no", () => {
    expect(shown(true, ent("mode", { value_texts: { true: "x" } }))).toMatchObject({ text: "ja", kind: "onoff" });
    expect(shown(false, ent("mode"))).toMatchObject({ text: "nein", kind: "onoff" });
  });

  it("keeps a switch and an input as on/off", () => {
    expect(shown(true, ent("mode", { entity_type: "switch" }))).toMatchObject({ text: "an" });
    expect(shown(false, ent("mode", { entity_type: "switch" }))).toMatchObject({ text: "aus" });
    expect(shown(true, ent("mode", { name_key: "shelly.point.input" }))).toMatchObject({ text: "an" });
  });
});

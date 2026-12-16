import { defined } from "./helpers";
import { describe, expect, it } from "vitest";
import { newValue, ownUid, type ValueDraft } from "../stores/computedDraft";
import { matches, sourceOptions } from "../stores/computedSources";
import type { DeviceRecord, EntityRecord, StateRecord } from "../stores/devices";

const device = (uid: string, name: string): DeviceRecord => ({
  uid, integration: "x", device_key: uid, name, manufacturer: null, model: null,
});
const entity = (uid: string, device_uid: string, extra: Partial<EntityRecord> = {}): EntityRecord => ({
  uid, entity_id: `sensor.${uid}`, device_uid, entity_type: "sensor", unit: "W",
  measurement_class: "power", point: uid, name_text: uid, ...extra,
});
const state = (uid: string, value: unknown, value_type = "decimal"): [string, StateRecord] => [
  uid, { entity_uid: uid, value_type, value, received_at: "2026-11-26T10:00:00Z", quality: "valid" },
];

const DEVICES = [device("d1", "WR1"), device("d2", "WR2"), device("computed:g", "Meine Werte")];

function options(entities: EntityRecord[], states: [string, StateRecord][] = [], draft: ValueDraft[] = [], self = "") {
  return sourceOptions(DEVICES, entities, Object.fromEntries(states), draft, "g", self, "Dieses Gerät");
}

describe("what can be a source", () => {
  it("only numbers can be chosen", () => {
    const found = options(
      [
        entity("power", "d1"),
        entity("limit", "d1", { entity_type: "number" }),
        entity("relay", "d1", { entity_type: "switch" }),
        entity("label", "d1", { entity_type: "text" }),
        entity("press", "d1", { entity_type: "button" }),
        entity("mode", "d1", { entity_type: "select" }),
        entity("flag", "d1"),
        entity("word", "d1"),
        entity("gone", "d1", { orphaned: true }),
        entity("off", "d1", { enabled: false }),
        entity("removed_device", "d9"),
      ],
      [state("power", "5"), state("flag", true, "bool"), state("word", "open", "text")],
    );
    expect(found.map((o) => o.uid)).toEqual(["power", "limit"]);
  });

  it("a sleeping value stays, without a number", () => {
    const found = options([entity("asleep", "d1"), entity("down", "d1")], [state("down", null, "none")]);
    expect(found.map((o) => [o.uid, o.value])).toEqual([["asleep", null], ["down", null]]);
  });

  it("own draft values come first, also unsaved ones, without the value itself", () => {
    const first = { ...newValue(), name: "Erster", unit: "kW" };
    const second = { ...newValue(), name: "Zweiter" };
    const found = options(
      [entity("power", "d1"), entity(ownUid("g", first.key), "computed:g")],
      [state(ownUid("g", first.key), "2")],
      [first, second],
      second.key,
    );
    expect(found.map((o) => [o.uid, o.device, o.name, o.own])).toEqual([
      [ownUid("g", first.key), "Dieses Gerät", "Erster", true],
      ["power", "WR1", "power", false],
    ]);
    expect(found[0]).toMatchObject({ value: "2", unit: "kW" });
  });

  it("a given name of an entity wins", () => {
    const found = options([entity("p", "d1", { name: "Dach Süd", name_text: "Leistung" })]);
    expect(defined(found[0]).name).toBe("Dach Süd");
  });

  it("search finds by device and value, every word", () => {
    const [one] = options([entity("p", "d2", { name_text: "Leistung gesamt" })]);
    expect(matches(defined(one), "")).toBe(true);
    expect(matches(defined(one), "wr2")).toBe(true);
    expect(matches(defined(one), "GESAMT wr2")).toBe(true);
    expect(matches(defined(one), "wr1")).toBe(false);
  });
});

import { describe, expect, it } from "vitest";
import type { StoredPoint } from "../api/types";
import { colourSlots, firstReading, fits, kindFound, kindOf } from "../readings";
import { entityRecord } from "./helpers";
import { rawPoint } from "./readingHelpers";

const cell = (n: number) => entityRecord({ entity_id: `sensor.cell_${n}`, entity_type: "sensor", unit: "V" });
const point = (value: unknown, value_type: string): StoredPoint => ({ t: "2026-12-28T10:00:00Z", value_type, value, quality: "valid" });
const plain = entityRecord({ entity_id: "sensor.capacity", entity_type: "sensor" });
const relay = (id: string) => entityRecord({ entity_id: id, entity_type: "switch" });
const mode = entityRecord({ entity_id: "select.mode", entity_type: "select" });

describe("the kind of a value", () => {
  it.each([
    ["number", cell(1)],
    ["counter", entityRecord({ entity_id: "sensor.e", entity_type: "sensor", unit: "kWh", value_behavior: "total_increasing" })],
    ["counter", entityRecord({ entity_id: "sensor.d", entity_type: "sensor", unit: "kWh", value_behavior: "total_resetting" })],
    ["number", entityRecord({ entity_id: "sensor.t", entity_type: "sensor", unit: "°C", value_behavior: "measurement" })],
    ["plain", plain],
    ["flag", relay("switch.a")],
    ["text", mode],
    ["text", entityRecord({ entity_id: "text.a", entity_type: "text" })],
    ["text", entityRecord({ entity_id: "sensor.code", entity_type: "sensor", value_texts: { "0": "Bereit" } })],
    ["number", entityRecord({ entity_id: "number.limit", entity_type: "number", unit: "%", value_texts: { "255": "Ohne" } })],
  ])("is %s", (kind, entity) => {
    expect(kindOf(entity)).toBe(kind);
  });

  it("of a value without a unit shows in what was stored", () => {
    expect(kindFound("plain", [point(null, "none"), point("an", "text")])).toBe("text");
    expect(kindFound("plain", [point(true, "bool")])).toBe("flag");
    expect(kindFound("plain", [point("3", "decimal")])).toBe("plain");
    expect(kindFound("plain", [point(null, "none")])).toBe("plain");
    expect(kindFound("number", [point("x", "text")])).toBe("number");
  });
});

describe("which values go into one chart", () => {
  it("takes the same unit and kind of one device", () => {
    expect(fits([cell(1)], cell(2))).toBe("ok");
    expect(fits([], cell(2))).toBe("ok");
    expect(fits([cell(1)], entityRecord({ entity_id: "sensor.t", entity_type: "sensor", unit: "°C" }))).toBe("different");
    expect(fits([cell(1)], { ...cell(2), device_uid: "other" })).toBe("different");
    expect(fits([relay("switch.a")], relay("switch.b"))).toBe("ok");
  });

  it("leaves numbers without a unit and texts alone", () => {
    expect(fits([cell(1)], plain)).toBe("alone");
    expect(fits([plain], cell(1))).toBe("alone");
    expect(fits([mode], relay("switch.a"))).toBe("alone");
    expect(fits([], plain)).toBe("ok");
  });

  it("ends at eight", () => {
    expect(fits([1, 2, 3, 4, 5, 6, 7, 8].map(cell), cell(9))).toBe("full");
  });
});

it("begins with the first value that has a unit", () => {
  const button = entityRecord({ entity_id: "button.a", entity_type: "button", unit: "V" });
  const gone = { ...cell(1), orphaned: true };
  expect(firstReading([button, gone, plain, cell(2)])?.entity_id).toBe("sensor.cell_2");
  expect(firstReading([button, plain])?.entity_id).toBe("sensor.capacity");
  expect(firstReading([button, gone])).toBeNull();
});

it("keeps the colour of a value when another one is taken away", () => {
  const all = ["a", "b", "c", "d", "e", "f", "g", "h", "i"];
  expect(colourSlots(["b", "c"], all)).toEqual([2, 3]);
  expect(colourSlots(["c"], all)).toEqual([3]);
  expect(colourSlots(["a", "i"], all)).toEqual([1, 2]); // the ninth takes the next free one
});

it("takes a sensor for text only when its numbers have words", () => {
  const sensor = (value_texts: Record<string, string>) => entityRecord({ entity_id: "sensor.x", unit: null, value_texts });
  expect(kindOf(sensor({}))).toBe("plain"); // the platform always sends the field
  expect(kindOf(sensor({ "0": "Aus", "3": "Laden" }))).toBe("text");
  // words for words: a number stays a number, and a stored word makes it a text
  const named = kindOf(sensor({ mpp: "MPP" }));
  expect(kindFound(named, [rawPoint(0, "3")])).toBe("plain");
  expect(kindFound(named, [rawPoint(0, "mpp", { value_type: "text" })])).toBe("text");
  expect(kindFound(kindOf(sensor({})), [rawPoint(0, true, { value_type: "bool" })])).toBe("flag");
});

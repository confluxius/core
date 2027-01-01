import { describe, expect, it } from "vitest";
import type { HistoryReply } from "../api/types";
import { barsOf, changesOf, gapLimit, lineOf, stretchesOf } from "../readingChart";
import { entityRecord, nth } from "./helpers";
import { dayDoc, rawPoint, rawReply, statItem, yearDoc } from "./readingHelpers";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DOC = dayDoc();
const MIDNIGHT = Date.parse(DOC.start);
const VOLT = entityRecord({ entity_id: "sensor.u", entity_type: "sensor", unit: "V" });
const every = (step: number, from = 0, to = 6 * HOUR): number[] => {
  const found: number[] = [];
  for (let at = from; at < to; at += step) found.push(MIDNIGHT + at);
  return found;
};
const line = (reply: HistoryReply) => lineOf(VOLT, "Spannung", reply, DOC);

describe("gaps of a line", () => {
  it("breaks the line where confluxius wrote nothing for two hours", () => {
    const times = [...every(10_000, 8 * HOUR, 9 * HOUR), ...every(10_000, 11 * HOUR, 12 * HOUR)];
    const { dots } = line(rawReply(times.map((t) => rawPoint(t, "230"))));
    const gaps = dots.filter((d) => d.y === null);
    expect(gaps).toHaveLength(1);
    expect(nth(gaps, 0).x).toBeGreaterThan(MIDNIGHT + 9 * HOUR - 10_000);
    expect(nth(gaps, 0).x).toBeLessThan(MIDNIGHT + 11 * HOUR);
  });

  it("keeps a line for a device that is read every 30 minutes", () => {
    const times = every(30 * MINUTE);
    expect(gapLimit(times, "raw", true)).toBe(90 * MINUTE);
    expect(line(rawReply(times.map((t) => rawPoint(t, "1")))).dots.every((d) => d.y !== null)).toBe(true);
  });

  it("has the least limits of the design", () => {
    expect(gapLimit(every(10_000), "raw", true)).toBe(15 * MINUTE);
    expect(gapLimit(every(10_000), "raw", false)).toBe(65 * MINUTE);
    expect(gapLimit([], "raw", true)).toBe(15 * MINUTE);
    expect(gapLimit([], "hour", true)).toBe(90 * MINUTE);
    expect(gapLimit([], "day", true)).toBe(36 * HOUR);
  });

  it("breaks at every value that is not valid", () => {
    const reply = rawReply([
      rawPoint(MIDNIGHT, "1"),
      rawPoint(MIDNIGHT + MINUTE, null, { quality: "unavailable" }),
      rawPoint(MIDNIGHT + 2 * MINUTE, "99999", { quality: "implausible" }),
      rawPoint(MIDNIGHT + 3 * MINUTE, "NaN"),
      rawPoint(MIDNIGHT + 4 * MINUTE, "2"),
    ]);
    expect(line(reply).dots.map((d) => d.y)).toEqual([1, null, null, null, 2]);
    expect(line(reply).band).toBeNull();
  });
});

describe("a line of statistics", () => {
  it("has a band from the lowest to the highest value, and gaps in both", () => {
    const at = (h: number) => nth(DOC.parts, h).key;
    const items = [0, 1, 4].map((h) => statItem(at(h), { mean: "3.2", minimum: "3.1", maximum: "3.3" }));
    const { dots, band } = line({ level: "hour", items });
    expect(dots.map((d) => d.y)).toEqual([3.2, 3.2, null, 3.2]);
    expect(band?.map((b) => [b.low, b.high])).toEqual([[3.1, 3.3], [3.1, 3.3], [null, null], [3.1, 3.3]]);
    expect(nth(dots, 0).x).toBe(MIDNIGHT + HOUR / 2); // the middle of the hour
  });

  it("puts the days of a year into their months", () => {
    const doc = yearDoc();
    const items = ["2026-06-30", "2026-07-01", "2026-07-02"].map((d) => statItem(d, { mean: "1" }));
    const { dots } = lineOf(VOLT, "U", { level: "day", items }, doc);
    const july = Date.parse(nth(doc.parts, 6).start);
    expect(dots.map((d) => (d.x - july) / HOUR)).toEqual([-12, 12, 36]);
  });
});

describe("the bars of a counter", () => {
  const energy = entityRecord({ entity_id: "sensor.e", unit: "Wh", value_behavior: "total_increasing" });
  it("has one per hour, 25 of them when the clock goes back, in kWh", () => {
    const doc = dayDoc("2026-10-24T22:00:00Z", "2026-10-25", 25);
    const items = [statItem(nth(doc.parts, 0).key, { increase: "1500" }), statItem(nth(doc.parts, 24).key, { increase: "0" })];
    const { values } = barsOf(energy, "Bezug", items, doc);
    expect(values).toHaveLength(25);
    expect([values[0], values[1], values[24]]).toEqual([1.5, null, 0]);
  });
});

it("has 23 bars when the clock goes forward, each at its hour", () => {
  const energy = entityRecord({ entity_id: "sensor.e", unit: "Wh", value_behavior: "total_increasing" });
  const doc = dayDoc("2026-03-28T23:00:00Z", "2026-03-29", 23);
  const items = [statItem("2026-03-29T01:00:00Z", { increase: "2000" }), statItem("2026-03-29T21:00:00Z", { increase: "1000" })];
  const { values } = barsOf(energy, "Bezug", items, doc);
  expect(values).toHaveLength(23);
  expect(values.flatMap((v, i) => (v === null ? [] : [[i, v]]))).toEqual([[2, 2], [22, 1]]);
});

describe("a switch over the day", () => {
  const flag = (t: number, value: boolean | null) =>
    rawPoint(MIDNIGHT + t, value, { value_type: "bool", quality: value === null ? "unavailable" : "valid" });
  it("is unknown before the first value and where the device was away", () => {
    const now = MIDNIGHT + 10 * HOUR;
    const found = stretchesOf([flag(HOUR, true), flag(2 * HOUR, true), flag(3 * HOUR, null), flag(4 * HOUR, false)], DOC, now);
    expect(found.map((s) => [(s.from - MIDNIGHT) / HOUR, s.state])).toEqual([
      [0, "unknown"], [1, "on"], [3, "unknown"], [4, "off"], [7, "unknown"],
    ]);
    expect(nth(found, 4).to).toBe(now);
  });
  it("ends with the period, and without values nothing is known", () => {
    expect(nth(stretchesOf([], DOC, MIDNIGHT + 99 * HOUR), 0)).toEqual({
      from: MIDNIGHT, to: Date.parse(DOC.end), state: "unknown",
    });
  });
});

describe("the changes of a text", () => {
  const mode = entityRecord({ entity_id: "sensor.mode", value_texts: { "1": "Laden" } });
  it("come newest first, each only once, in words", () => {
    const points = [
      rawPoint(MIDNIGHT, "1"), rawPoint(MIDNIGHT + HOUR, "1"), rawPoint(MIDNIGHT + 2 * HOUR, "2"),
      rawPoint(MIDNIGHT + 3 * HOUR, null, { quality: "unavailable" }),
    ];
    expect(changesOf(mode, points, DOC)).toEqual([
      { at: MIDNIGHT + 3 * HOUR, text: null, before: false },
      { at: MIDNIGHT + 2 * HOUR, text: "2", before: false },
      { at: MIDNIGHT, text: "Laden", before: false },
    ]);
  });
});

describe("values that are stored when they change", () => {
  it.each(["other", "energy"])("keep a line over a quiet night although they have a unit (%s)", (measurement_class) => {
    const va = entityRecord({ entity_id: "sensor.s", unit: "VA", measurement_class });
    const times = [...every(HOUR, 0, 7 * HOUR), ...every(MINUTE, 7 * HOUR, 16 * HOUR)];
    const { dots } = lineOf(va, "S", rawReply(times.map((t) => rawPoint(t, "0"))), DOC);
    expect(dots.filter((d) => d.y === null)).toEqual([]);
    const watt = entityRecord({ entity_id: "sensor.p", unit: "W", measurement_class: "power" });
    const power = lineOf(watt, "P", rawReply(times.map((t) => rawPoint(t, "0"))), DOC);
    expect(power.dots.some((d) => d.y === null)).toBe(true); // here an hour without a value is a gap
  });

  const early = MIDNIGHT - 10 * MINUTE;
  it("bring their state along into the period", () => {
    const on = [early, early + HOUR].map((t) => rawPoint(t, true, { value_type: "bool" }));
    expect(stretchesOf(on, DOC, MIDNIGHT + HOUR)).toEqual([{ from: MIDNIGHT, to: MIDNIGHT + HOUR, state: "on" }]);
  });
  it("are no change of a text at the first repetition", () => {
    const mode = entityRecord({ entity_id: "select.m", entity_type: "select" });
    const points = [early - MINUTE, early, early + HOUR].map((t, i) => rawPoint(t, i === 0 ? "boost" : "eco", { value_type: "text" }));
    expect(changesOf(mode, points, DOC)).toEqual([{ at: MIDNIGHT, text: "eco", before: true }]);
  });
  it("begin their line at the edge of the period", () => {
    const count = entityRecord({ entity_id: "sensor.n", unit: null });
    const points = [early - MINUTE, early, early + HOUR].map((t, i) => rawPoint(t, String(i)));
    expect(lineOf(count, "N", rawReply(points), DOC).dots).toEqual([{ x: MIDNIGHT, y: 1 }, { x: early + HOUR, y: 2 }]);
  });
});

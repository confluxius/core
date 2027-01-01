import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useReadings } from "../stores/readings";
import { useSession } from "../stores/session";
import { deviceRecord, entityRecord, nth, reply } from "./helpers";
import { dayDoc, rawPoint, rawReply, statItem, yearDoc } from "./readingHelpers";

const DEVICES = {
  items: [
    deviceRecord({ uid: "z", name: "Zähler" }),
    deviceRecord({ uid: "a", name: "Akku" }),
    deviceRecord({ uid: "alt", name: "Entfernt", orphaned: true }),
    deviceRecord({ uid: "leer", name: "Leer" }),
  ],
};
const ENTITIES = {
  items: [
    entityRecord({ entity_id: "sensor.u1", device_uid: "a", unit: "V" }),
    entityRecord({ entity_id: "sensor.cap", device_uid: "a" }),
    entityRecord({ entity_id: "sensor.va", device_uid: "a", unit: "VA", measurement_class: "other" }),
    entityRecord({ entity_id: "button.b", device_uid: "a", entity_type: "button" }),
    entityRecord({ entity_id: "sensor.e", device_uid: "z", unit: "kWh", value_behavior: "total_increasing" }),
    entityRecord({ entity_id: "sensor.alt", device_uid: "alt", unit: "V" }),
  ],
};
const DAY = dayDoc();
const RAW = rawReply([rawPoint(Date.parse(DAY.start), "3.2")]);
const STATS = { items: [statItem("2026-12-28", { mean: "3.2", minimum: "3.1", maximum: "3.3", increase: "4" })] };
type Answer = (url: string) => Response | Promise<Response>;

function store(answers: Record<string, Answer> = {}) {
  const asked: string[] = [];
  const all: Record<string, Answer> = {
    "/api/v1/devices": () => reply(200, DEVICES),
    "/api/v1/entities": () => reply(200, ENTITIES),
    "/api/v1/calendar": () => reply(200, DAY),
    "/api/v1/history/": () => reply(200, RAW),
    "/api/v1/statistics/": () => reply(200, STATS),
    ...answers,
  };
  vi.stubGlobal("fetch", vi.fn(async (raw: string) => {
    const url = decodeURIComponent(raw);
    asked.push(url);
    // the longest beginning that fits answers
    const key = Object.keys(all).filter((k) => url.startsWith(k)).sort((a, b) => b.length - a.length)[0];
    const answer = key === undefined ? undefined : all[key];
    if (answer === undefined) throw new Error(`unexpected request ${url}`);
    return answer(url);
  }));
  setActivePinia(createPinia());
  useSession().token = "tok";
  return { readings: useReadings(), asked, count: (part: string) => asked.filter((u) => u.includes(part)).length };
}
const settle = () => vi.advanceTimersByTimeAsync(0);
const offline: Answer = () => Promise.reject(new TypeError("offline"));

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  useReadings().stop();
  Object.defineProperty(document, "hidden", { configurable: true, value: false });
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the values of a period", () => {
  it("lists the devices that have values, by name", async () => {
    const { readings } = store();
    await readings.open("day", null, []);
    expect(readings.devices.map((d) => [d.name, d.entities.map((e) => e.entity_id)])).toEqual([
      ["Akku", ["sensor.u1", "sensor.cap", "sensor.va"]],
      ["Zähler", ["sensor.e"]],
    ]);
    expect(readings.listed).toBe(true);
  });

  it("asks for the course and the figures of a number within the bounds of the day", async () => {
    const { readings, asked } = store();
    await readings.open("day", "2026-12-28", ["sensor.u1"]);
    const bounds = "from=2026-12-27T23:00:00Z&to=2026-12-28T23:00:00Z";
    expect(asked).toContain("/api/v1/calendar?span=day&date=2026-12-28");
    expect(asked).toContain(`/api/v1/history/sensor.u1?${bounds}&max_points=1000`);
    expect(asked).toContain(`/api/v1/statistics/sensor.u1?period=day&${bounds}`);
    expect(nth(readings.results, 0)).toMatchObject({
      kind: "number", failed: null, summary: { minimum: 3.1, mean: 3.2, maximum: 3.3 },
    });
    expect(readings.loading).toBe(false);
  });

  it.each([["day", "hour"], ["month", "day"], ["year", "month"]] as const)(
    "asks for a counter over a %s by the %s", async (span, resolution) => {
      const doc = span === "year" ? yearDoc() : { ...DAY, span };
      const { readings, count } = store({
        "/api/v1/calendar": () => reply(200, doc),
        "/api/v1/history/": () => reply(200, { level: resolution, items: [statItem("a", { increase: "1.5" }), statItem("b", { increase: "2.5" })] }),
      });
      await readings.open(span, null, ["sensor.e"]);
      expect(count(`&resolution=${resolution}`)).toBe(1);
      expect(count("/statistics/")).toBe(0);
      expect(nth(readings.results, 0).summary?.increase).toBe(4);
    },
  );

  it("works out the figures of a month from its course instead of asking for them again", async () => {
    const items = [
      statItem("2026-12-01T00:00:00Z", { mean: "2", minimum: "1", maximum: "3", valid_seconds: 3600 }),
      statItem("2026-12-01T01:00:00Z", { mean: "5", minimum: "4", maximum: "6", valid_seconds: 1800 }),
    ];
    const { readings, count, asked } = store({
      "/api/v1/calendar": () => reply(200, { ...DAY, span: "month" }),
      "/api/v1/history/": () => reply(200, { level: "hour", items }),
    });
    await readings.open("month", null, ["sensor.va"]);
    expect(count("/statistics/")).toBe(0);
    expect(nth(readings.results, 0).summary).toEqual({ minimum: 1, mean: 3, maximum: 6, increase: null });
    // nothing from before the month may get into its figures
    expect(asked.find((url) => url.includes("/history/"))).toContain(`from=${DAY.start}&`);
  });

  it("asks for the figures of a month when only single values came", async () => {
    const { readings, count } = store({ "/api/v1/calendar": () => reply(200, { ...DAY, span: "month" }) });
    await readings.open("month", null, ["sensor.u1"]);
    expect(count("/statistics/")).toBe(1);
    expect(nth(readings.results, 0).summary?.mean).toBe(3.2);
  });

  it("asks no figures for a value without a unit, and knows its kind from what was stored", async () => {
    const { readings, count } = store({
      "/api/v1/history/": () => reply(200, rawReply([rawPoint(Date.parse(DAY.start), "an", { value_type: "text" })])),
    });
    await readings.open("day", null, ["sensor.cap"]);
    expect(count("/statistics/")).toBe(0);
    expect(nth(readings.results, 0)).toMatchObject({ kind: "text", summary: null });
  });

  it("asks for what was stored before the period when a value is only stored at a change", async () => {
    const { readings, asked } = store();
    await readings.open("day", null, ["sensor.cap"]);
    expect(asked).toContain("/api/v1/history/sensor.cap?from=2026-12-27T21:55:00Z&to=2026-12-28T23:00:00Z&max_points=5000");
  });

  it("shows the hours of a day whose single values are gone", async () => {
    const hours = { level: "hour", items: [statItem(nth(DAY.parts, 0).key, { mean: "3.2" })] };
    const { readings } = store({
      "/api/v1/history/": (url) => reply(200, url.includes("resolution=hour") ? hours : rawReply([])),
    });
    await readings.open("day", null, ["sensor.u1"]);
    expect(nth(readings.results, 0).reply).toEqual(hours);
    const none = store({
      "/api/v1/history/": (url) => (url.includes("resolution=hour") ? reply(503, { error: { code: "x" } }) : reply(200, rawReply([]))),
    });
    await none.readings.open("day", null, ["sensor.u1"]);
    expect(nth(none.readings.results, 0)).toMatchObject({ failed: null, reply: { level: "raw", points: [] } });
  });

  it("never lets late values replace the period that was opened after it", async () => {
    const waiting: ((r: Response) => void)[] = [];
    let hold = true;
    const { readings } = store({
      "/api/v1/history/": () => (hold ? new Promise<Response>((done) => waiting.push(done)) : reply(200, RAW)),
    });
    const late = readings.open("day", "2026-12-20", ["sensor.u1"]);
    await settle();
    hold = false;
    await readings.open("day", "2026-12-28", ["sensor.u1"]);
    nth(waiting, 0)(reply(200, rawReply([])));
    await late;
    expect(nth(readings.results, 0).reply).toEqual(RAW);
  });

  it("shows the others when one value cannot be read, and the course without its figures", async () => {
    const { readings } = store({
      "/api/v1/history/sensor.e": () => reply(503, { error: { code: "statistics_unavailable" } }),
      "/api/v1/statistics/": () => reply(503, { error: { code: "statistics_unavailable" } }),
    });
    await readings.open("day", null, ["sensor.e", "sensor.u1"]);
    expect(readings.results.map((r) => [r.failed, r.reply === null, r.summary])).toEqual([
      ["unavailable", true, null],
      [null, false, null],
    ]);
  });

  it("never lets a late answer replace the period that was opened after it", async () => {
    const waiting: ((r: Response) => void)[] = [];
    const { readings } = store({
      "/api/v1/calendar?span=day&date=2026-12-20": () => new Promise((done) => waiting.push(done)),
    });
    const late = readings.open("day", "2026-12-20", ["sensor.u1"]);
    await settle();
    await readings.open("day", "2026-12-28", ["sensor.u1"]);
    nth(waiting, 0)(reply(200, { ...DAY, date: "2026-12-20" }));
    await late;
    expect(readings.calendar?.date).toBe("2026-12-28");
    expect(readings.results).toHaveLength(1);
  });

  it("goes to today when there is no such day", async () => {
    const { readings } = store({
      "/api/v1/calendar?span=day&date=": () => reply(422, { error: { code: "invalid_parameter" } }),
    });
    await readings.open("day", "2027-01-01", []);
    expect(readings.calendar?.date).toBe("2026-12-28");
  });

  it("names what is gone and asks nothing for it", async () => {
    const { readings, count } = store();
    await readings.open("day", null, ["sensor.weg", "sensor.alt", "sensor.u1"]);
    expect(readings.missing).toEqual(["sensor.weg", "sensor.alt"]);
    expect(readings.results.map((r) => r.entity.entity_id)).toEqual(["sensor.u1"]);
    expect(count("/history/")).toBe(1);
  });
});

describe("keeping up", () => {
  const today = () => reply(200, { ...DAY, today: "2026-12-28" });

  it("reads the period of today every minute and keeps the curves until the answer", async () => {
    let hold = false;
    const { readings, count } = store({
      "/api/v1/calendar": today,
      "/api/v1/history/": () => (hold ? new Promise<Response>(() => {}) : reply(200, RAW)),
    });
    readings.start();
    await readings.open("day", null, ["sensor.u1"]);
    hold = true;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(count("/history/")).toBe(2);
    expect(readings.results).toHaveLength(1);
    expect(readings.loading).toBe(false);
  });

  it("reads a finished period once, and nothing while the page is hidden", async () => {
    const { readings, count } = store();
    readings.start();
    await readings.open("day", "2026-12-28", ["sensor.u1"]);
    await vi.advanceTimersByTimeAsync(180_000);
    expect(count("/history/")).toBe(1);

    const other = store({ "/api/v1/calendar": today });
    other.readings.start();
    await other.readings.open("day", null, ["sensor.u1"]);
    Object.defineProperty(document, "hidden", { configurable: true, value: true });
    await vi.advanceTimersByTimeAsync(180_000);
    expect(other.count("/history/")).toBe(1);
  });

  it("takes the curves away when the connection is lost, and tries again", async () => {
    let down = false;
    const { readings } = store({ "/api/v1/calendar": (url) => (down ? offline(url) : today()) });
    readings.start();
    await readings.open("day", null, ["sensor.u1"]);
    down = true;
    await vi.advanceTimersByTimeAsync(60_000);
    expect([readings.failed, readings.results.length]).toEqual(["lost", 0]);
    down = false;
    await vi.advanceTimersByTimeAsync(60_000);
    expect([readings.failed, readings.results.length]).toEqual([null, 1]);
  });

  it("tries again when the list of devices could not be read", async () => {
    let down = true;
    const { readings } = store({ "/api/v1/entities": (url) => (down ? offline(url) : reply(200, ENTITIES)) });
    readings.start();
    await readings.open("day", "2026-12-28", ["sensor.u1"]);
    expect([readings.failed, readings.listed, readings.missing]).toEqual(["lost", false, []]);
    down = false;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(readings.results).toHaveLength(1);
  });
});

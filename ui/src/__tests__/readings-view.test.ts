import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import type { HistoryReply } from "../api/types";
import { createAppRouter } from "../router";
import { useEnergy } from "../stores/energy";
import { useReadings } from "../stores/readings";
import { useSession } from "../stores/session";
import { language } from "../text";
import EnergyView from "../views/EnergyView.vue";
import { energyDoc, energyNow } from "./energyHelpers";
import { deviceRecord, entityRecord, nth, reply, START } from "./helpers";
import { dayDoc, rawPoint, rawReply, statItem } from "./readingHelpers";

const DAY = { ...dayDoc(), today: "2026-12-29" };
const T0 = Date.parse(DAY.start);
const HOUR = 3_600_000;
const cells = Array.from({ length: 9 }, (_, i) =>
  entityRecord({ entity_id: `sensor.cell_${i + 1}`, device_uid: "akku", unit: "V", name_text: `Zelle ${i + 1}` }),
);
const ENTITIES = [
  ...cells,
  entityRecord({ entity_id: "sensor.temp", device_uid: "akku", unit: "°C", name_text: "Temperatur" }),
  entityRecord({ entity_id: "sensor.cap", device_uid: "akku", name_text: "Kapazität" }),
  entityRecord({ entity_id: "sensor.energy", device_uid: "netz", unit: "Wh", value_behavior: "total_increasing", name_text: "Bezug" }),
  entityRecord({ entity_id: "switch.relay", device_uid: "netz", entity_type: "switch", name_text: "Relais" }),
  entityRecord({ entity_id: "select.mode", device_uid: "netz", entity_type: "select", name_text: "Modus" }),
];
const HISTORY: Record<string, HistoryReply> = {
  "sensor.energy": { level: "hour", items: [statItem(nth(DAY.parts, 9).key, { increase: "4200" })] },
  "switch.relay": rawReply([
    rawPoint(T0 + 8 * HOUR, true, { value_type: "bool" }), rawPoint(T0 + 9 * HOUR, false, { value_type: "bool" }),
  ]),
  "select.mode": rawReply([rawPoint(T0 + HOUR, "eco", { value_type: "text" }), rawPoint(T0 + 2 * HOUR, "boost", { value_type: "text" })]),
};

async function open(path: string, options: { devices?: unknown[]; role?: "viewer" | "operator"; history?: Record<string, HistoryReply> } = {}) {
  const asked: string[] = [];
  const devices = options.devices ?? [deviceRecord({ uid: "akku", name: "Akku 1" }), deviceRecord({ uid: "netz", name: "Zähler" })];
  const history = { ...HISTORY, ...options.history };
  vi.stubGlobal("fetch", vi.fn(async (raw: string) => {
    const url = decodeURIComponent(raw);
    asked.push(url);
    const [route = "", query = ""] = url.replace("/api/v1/", "").split("?");
    const id = route.split("/")[1] ?? "";
    if (route === "ui/start") return reply(200, START);
    if (route === "devices") return reply(200, { items: devices });
    if (route === "entities") return reply(200, { items: ENTITIES });
    if (route === "calendar") {
      const date = new URLSearchParams(query).get("date");
      return reply(200, date === null ? { ...DAY, date: DAY.today } : { ...DAY, date });
    }
    if (route.startsWith("history/")) return reply(200, history[id] ?? rawReply([rawPoint(T0, "3.28"), rawPoint(T0 + 60_000, "3.29")]));
    if (route.startsWith("statistics/")) {
      return reply(200, { items: [statItem("2026-12-28", { minimum: "3.277", mean: "3.2841", maximum: "3.295", increase: id === "sensor.energy" ? "4200" : null })] });
    }
    if (route === "balance/view") return reply(200, energyDoc());
    if (route === "balance/now") return reply(200, energyNow({}));
    return reply(503, { error: { code: "setup_unavailable" } });
  }));
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  useSession().role = options.role ?? "operator";
  const router = createAppRouter(createMemoryHistory());
  await router.push(path);
  await router.isReady();
  const replaced = vi.spyOn(router, "replace");
  const wrapper = mount(EnergyView, { global: { plugins: [pinia, router], stubs: { EnergyChart: true, ReadingChart: true } } });
  await flushPromises();
  const at = (name: string) => wrapper.get(`[data-test='${name}']`);
  const has = (name: string) => wrapper.find(`[data-test='${name}']`).exists();
  const click = async (name: string) => {
    await at(name).trigger("click");
    await flushPromises();
  };
  return { wrapper, asked, router, replaced, at, has, click };
}
const READINGS = "/auswertung?zeige=messwerte&ansicht=tag&datum=2026-12-28&werte=";

beforeEach(() => {
  language.value = "de";
});
afterEach(() => {
  useEnergy().stop();
  useReadings().stop();
  vi.unstubAllGlobals();
});

describe("the two views", () => {
  it("opens the balance first and keeps the period when it changes", async () => {
    const { at, click, router, asked, has } = await open("/auswertung?ansicht=tag&datum=2026-12-20");
    expect(at("show-balance").attributes("aria-pressed")).toBe("true");
    expect(has("reading-device")).toBe(false);
    await click("show-readings");
    expect(router.currentRoute.value.query).toMatchObject({ zeige: "messwerte", ansicht: "tag", datum: "2026-12-20" });
    expect(asked).toContain("/api/v1/calendar?span=day&date=2026-12-20");
    await click("show-balance");
    expect(router.currentRoute.value.query).toMatchObject({ ansicht: "tag", datum: "2026-12-20" });
    expect(router.currentRoute.value.query.zeige).toBeUndefined();
  });

  it("does not work out the balance for the readings", async () => {
    const { asked } = await open(`${READINGS}sensor.cell_1`);
    expect(asked.filter((url) => url.includes("/balance"))).toEqual([]);
  });

  it("stops asking for the balance once the readings are shown", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      const { asked, click } = await open("/auswertung");
      const balance = () => asked.filter((url) => url.includes("/balance")).length;
      const first = balance();
      await vi.advanceTimersByTimeAsync(120_000);
      expect(balance()).toBeGreaterThan(first);
      await click("show-readings");
      const before = balance();
      await vi.advanceTimersByTimeAsync(600_000);
      expect(balance()).toBe(before);
    } finally {
      vi.useRealTimers();
    }
  });

  it("pages back freely and leaves today out of the address", async () => {
    const { click, router, at } = await open(`${READINGS}sensor.cell_1`);
    await click("next");
    expect(router.currentRoute.value.query.datum).toBeUndefined();
    expect(at("next").attributes("disabled")).toBeDefined();
    await click("previous");
    expect(router.currentRoute.value.query.datum).toBe("2026-12-28");
  });
});

describe("choosing values", () => {
  it("begins with the first value without a step in the history", async () => {
    const { router, replaced } = await open("/auswertung?zeige=messwerte");
    expect(router.currentRoute.value.query.werte).toBe("sensor.cell_1");
    expect(replaced).toHaveBeenCalledTimes(1);
  });

  it("offers what fits to tick and everything else to change to", async () => {
    const { at, has, click, router } = await open(`${READINGS}sensor.cell_1`);
    expect(at("reading-sensor.cell_1").attributes("disabled")).toBeDefined(); // the last one stays
    expect(has("reading-sensor.temp")).toBe(false);
    await at("reading-sensor.cell_2").setValue(true);
    await flushPromises();
    expect(router.currentRoute.value.query.werte).toBe("sensor.cell_1,sensor.cell_2");
    expect(at("reading-sensor.cell_1").attributes("disabled")).toBeUndefined();
    await click("reading-only-sensor.temp");
    expect(router.currentRoute.value.query.werte).toBe("sensor.temp");
    await click("reading-only-sensor.cap");
    expect(has("reading-sensor.temp")).toBe(false); // a number without a unit stands alone
  });

  it("keeps the keyboard at the values after a change to another one", async () => {
    const { wrapper, click } = await open(`${READINGS}sensor.cell_1`);
    document.body.append(wrapper.element);
    await click("reading-only-sensor.temp");
    expect(document.activeElement).toBe(wrapper.get("fieldset").element);
    wrapper.element.remove();
  });

  it("offers no year for what is only kept for some days", async () => {
    const { has, click, router, at } = await open(`${READINGS}sensor.cell_1`);
    expect(has("span-year")).toBe(true);
    await click("span-year");
    await click("reading-only-sensor.cap");
    // a year cannot stay: the month of today has the last days in it
    expect(router.currentRoute.value.query).toEqual({ zeige: "messwerte", ansicht: "monat", werte: "sensor.cap" });
    expect([has("span-year"), has("span-month")]).toEqual([false, true]);
    await at("reading-device").setValue("netz");
    await flushPromises();
    expect(has("span-year")).toBe(true); // a counter has its years
  });

  it("ends at eight", async () => {
    const eight = cells.slice(0, 8).map((e) => e.entity_id).join(",");
    const { at } = await open(READINGS + eight);
    expect(at("reading-sensor.cell_9").attributes("disabled")).toBeDefined();
    expect(at("readings-full").text()).toContain("Höchstens 8 Werte");
  });

  it("changes to the first value of another device", async () => {
    const { at, router } = await open(`${READINGS}sensor.cell_1`);
    await at("reading-device").setValue("netz");
    await flushPromises();
    expect(router.currentRoute.value.query.werte).toBe("sensor.energy");
  });

  it("says what is gone and stays usable", async () => {
    const { at, router } = await open(`${READINGS}sensor.weg`);
    expect(at("readings-missing").text()).toBe("Diesen Wert gibt es nicht mehr: sensor.weg");
    await at("reading-device").setValue("akku");
    await flushPromises();
    expect(router.currentRoute.value.query.werte).toBe("sensor.cell_1");
  });

  it("leads to the devices when there is nothing yet, also for a viewer", async () => {
    const { at, has } = await open("/auswertung?zeige=messwerte", { devices: [], role: "viewer" });
    expect(at("readings-none").get("a").attributes("href")).toBe("/geraete");
    expect(has("reading-device")).toBe(false);
  });
});

describe("what is shown", () => {
  it("has the figures of a number under its course", async () => {
    const { at, has } = await open(`${READINGS}sensor.cell_1`);
    expect(at("reading-summary").text()).toBe("Zelle 1: kleinster 3,277 V · Mittel 3,284 V · größter 3,295 V");
    expect(has("reading-limited")).toBe(false);
  });

  it("counts a counter in kWh, also as a table", async () => {
    const { at, wrapper } = await open(`${READINGS}sensor.energy`);
    expect(at("reading-summary").text()).toBe("Bezug: zusammen 4,2 kWh");
    const rows = wrapper.findAll("[data-test='reading-table'] tbody tr");
    expect(rows).toHaveLength(24);
    expect(nth(rows, 9).text()).toBe("09:00 – 10:004,2");
    expect(nth(rows, 10).text()).toContain("–");
  });

  it("shows a switch as a lane and in words", async () => {
    const { at } = await open(`${READINGS}switch.relay`);
    const parts = at("lane-switch.relay").findAll(".lane span");
    expect(parts.map((p) => p.classes()[0])).toEqual(["unknown", "on", "off", "unknown"]);
    expect(nth(parts, 1).attributes("style")).toContain("width: 4.16");
    expect(at("reading-list").text()).toContain("08:00 bis 09:00: an");
    expect(at("reading-list").text()).toContain("00:00 bis 08:00: unbekannt");
    expect(at("reading-limited").text()).toContain("7 Tage");
  });

  it("lists the changes of a text, the newest 200 on top", async () => {
    const { at } = await open(`${READINGS}select.mode`);
    const rows = () => at("reading-changes").findAll("tbody tr");
    expect(rows().map((r) => r.text())).toEqual(["02:00boost", "01:00eco"]);
    const many = Array.from({ length: 250 }, (_, i) => rawPoint(T0 + i * 60_000, `m${i}`, { value_type: "text" }));
    const other = await open(`${READINGS}select.mode`, { history: { "select.mode": rawReply(many) } });
    expect(other.at("reading-changes").findAll("tbody tr")).toHaveLength(200);
    expect(other.at("reading-newest").text()).toBe("Die 200 neuesten Änderungen");
  });

  it("says so when changes were left out", async () => {
    const points = [rawPoint(T0 + HOUR, true, { value_type: "bool" })];
    const { at } = await open(`${READINGS}switch.relay`, { history: { "switch.relay": { level: "raw", thinned: true, points } } });
    expect(at("reading-thinned").text()).toContain("zu viele Änderungen");
    expect((await open(`${READINGS}switch.relay`)).has("reading-thinned")).toBe(false);
  });

  it("tells a text that was there before from a change", async () => {
    const points = [rawPoint(T0 - 60_000, "eco", { value_type: "text" }), rawPoint(T0 + HOUR, "eco", { value_type: "text" })];
    const { at } = await open(`${READINGS}select.mode`, { history: { "select.mode": rawReply(points) } });
    expect(at("reading-changes").findAll("tbody tr").map((r) => r.text())).toEqual(["schon vorhereco"]);
  });

  it("says when a period has no values", async () => {
    const { at, has } = await open(`${READINGS}sensor.cell_1`, { history: { "sensor.cell_1": rawReply([]) } });
    expect(at("reading-empty").text()).toBe("Für diesen Zeitraum gibt es keine Werte.");
    expect(has("reading-summary")).toBe(false);
  });
});

import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { changedEntities, rolePoints, rolesForEntity } from "../components/roles";
import { storageChart } from "../energyChart";
import { useEnergy } from "../stores/energy";
import { useSession } from "../stores/session";
import { useStorages } from "../stores/storages";
import { flowText } from "../storageText";
import { language, t } from "../text";
import EnergyView from "../views/EnergyView.vue";
import { energyDoc, energyNow } from "./energyHelpers";
import { mockApi, reply, START, type Routes } from "./helpers";
import { curveDoc, curveItem, storage, storages } from "./storageHelpers";

const VIEW = "GET /api/v1/balance/view";
const NOW = "GET /api/v1/storages";
const CURVE = "GET /api/v1/storages/curve";
const GROUP = {
  instance: "bank", level: "ok", level_since: null, reference_name: "SmartShunt", reference: "81.0",
} as const;

async function open(routes: Routes = {}, path = "/auswertung", role: "viewer" | "operator" = "operator") {
  const api = mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/devices": reply(200, { items: [] }),
    "GET /api/v1/balance/now": reply(200, energyNow({})),
    [`${VIEW}?span=day`]: reply(200, energyDoc()),
    [NOW]: reply(200, storages()),
    [CURVE]: reply(200, curveDoc()),
    ...routes,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  useSession().role = role;
  const router = createAppRouter(createMemoryHistory());
  await router.push(path);
  await router.isReady();
  const wrapper = mount(EnergyView, { global: { plugins: [pinia, router], stubs: { EnergyChart: true } } });
  await flushPromises();
  return { wrapper, api };
}
type Wrapper = Awaited<ReturnType<typeof open>>["wrapper"];
const at = (wrapper: Wrapper, name: string) => wrapper.get(`[data-test='${name}']`);
const has = (wrapper: Wrapper, name: string) => wrapper.find(`[data-test='${name}']`).exists();
const shown = async (extra: Parameters<typeof storage>[0]) =>
  at((await open({ [NOW]: reply(200, storages([storage(extra)])) })).wrapper, "storage").text();

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-27T13:05:00Z") });
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  useEnergy().stop();
  useStorages().stop();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the storage on the energy page", () => {
  it("shows how full it is and what flows", async () => {
    const text = await shown({});
    expect(text).toContain("Victron-Speicher");
    expect(text).toContain("68 %");
    expect(text).toContain("lädt mit 850 W · 272 von 400 Ah");
    expect(text).not.toContain("Stand ");
  });

  it("leaves out only what is not known", async () => {
    const without = await shown({ power_w: null });
    expect(without).toContain("272 von 400 Ah");
    expect(without).not.toContain("·");
    const alone = await shown({ remaining: "70", capacity: null });
    expect(alone).toContain("lädt mit 850 W");
    expect(alone).not.toContain("Ah");
  });

  it("never shows a missing state of charge as a number", async () => {
    const { wrapper } = await open({ [NOW]: reply(200, storages([storage({ soc: null, power_w: null, remaining: null, group: GROUP })])) });
    expect(at(wrapper, "storage").text()).toContain("nicht verfügbar");
    expect(at(wrapper, "storage").text()).not.toContain("%");
    expect(has(wrapper, "storage-bar")).toBe(false);
    expect(at(wrapper, "storage-group").attributes("href")).toContain("/bank");
  });

  it("tells the time of an older value", async () => {
    expect(await shown({ measured_at: "2026-12-27T13:02:59Z" })).toMatch(/Stand \d\d:02 Uhr/);
    expect(await shown({ measured_at: "2026-12-27T13:03:00Z" })).not.toContain("Stand ");
  });

  it("mentions the shunt only when something is wrong", async () => {
    expect(await shown({ group: GROUP })).not.toContain("SmartShunt");
    const text = await shown({ group: { ...GROUP, level: "warning", level_since: "2026-12-27T13:00:00Z" } });
    expect(text).toMatch(/SmartShunt 81 % · Warnung seit \d\d:00 Uhr/);
  });

  it("asks to choose instead of guessing", async () => {
    const found = reply(200, storages([], { candidates: 2, suggest_group: true }));
    const { wrapper } = await open({ [NOW]: found });
    expect(at(wrapper, "storage-choose").text()).toContain("Mehrere Geräte");
    expect(at(wrapper, "storage-choose").html()).toContain("/geraete/batteriegruppe/neu");
    const viewer = await open({ [NOW]: found }, "/auswertung", "viewer");
    expect(at(viewer.wrapper, "storage-choose").find("a").exists()).toBe(false);
    const plain = await open({ [NOW]: reply(200, storages([], { candidates: 2 })) });
    expect(at(plain.wrapper, "storage-choose").html()).not.toContain("batteriegruppe");
  });

  it("says that the balance does not know of it", async () => {
    const { wrapper } = await open({ [NOW]: reply(200, storages([storage()], { counted: false })) });
    expect(at(wrapper, "storage-uncounted").text()).toContain("Bilanz");
    expect(has((await open()).wrapper, "storage-uncounted")).toBe(false);
  });

  it("shows two storages side by side", async () => {
    const two = [storage(), storage({ entity_id: "sensor.b", name: "Garage" })];
    const { wrapper } = await open({ [NOW]: reply(200, storages(two)) });
    expect(wrapper.findAll("[data-test='storage']")).toHaveLength(2);
  });

  it("does not depend on the balance", async () => {
    const { wrapper } = await open({ [`${VIEW}?span=day`]: reply(503, { error: { code: "statistics_unavailable" } }) });
    expect(at(wrapper, "storage").text()).toContain("68 %");
    expect(has(wrapper, "charge")).toBe(true);
  });

  it("is absent without a storage", async () => {
    const { wrapper } = await open({ [NOW]: reply(200, storages([])), [CURVE]: reply(200, curveDoc([])) });
    for (const name of ["storage", "storage-choose", "charge"]) expect(has(wrapper, name)).toBe(false);
  });

  it("belongs to today; another day has only its curve", async () => {
    const past = await open({
      [`${VIEW}?span=day&date=2026-12-20`]: reply(200, energyDoc({ date: "2026-12-20" })),
      [`${CURVE}?date=2026-12-20`]: reply(200, curveDoc([curveItem({ values: [], lowest: null, highest: null })], { date: "2026-12-20" })),
    }, "/auswertung?ansicht=tag&datum=2026-12-20");
    expect(has(past.wrapper, "storage")).toBe(false);
    expect(at(past.wrapper, "charge").text()).toContain("Für diesen Tag gibt es keinen Ladezustand.");
    const month = await open({ [`${VIEW}?span=month`]: reply(200, energyDoc({ span: "month", date: "2026-12-01" })) }, "/auswertung?ansicht=monat");
    expect(has(month.wrapper, "storage") || has(month.wrapper, "charge")).toBe(false);
    expect(month.api.calls.some((c) => c.key.includes("storages"))).toBe(false);
  });
});

describe("the curve of the state of charge", () => {
  it("tells the lowest and the highest", async () => {
    const { wrapper } = await open();
    expect(at(wrapper, "charge-range").text()).toBe("Niedrigster Stand 23 % um 06:45 Uhr, höchster 97 % um 14:15 Uhr.");
    expect(at(wrapper, "charge").text()).not.toContain("Victron-Speicher"); // the only one
    expect(at(wrapper, "charge-table").text()).toContain("Ladezustand (%)");
  });

  it("tells a level that never moved", async () => {
    const still = { value: "50", at: "2026-12-26T23:00:00+00:00" };
    const { wrapper } = await open({ [CURVE]: reply(200, curveDoc([curveItem({ lowest: still, highest: still })])) });
    expect(at(wrapper, "charge-range").text()).toBe("Der Stand blieb bei 50 %.");
  });

  it("names the curves of two storages", async () => {
    const two = [curveItem(), curveItem({ entity_id: "sensor.b", name: "Garage" })];
    const { wrapper } = await open({ [CURVE]: reply(200, curveDoc(two)) });
    expect(at(wrapper, "charge").text()).toContain("Victron-Speicher");
    expect(at(wrapper, "charge").text()).toContain("Garage");
  });

  it("covers the whole day, also what is still to come", () => {
    const model = storageChart(curveDoc(), curveItem(), "de");
    expect(model?.points).toHaveLength(96);
    expect(model?.points[27]?.label).toBe("06:45");
    expect(model?.series[0]?.values.slice(0, 4)).toEqual([40, null, 23, null]);
    expect(model?.unit).toBe("%");
    const days = [["2027-03-28", "2027-03-27T23:00:00Z", 92], ["2027-10-31", "2027-10-30T22:00:00Z", 100]] as const;
    for (const [date, start, count] of days) {
      expect(storageChart(curveDoc([], { date, start }), curveItem(), "de")?.points).toHaveLength(count);
    }
    expect(storageChart(curveDoc(), curveItem({ slot_seconds: 3600 }), "de")?.points).toHaveLength(24);
    expect(storageChart(curveDoc(), curveItem({ values: [] }), "de")).toBeNull();
  });
});

describe("the texts and roles of a storage", () => {
  it("names the direction, and rest below 10 W", () => {
    expect(flowText("850", "de")).toBe("lädt mit 850 W");
    expect(flowText("-1200", "de")).toBe("entlädt mit 1,2 kW");
    for (const little of ["0", "9.9", "-9.9"]) expect(flowText(little, "de")).toBe("ruht");
    expect(flowText("-10", "de")).toBe("entlädt mit 10 W");
    expect(flowText(null, "de")).toBeNull();
  });

  it("goes back to the choice of the platform without the role", () => {
    const stored = { soc: { role: "battery_level" }, power: { role: "battery_power" } };
    expect(changedEntities(stored, { soc: "none" })).toEqual({ power: { role: "battery_power" } });
    const more = { role: "battery_level", schedules: 1 };
    expect(changedEntities({ soc: more }, { soc: "none" })).toEqual({ soc: { schedules: 1 } });
    // elsewhere "none" is a choice of its own: it takes away the role of the profile
    expect(changedEntities(stored, { power: "none" })).toEqual({ soc: { role: "battery_level" }, power: { role: "none" } });
    expect(changedEntities({}, { soc: "battery_level" })).toEqual({ soc: { role: "battery_level" } });
  });

  it("offers a role for a state of charge and for no other percentage", () => {
    const soc = { unit: "%", measurement_class: "battery_level" };
    expect(rolesForEntity(soc)).toEqual(["battery_level", "none"]);
    expect(rolesForEntity({ unit: "W", measurement_class: "power" })).toContain("battery_power");
    const entity = (point: string, measurement_class: string) => ({
      uid: point, entity_id: point, device_uid: "d", point, unit: "%", measurement_class,
    });
    expect(rolePoints([entity("soc", "battery_level"), entity("humidity", "other")])).toEqual(["soc"]);
    expect(t("wizard.role.battery_level")).toBe("Ladezustand des Speichers");
  });
});

import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import type { EnergyDoc } from "../api/types";
import { createAppRouter } from "../router";
import { useEnergy } from "../stores/energy";
import { useSession } from "../stores/session";
import { language } from "../text";
import EnergyView from "../views/EnergyView.vue";
import { energyDoc, energyNow, known, period } from "./energyHelpers";
import { mockApi, reply, START, type Routes } from "./helpers";

const VIEW = "GET /api/v1/balance/view";
const DEVICES = {
  items: [
    { uid: "wr", integration: "i", device_key: "1", name: "Wechselrichter Dach", manufacturer: null, model: null },
    { uid: "net", integration: "i", device_key: "2", name: null, manufacturer: null, model: null },
  ],
};

async function open(doc: EnergyDoc, options: { path?: string; routes?: Routes; role?: "viewer" | "operator" } = {}) {
  const api = mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/balance/now": reply(200, energyNow({ pv_production: "1420" })),
    [`${VIEW}?span=day`]: reply(200, doc),
    ...options.routes,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  useSession().role = options.role ?? "operator";
  const router = createAppRouter(createMemoryHistory());
  await router.push(options.path ?? "/auswertung");
  await router.isReady();
  const wrapper = mount(EnergyView, { global: { plugins: [pinia, router], stubs: { EnergyChart: true } } });
  await flushPromises();
  return { wrapper, api, router };
}
type Wrapper = Awaited<ReturnType<typeof open>>["wrapper"];
const at = (wrapper: Wrapper, name: string) => wrapper.get(`[data-test='${name}']`);

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  useEnergy().stop();
  vi.unstubAllGlobals();
});

describe("the energy page", () => {
  it("shows the four figures of today and how far they reach", async () => {
    const { wrapper } = await open(energyDoc());
    expect(at(wrapper, "tile-production").text()).toContain("7,8 kWh");
    expect(at(wrapper, "tile-consumption").text()).toContain("21,6 kWh");
    expect(at(wrapper, "tile-own-use").text()).toContain("23 %");
    expect(at(wrapper, "tile-autarky").text()).toContain("8 %");
    expect(at(wrapper, "until").text()).toContain("14:00");
  });

  it("shows the powers of the moment only where they are measured", async () => {
    const { wrapper } = await open(energyDoc());
    const line = at(wrapper, "now").text();
    expect(line).toContain("Erzeugung 1,4 kW");
    expect(line).not.toContain("Verbrauch");
  });

  it("has no line of the moment without any power", async () => {
    const { wrapper } = await open(energyDoc(), {
      routes: { "GET /api/v1/balance/now": reply(200, energyNow({})) },
    });
    expect(wrapper.find("[data-test='now']").exists()).toBe(false);
  });

  it("never shows a wrong share as 0 %", async () => {
    const zero = { value: "0", reason: null };
    const { wrapper } = await open(energyDoc({
      plausible: false,
      total: period("2026-12-27", undefined, {
        kpis: { self_consumption: zero, self_consumption_rate: zero, autarky: zero },
      }),
      hints: [{ code: "export_exceeds", params: { export: "135", available: "94.4", tolerance: "3.1" } }],
    }));
    expect(at(wrapper, "tile-own-use").text()).toContain("nicht plausibel");
    expect(at(wrapper, "tile-autarky").text()).toContain("nicht plausibel");
    expect(wrapper.text()).not.toMatch(/\b0 %/);
    const hint = at(wrapper, "hint-export_exceeds");
    expect(hint.text()).toContain("135,0 kWh");
    expect(hint.text()).toContain("94,4 kWh");
    expect(hint.find("a[href='/geraete']").exists()).toBe(true);
    expect(at(wrapper, "sources").attributes("open")).toBeDefined();
  });

  it("explains a missing production instead of showing figures", async () => {
    const { wrapper } = await open(energyDoc({
      total: period("2026-12-27", { grid_import: "2", grid_export: "0" }),
      compared: {},
      hints: [{ code: "missing_role", params: { quantity: "pv_production" } }],
    }));
    expect(wrapper.find("[data-test='tile-production']").exists()).toBe(false);
    expect(at(wrapper, "hint-missing_role").text()).toContain("Erzeugung");
    expect(at(wrapper, "hint-missing_role").find("a[href='/geraete']").exists()).toBe(true);
  });

  it("keeps the production when only the grid meter is missing", async () => {
    const { wrapper } = await open(energyDoc({
      total: period("2026-12-27", { pv_production: "7.8" }),
      compared: {},
      hints: [
        { code: "missing_role", params: { quantity: "grid_import" } },
        { code: "missing_role", params: { quantity: "grid_export" } },
      ],
    }));
    expect(at(wrapper, "tile-production").text()).toContain("7,8 kWh");
    expect(wrapper.find("[data-test='tile-autarky']").exists()).toBe(false);
  });

  it("a sum with gaps is a lower bound", async () => {
    const { wrapper } = await open(energyDoc({
      total: period("2026-12-27", undefined, { complete: false }),
      hints: [{ code: "missing_hours", params: { hours: "3" } }],
    }));
    expect(at(wrapper, "tile-production").text()).toContain("mindestens 7,8 kWh");
    expect(at(wrapper, "hint-missing_hours").text()).toContain("3 Stunden");
  });

  it("marks the shares as rough for a meter of whole kilowatt hours", async () => {
    const { wrapper } = await open(energyDoc({ hints: [{ code: "coarse_meter", params: {} }] }));
    expect(at(wrapper, "tile-autarky").text()).toContain("Ungenau");
    expect(at(wrapper, "tile-production").text()).not.toContain("Ungenau");
  });

  it("without a place the consumption is a lower bound and the self-sufficiency open", async () => {
    const partial = { value: "0.67", reason: "partial" };
    const { wrapper } = await open(energyDoc({
      total: period("2026-12-27", undefined, {
        complete: false,
        kpis: { self_consumption: partial, self_consumption_rate: partial, autarky: partial },
      }),
      hints: [{ code: "location_missing", params: {} }],
    }));
    expect(at(wrapper, "tile-consumption").text()).toContain("mindestens 21,6 kWh");
    expect(at(wrapper, "tile-autarky").text()).toContain("nicht berechenbar");
    expect(at(wrapper, "tile-autarky").text()).not.toContain("67 %");
    expect(at(wrapper, "tile-own-use").text()).toContain("Nur aus Stunden");
  });

  it("a consumption that follows from implausible numbers is not shown", async () => {
    const hints = [{ code: "negative_house", params: { house: "-3", tolerance: "0.1" } }];
    const { wrapper } = await open(energyDoc({ plausible: false, hints }));
    expect(at(wrapper, "tile-consumption").text()).toContain("nicht plausibel");
    expect(at(wrapper, "tile-production").text()).toContain("7,8 kWh");
  });

  it("a negative consumption of the moment is left out", async () => {
    const watts = { pv_production: "500", grid_export: "1700", house_consumption: "-1200" };
    const { wrapper } = await open(energyDoc(), {
      routes: { "GET /api/v1/balance/now": reply(200, energyNow(watts)) },
    });
    expect(at(wrapper, "now").text()).toContain("Einspeisung 1,7 kW");
    expect(at(wrapper, "now").text()).not.toContain("Verbrauch");
  });

  it("a share that was only cut off at zero is not known", async () => {
    const zero = { value: "0", reason: null };
    const amounts = { pv_production: "2", grid_import: "3", grid_export: "4", house_consumption: "1" };
    const { wrapper } = await open(energyDoc({
      total: period("2026-12-27", amounts, {
        kpis: { self_consumption: zero, self_consumption_rate: zero, autarky: zero },
      }),
      compared: known(amounts),
      hints: [{ code: "coarse_meter", params: {} }],
    }));
    expect(at(wrapper, "tile-own-use").text()).toContain("nicht berechenbar");
    expect(at(wrapper, "tile-autarky").text()).toContain("nicht berechenbar");
  });

  it("says that there is nothing yet shortly after midnight", async () => {
    const { wrapper } = await open(energyDoc({ total: null, compared: {}, sources: [] }));
    expect(at(wrapper, "empty").text()).toContain("noch keine Werte");
    expect(wrapper.text()).not.toContain("0,0 kWh");
  });

  it("names what each device adds", async () => {
    const { wrapper } = await open(energyDoc());
    const list = at(wrapper, "sources").text();
    expect(list).toContain("Wechselrichter Dach");
    expect(list).toContain("7,8 kWh");
    expect(list).toContain("sensor.net_280");
    expect(list).toContain("zählt nur ganze kWh");
    expect(at(wrapper, "source-grid_import-weg").text()).toContain("keine Werte");
  });

  it("the shares say their numbers, not only a colour", async () => {
    const { wrapper } = await open(energyDoc());
    expect(at(wrapper, "origin").text()).toMatch(/Sonne\s*1,8 kWh\s*8 %/);
    expect(at(wrapper, "use").text()).toMatch(/Netz\s*6,0 kWh\s*77 %/);
  });

  it("says why there is no course and shows it as a table where there is one", async () => {
    const none = await open(energyDoc({ sources: [] }));
    expect(at(none.wrapper, "course").text()).toContain("keinen Verlauf");
    const month = energyDoc({ span: "month", date: "2026-12-01", items: [period("2026-12-24")] });
    const day = energyDoc({ date: "2026-12-24", total: period("2026-12-24") });
    const { wrapper, router } = await open(energyDoc(), {
      path: "/auswertung?ansicht=monat",
      routes: { [`${VIEW}?span=month`]: reply(200, month), [`${VIEW}?span=day&date=2026-12-24`]: reply(200, day) },
    });
    await at(wrapper, "course-table").get("tbody button").trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({ ansicht: "tag", datum: "2026-12-24" });
    expect(at(wrapper, "period").text()).toBe("Do., 24.12.2026");
  });

  it("a viewer sees the page, without a way to settings that are not theirs", async () => {
    const { wrapper } = await open(
      energyDoc({ hints: [{ code: "location_missing", params: {} }] }), { role: "viewer" },
    );
    expect(at(wrapper, "tile-production").text()).toContain("7,8 kWh");
    expect(at(wrapper, "hint-location_missing").find("a").exists()).toBe(false);
  });

  it("an unknown code still says something", async () => {
    const { wrapper } = await open(energyDoc({ hints: [{ code: "brand_new", params: {} }] }));
    expect(at(wrapper, "hint-brand_new").text()).not.toContain("energy.hint");
  });

  it("without statistics there is an explanation", async () => {
    const off = reply(503, { error: { code: "statistics_unavailable", params: {}, message: "" } });
    const { wrapper } = await open(energyDoc(), { routes: { [`${VIEW}?span=day`]: off } });
    expect(at(wrapper, "failed").text()).toContain("Statistik");
  });
});

describe("the way through time", () => {
  const month = energyDoc({ span: "month", date: "2026-12-01", total: period("2026-12") });
  const before = energyDoc({ date: "2026-12-26", total: period("2026-12-26"), until: "2026-12-26T23:00:00Z" });
  const routes = {
    [`${VIEW}?span=month&date=2026-12-27`]: reply(200, month),
    [`${VIEW}?span=month`]: reply(200, month),
    [`${VIEW}?span=day&date=2026-12-26`]: reply(200, before),
  };

  it("the view and the date stand in the address and Back brings them back", async () => {
    const { wrapper, router } = await open(energyDoc(), { routes });
    await at(wrapper, "previous").trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({ ansicht: "tag", datum: "2026-12-26" });
    expect(at(wrapper, "period").text()).toBe("Sa., 26.12.2026");
    expect(wrapper.find("[data-test='until']").exists()).toBe(false);
    expect(wrapper.find("[data-test='now']").exists()).toBe(false);
    router.back();
    await vi.waitFor(() => expect(at(wrapper, "period").text()).toBe("So., 27.12.2026"));
  });

  it("there is nothing after today and nothing before the first day", async () => {
    const { wrapper } = await open(energyDoc({ first_day: "2026-12-27" }), { routes });
    expect(at(wrapper, "next").attributes("disabled")).toBeDefined();
    expect(at(wrapper, "previous").attributes("disabled")).toBeDefined();
  });

  it("changing to the month keeps the day", async () => {
    const { wrapper, router } = await open(energyDoc(), { routes });
    await at(wrapper, "span-month").trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query.ansicht).toBe("monat");
    expect(at(wrapper, "period").text()).toBe("Dezember 2026");
    expect(at(wrapper, "span-month").attributes("aria-pressed")).toBe("true");
  });

  it("a date before the first data leads to the first day", async () => {
    const early = energyDoc({ date: "2026-01-01", total: null });
    const first = energyDoc({ date: "2026-11-21", total: period("2026-11-21") });
    const { wrapper, router } = await open(energyDoc(), {
      path: "/auswertung?ansicht=tag&datum=2026-01-01",
      routes: {
        [`${VIEW}?span=day&date=2026-01-01`]: reply(200, early),
        [`${VIEW}?span=day&date=2026-11-21`]: reply(200, first),
      },
    });
    await flushPromises();
    expect(router.currentRoute.value.query.datum).toBe("2026-11-21");
    expect(at(wrapper, "period").text()).toBe("Sa., 21.11.2026");
  });

  it("nonsense in the address means today", async () => {
    const { wrapper } = await open(energyDoc(), { path: "/auswertung?ansicht=woche&datum=2026-99-99" });
    expect(at(wrapper, "period").text()).toBe("So., 27.12.2026");
  });
});

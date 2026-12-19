import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import DevicesView from "../views/DevicesView.vue";
import { useDevices } from "../stores/devices";
import { useSession } from "../stores/session";
import { language } from "../text";
import { mockApi, nth, reply, START } from "./helpers";

// The device record names the plugin ("meter"), not the instance that the user named.
const DEVICES = {
  items: [
    { uid: "d1", integration: "meter", device_key: "k1", name: "Iskra", manufacturer: "Iskraemeco", model: "", firmware: null },
    { uid: "d2", integration: "meter", device_key: "k2", name: "Landis", manufacturer: "Landis+Gyr", model: "", firmware: null },
  ],
};
const ENTITIES = {
  items: [
    { uid: "p1", entity_id: "sensor.iskra_power", device_uid: "d1", entity_type: "sensor", unit: "W", measurement_class: "power" },
    { uid: "n1", entity_id: "sensor.iskra_energy", device_uid: "d1", entity_type: "sensor", unit: "kWh", measurement_class: "energy" },
    { uid: "n2", entity_id: "sensor.landis_energy", device_uid: "d2", entity_type: "sensor", unit: "kWh", measurement_class: "energy" },
  ],
};
function state(uid: string, value: string) {
  const at = "2026-11-23T07:12:00Z";
  return { entity_uid: uid, entity_id: uid, value_type: "decimal", value, measured_at: at, received_at: at, quality: "valid", flags: [] };
}
const STATES = { items: [state("p1", "4623"), state("n1", "100.5"), state("n2", "98765.4")] };
const INTEGRATIONS = {
  items: [
    { id: "stromzaehler_iskra", plugin: "meter", state: "running" },
    { id: "stromzaehler_landis", plugin: "meter", state: "running" },
  ],
};

function setup(extra: Record<string, Response> = {}) {
  const api = mockApi({
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/entities": reply(200, ENTITIES),
    "GET /api/v1/states": reply(200, STATES),
    "GET /api/v1/integrations": reply(200, INTEGRATIONS),
    "GET /api/v1/ui/start": reply(200, START),
    ...extra,
  });
  setActivePinia(createPinia());
  useSession().token = "tok";
  return { api, devices: useDevices() };
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("devices whose instance has another name than the plugin", () => {
  it("are connected, grouped by the plugin, and not shown as unknown", async () => {
    const { devices } = setup();
    await devices.loadAll();
    expect(devices.groups.map((g) => [g.plugin, g.devices.length])).toEqual([["meter", 2]]);
    for (const device of nth(devices.groups, 0).devices) {
      expect(device.status).toBe("ok");
      expect(device.stateKey).toBe("devices.state.running");
    }
  });

  it("name the plugin once in the connection text", async () => {
    const { devices } = setup();
    await devices.loadAll();
    expect(nth(nth(devices.groups, 0).devices, 0).connection).toBe("meter");
  });

  it("show the meter reading when the device has no power", async () => {
    const { devices } = setup();
    await devices.loadAll();
    const listed = nth(devices.groups, 0).devices;
    const iskra = nth(listed, 0);
    const landis = nth(listed, 1);
    expect(iskra.mainValue).toEqual({ value: "4623", unit: "W" });
    expect(landis.mainValue).toEqual({ value: "98765.4", unit: "kWh", reading: true });
  });

  it("a failed instance of the plugin does not make a running one a problem", async () => {
    const { devices } = setup({
      "GET /api/v1/integrations": reply(200, {
        items: [
          { id: "stromzaehler_iskra", plugin: "meter", state: "running" },
          { id: "stromzaehler_landis", plugin: "meter", state: "failed" },
        ],
      }),
    });
    await devices.loadAll();
    expect(nth(devices.groups, 0).devices.every((d) => d.status === "ok")).toBe(true);
  });
});

describe("a device that appears while the page is open", () => {
  it("is loaded when a value of an unknown entity arrives", async () => {
    const { devices, api } = setup();
    await devices.loadAll();
    const before = api.calls.filter((c) => c.key === "GET /api/v1/devices").length;
    devices.apply({ event: "state", data: state("n9", "1") });
    await flushPromises();
    expect(api.calls.filter((c) => c.key === "GET /api/v1/devices")).toHaveLength(before + 1);
    devices.apply({ event: "state", data: state("n9", "2") });
    await flushPromises();
    expect(api.calls.filter((c) => c.key === "GET /api/v1/devices")).toHaveLength(before + 1); // not on every value
  });
});

describe("a removed device that is set up again while the page is open", () => {
  it("is loaded again when a value of its orphaned entity arrives", async () => {
    const orphaned = { items: ENTITIES.items.map((e) => (e.device_uid === "d2" ? { ...e, orphaned: true } : e)) };
    const { devices, api } = setup({ "GET /api/v1/entities": reply(200, orphaned) });
    await devices.loadAll();
    const before = api.calls.filter((c) => c.key === "GET /api/v1/devices").length;
    devices.apply({ event: "state", data: state("n1", "101") }); // a listed entity: nothing to load
    await flushPromises();
    expect(api.calls.filter((c) => c.key === "GET /api/v1/devices")).toHaveLength(before);
    devices.apply({ event: "state", data: state("n2", "98766") }); // the device is back
    await flushPromises();
    expect(api.calls.filter((c) => c.key === "GET /api/v1/devices")).toHaveLength(before + 1);
  });
});

describe("a state event without the shape of a state", () => {
  it("is left out, and the known values stay", async () => {
    const { devices } = setup();
    await devices.loadAll();
    const before = { ...devices.states };
    const wrong = [
      null,
      "p1",
      { value: "1" },
      { ...state("p1", "1"), entity_uid: 7 },
      { ...state("p1", "1"), quality: undefined },
      { ...state("p1", "1"), flags: "substituted" },
      { ...state("p1", "1"), flags: [1] },
    ];
    for (const data of wrong) {
      expect(() => devices.apply({ event: "state", data })).not.toThrow();
    }
    expect(devices.states).toEqual(before);
  });

  it("takes a value that is not there, as the platform sends it", async () => {
    const { devices } = setup();
    await devices.loadAll();
    devices.apply({ event: "state", data: { ...state("p1", "1"), value_type: "none", value: null, quality: "unavailable" } });
    expect(devices.states.p1).toMatchObject({ value_type: "none", value: null, quality: "unavailable" });
  });
});

describe("the note after adding a device", () => {
  async function open() {
    setup();
    const pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    const router = createAppRouter(createMemoryHistory());
    await router.push("/geraete?added=stromzaehler_iskra&state=starting");
    await router.isReady();
    const wrapper = mount(DevicesView, { global: { plugins: [pinia, router] } });
    await flushPromises();
    return { wrapper, router, devices: useDevices() };
  }

  it("follows the state of the new device", async () => {
    const { wrapper, devices } = await open();
    expect(wrapper.get("[data-test=added-note]").text()).toContain("läuft");
    devices.apply({ event: "plugin", data: { instance: "stromzaehler_iskra", plugin: "meter", state: "retrying", code: null } });
    await flushPromises();
    expect(wrapper.get("[data-test=added-note]").text()).toContain("erneut");
  });

  it("names the device as the list does, not by the id of its instance", async () => {
    const { wrapper, devices } = await open();
    expect(wrapper.get("[data-test=added-note]").text()).toContain("stromzaehler_iskra");
    devices.devices = devices.devices.map((d) => (d.uid === "d1" ? { ...d, instance: "stromzaehler_iskra" } : d));
    await flushPromises();
    const text = wrapper.get("[data-test=added-note]").text();
    expect(text).toContain("Iskra");
    expect(text).not.toContain("stromzaehler_iskra");
  });

  it("is gone after a reload: the address no longer carries it", async () => {
    const { wrapper, router } = await open();
    expect(wrapper.find("[data-test=added-note]").exists()).toBe(true);
    expect(router.currentRoute.value.query).toEqual({});
  });
});

describe("meter readings", () => {
  it("are shown in kWh when the device counts in Wh", async () => {
    const { devices } = setup({
      "GET /api/v1/entities": reply(200, {
        items: [{ uid: "n2", entity_id: "sensor.landis_energy", device_uid: "d2", entity_type: "sensor", unit: "Wh", measurement_class: "energy" }],
      }),
      "GET /api/v1/states": reply(200, { items: [state("n2", "1772000")] }),
    });
    await devices.loadAll();
    expect(nth(nth(devices.groups, 0).devices, 1).mainValue).toEqual({ value: "1772", unit: "kWh", reading: true });
  });
});

describe("a device that is restarted shows its new data without a page refresh", () => {
  it("reloads the lists after the state of an instance changed, and once more later", async () => {
    vi.useFakeTimers();
    try {
      const { api, devices } = setup();
      await devices.loadAll();
      const loads = () => api.calls.filter((c) => c.key === "GET /api/v1/devices").length;
      expect(loads()).toBe(1);
      devices.apply({ event: "plugin", data: { instance: "stromzaehler_iskra", plugin: "meter", state: "running" } });
      expect(loads()).toBe(1); // not at once: the device registers a moment after the state
      await vi.advanceTimersByTimeAsync(2500);
      expect(loads()).toBe(2);
      await vi.advanceTimersByTimeAsync(10000);
      expect(loads()).toBe(3);
      await vi.advanceTimersByTimeAsync(30000);
      expect(loads()).toBe(3); // and then it is quiet again
    } finally {
      vi.useRealTimers();
    }
  });

  it("several events in a row make one reload series, not many", async () => {
    vi.useFakeTimers();
    try {
      const { api, devices } = setup();
      await devices.loadAll();
      const loads = () => api.calls.filter((c) => c.key === "GET /api/v1/devices").length;
      for (const state of ["stopped", "starting", "running"]) {
        devices.apply({ event: "plugin", data: { instance: "stromzaehler_iskra", plugin: "meter", state } });
        await vi.advanceTimersByTimeAsync(500);
      }
      await vi.advanceTimersByTimeAsync(40000);
      expect(loads()).toBe(3);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("computed values while the page is open", () => {
  const uid = "computed:werte:a";
  const reads = (api: ReturnType<typeof mockApi>, path: string) =>
    api.calls.filter((c) => c.key === `GET /api/v1/${path}`).length;

  async function ready() {
    const made = setup({
      "GET /api/v1/entities": reply(200, {
        items: [{ uid, entity_id: "sensor.a", device_uid: "d1", entity_type: "sensor", unit: "W" }, ...ENTITIES.items],
      }),
      "GET /api/v1/states": reply(200, { items: [state(uid, "1"), ...STATES.items] }),
    });
    await made.devices.loadAll();
    vi.useFakeTimers();
    return made;
  }
  afterEach(() => vi.useRealTimers());

  it("reads the reasons again when a computed value changes its quality or flags", async () => {
    const { devices, api } = await ready();
    const integrations = reads(api, "integrations");
    const lists = reads(api, "devices");
    devices.apply({ event: "state", data: { ...state(uid, "1"), quality: "unavailable" } });
    await vi.advanceTimersByTimeAsync(500);
    devices.apply({ event: "state", data: { ...state(uid, "2"), flags: ["substituted"] } });
    await vi.advanceTimersByTimeAsync(999);
    expect(reads(api, "integrations")).toBe(integrations);
    await vi.advanceTimersByTimeAsync(1);
    expect(reads(api, "integrations")).toBe(integrations + 1);
    expect(reads(api, "devices")).toBe(lists);
  });

  it("reads nothing for a new number, nor for another plugin", async () => {
    const { devices, api } = await ready();
    const before = api.calls.length;
    devices.apply({ event: "state", data: state(uid, "7") });
    devices.apply({ event: "state", data: { ...state("p1", "1"), quality: "stale" } });
    await vi.advanceTimersByTimeAsync(5000);
    expect(api.calls).toHaveLength(before);
  });

  it("a plugin event keeps what it does not say", async () => {
    const { devices } = setup({
      "GET /api/v1/integrations": reply(200, {
        items: [
          {
            id: "stromzaehler_iskra", plugin: "meter", state: "running", editable: true,
            value_problems: [{ point: "a", code: "cycle", message: "Kreis" }],
          },
        ],
      }),
      "GET /api/v1/devices": reply(200, { items: [{ ...DEVICES.items[0], instance: "stromzaehler_iskra" }] }),
    });
    await devices.loadAll();
    devices.apply({ event: "plugin", data: { instance: "stromzaehler_iskra", plugin: "meter", state: "running" } });
    expect(nth(nth(devices.groups, 0).devices, 0).editable).toBe(true);
    expect(nth(nth(devices.groups, 0).devices, 0).problems.map((p) => p.message)).toEqual(["Kreis"]);
    devices.stop();
  });
});

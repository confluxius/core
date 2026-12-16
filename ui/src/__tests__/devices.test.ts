import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useDevices } from "../stores/devices";
import { useSession } from "../stores/session";
import { language } from "../text";
import DevicesView from "../views/DevicesView.vue";
import { mockApi, nth, reply } from "./helpers";

const DEVICES = {
  items: [
    { uid: "d1", integration: "zaehler_netz", device_key: "ttyUSB0", name: "Netzübergabe", manufacturer: "EMH", model: "eHZ", firmware: null },
    { uid: "d2", integration: "sgi_1", device_key: "1", name: "Wechselrichter Süd", manufacturer: "Schüco", model: "SGI 7.5", firmware: null },
    { uid: "d3", integration: "garage", device_key: "x", name: "Garagentor", manufacturer: "Shelly", model: "1", firmware: null },
  ],
};
const ENTITIES = {
  items: [
    { uid: "e1", entity_id: "sensor.netz_leistung", device_uid: "d1", entity_type: "sensor", unit: "W", measurement_class: "power" },
    { uid: "e1b", entity_id: "sensor.netz_bezug", device_uid: "d1", entity_type: "sensor", unit: "kWh", measurement_class: "energy" },
    { uid: "e2", entity_id: "sensor.sgi_leistung", device_uid: "d2", entity_type: "sensor", unit: "W", measurement_class: "power" },
    { uid: "e3", entity_id: "switch.tor", device_uid: "d3", entity_type: "switch", unit: null, measurement_class: null },
  ],
};
function state(uid: string, entity_id: string, value: string, quality = "valid", at = "2026-11-23T07:12:00Z") {
  return { entity_uid: uid, entity_id, value_type: "decimal", value, measured_at: at, received_at: at, quality, flags: [] };
}
const STATES = { items: [state("e1", "sensor.netz_leistung", "-1240"), state("e1b", "sensor.netz_bezug", "12345.6"), state("e2", "sensor.sgi_leistung", "3420")] };
const INTEGRATIONS = {
  items: [
    { id: "zaehler_netz", plugin: "meter", state: "running" },
    { id: "sgi_1", plugin: "schueco_inverter", state: "running" },
    { id: "garage", plugin: "shelly", state: "failed" },
  ],
};

async function loaded() {
  mockApi({
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/entities": reply(200, ENTITIES),
    "GET /api/v1/states": reply(200, STATES),
    "GET /api/v1/integrations": reply(200, INTEGRATIONS),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const devices = useDevices();
  await devices.loadAll();
  return { devices, pinia };
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("device store", () => {
  it("groups by integration plugin", async () => {
    const { devices } = await loaded();
    expect(devices.groups.map((g) => [g.plugin, g.devices.length])).toEqual([
      ["meter", 1],
      ["schueco_inverter", 1],
      ["shelly", 1],
    ]);
  });

  it("main value is the power entity", async () => {
    const { devices } = await loaded();
    const grid = nth(nth(devices.groups, 0).devices, 0);
    expect(grid.mainValue).toEqual({ value: "-1240", unit: "W" });
  });

  it("device without power shows no value", async () => {
    const { devices } = await loaded();
    const gate = nth(nth(devices.groups, 2).devices, 0);
    expect(gate.mainValue).toBeNull();
  });

  it("state change event updates the row", async () => {
    const { devices } = await loaded();
    devices.apply({ event: "state", data: state("e2", "sensor.sgi_leistung", "3500") });
    expect(nth(nth(devices.groups, 1).devices, 0).mainValue?.value).toBe("3500");
  });

  it("snapshot event replaces all states", async () => {
    const { devices } = await loaded();
    devices.apply({ event: "snapshot", data: { items: [state("e2", "sensor.sgi_leistung", "10")] } });
    expect(nth(nth(devices.groups, 1).devices, 0).mainValue?.value).toBe("10");
    expect(nth(nth(devices.groups, 0).devices, 0).mainValue).toBeNull();
  });

  it("a snapshot keeps the states and leaves out what has no shape of one", async () => {
    const { devices } = await loaded();
    const broken = { ...state("e2", "sensor.sgi_leistung", "99"), received_at: null };
    devices.apply({ event: "snapshot", data: { items: [broken, "nonsense", state("e2", "sensor.sgi_leistung", "10")] } });
    expect(nth(nth(devices.groups, 1).devices, 0).mainValue?.value).toBe("10");
    devices.apply({ event: "snapshot", data: { items: "nonsense" } });
    expect(nth(nth(devices.groups, 1).devices, 0).mainValue).toBeNull();
  });

  it("plugin event changes the status", async () => {
    const { devices } = await loaded();
    devices.apply({ event: "plugin", data: { instance: "garage", plugin: "shelly", state: "running", code: null } });
    const gate = nth(nth(devices.groups, 2).devices, 0);
    expect(gate.status).toBe("unknown"); // running, but no value has arrived yet
    expect(gate.stateKey).toBe("devices.state.waiting");
    expect(devices.problemCount).toBe(0);
  });

  it("a plugin event with an object in place of the text is left out", async () => {
    const { devices } = await loaded();
    const before = nth(nth(devices.groups, 2).devices, 0).stateKey;
    const problems = devices.problemCount;
    devices.apply({ event: "plugin", data: { instance: "garage", plugin: "shelly", state: { bad: true } } });
    devices.apply({ event: "plugin", data: { instance: { bad: true }, plugin: "shelly", state: "failed" } });
    expect(nth(nth(devices.groups, 2).devices, 0).stateKey).toBe(before);
    expect(devices.problemCount).toBe(problems);
  });

  it("a plugin event without a plugin keeps the known one", async () => {
    const { devices } = await loaded();
    devices.apply({ event: "plugin", data: { instance: "garage", plugin: { bad: true }, state: "running" } });
    const gate = nth(nth(devices.groups, 2).devices, 0);
    expect(nth(devices.groups, 2).plugin).toBe("shelly");
    expect(gate.stateKey).toBe("devices.state.waiting");
  });

  it("problem status carries the last values time", async () => {
    const { devices } = await loaded();
    const gate = nth(nth(devices.groups, 2).devices, 0);
    expect(gate.status).toBe("problem");
    expect(gate.stateKey).toBe("devices.state.failed");
  });

  it("a measurement that is not valid is not shown as ok", async () => {
    const { devices } = await loaded();
    devices.apply({ event: "state", data: state("e2", "sensor.sgi_leistung", "3420", "stale") });
    expect(nth(nth(devices.groups, 1).devices, 0).status).toBe("unknown");
  });

  it("a state that arrives while loading is not overwritten by the older answer", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    mockApi({
      "GET /api/v1/devices": reply(200, DEVICES),
      "GET /api/v1/entities": reply(200, ENTITIES),
      "GET /api/v1/states": async () => {
        await gate;
        return reply(200, STATES); // the old value 3420 for e2
      },
      "GET /api/v1/integrations": reply(200, INTEGRATIONS),
    });
    setActivePinia(createPinia());
    useSession().token = "tok";
    const devices = useDevices();
    const loading = devices.loadAll();
    devices.apply({ event: "state", data: state("e2", "sensor.sgi_leistung", "9999") });
    release();
    await loading;
    expect(nth(nth(devices.groups, 1).devices, 0).mainValue?.value).toBe("9999");
    expect(nth(nth(devices.groups, 0).devices, 0).mainValue?.value).toBe("-1240");
  });

  it("counts problems", async () => {
    const { devices } = await loaded();
    expect(devices.problemCount).toBe(1);
  });
});

describe("device view", () => {
  async function view() {
    const { pinia } = await loaded();
    const wrapper = mount(DevicesView, { global: { plugins: [pinia] } });
    await flushPromises();
    return wrapper;
  }

  it("shows groups, values with units and the problem as text", async () => {
    const wrapper = await view();
    const text = wrapper.text();
    expect(text).toContain("Netzübergabe");
    expect(text).toContain("−1.240");
    expect(wrapper.get("[data-test=problem-garage]").text()).toContain("Nicht erreichbar");
  });

  it("device without power shows a dash", async () => {
    const wrapper = await view();
    expect(wrapper.get("[data-test=value-d3]").text()).toBe("–");
  });

  it("the filter narrows the list to problems", async () => {
    const wrapper = await view();
    await wrapper.get("[data-test=filter-problems]").trigger("click");
    expect(wrapper.text()).toContain("Garagentor");
    expect(wrapper.text()).not.toContain("Netzübergabe");
  });

});

describe("device view with several values", () => {
  async function viewOf(devs: object[], ents: object[], sts: object[]) {
    mockApi({
      "GET /api/v1/devices": reply(200, { items: devs }),
      "GET /api/v1/entities": reply(200, { items: ents }),
      "GET /api/v1/states": reply(200, { items: sts }),
      "GET /api/v1/integrations": reply(200, { items: [{ id: "x", plugin: "shelly", state: "running" }] }),
    });
    const pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    await useDevices().loadAll();
    const wrapper = mount(DevicesView, { global: { plugins: [pinia] } });
    await flushPromises();
    return wrapper;
  }
  const dev = (uid: string, points: string[] | null) => ({
    uid, integration: "x", device_key: uid, name: uid, manufacturer: "Shelly", model: "m", firmware: null,
    display: points === null ? null : { points, source: "plugin", available: [] },
  });
  const ent = (uid: string, device_uid: string, point: string, extra: object) => ({
    uid, entity_id: `x.${uid}`, device_uid, entity_type: "sensor", unit: null, measurement_class: null, point, name_text: point, ...extra,
  });

  it("four plugs show four states and the sum", async () => {
    const ents = [1, 2, 3, 4].flatMap((n) => [
      ent(`s${n}`, "p", `switch${n}`, { entity_type: "switch" }),
      ent(`w${n}`, "p", `power${n}`, { unit: "W" }),
    ]);
    const sts = [1, 2, 3, 4].flatMap((n) => [
      state(`s${n}`, `x.s${n}`, n % 2 ? "on" : "off"),
      state(`w${n}`, `x.w${n}`, "10"),
    ]);
    const points = [1, 2, 3, 4].flatMap((n) => [`switch${n}`, `power${n}`]).concat("sum:power");
    const wrapper = await viewOf([dev("p", points)], ents, sts);
    expect(wrapper.get("[data-test=value-p-switch1]").text()).toContain("an");
    expect(wrapper.get("[data-test=value-p-switch2]").text()).toContain("aus");
    expect(wrapper.get("[data-test=value-p-switch4]").text()).toContain("aus");
    const sum = wrapper.get("[data-test='value-p-sum:power']").text();
    expect(sum).toContain("Summe");
    expect(sum).toContain("40");
  });

  it("a roller shows the position as open", async () => {
    const ents = [ent("r", "d", "position", { unit: "%", name_key: "shelly.point.roller_position" })];
    const wrapper = await viewOf([dev("d", ["position"])], ents, [state("r", "x.r", "35")]);
    expect(wrapper.get("[data-test=value-d-position]").text()).toContain("35 % offen");
  });

  it("a stale value is dimmed", async () => {
    const ents = [ent("w", "d", "power", { unit: "W" })];
    const wrapper = await viewOf([dev("d", ["power"])], ents, [state("w", "x.w", "5", "stale")]);
    expect(wrapper.get("[data-test=value-d-power]").classes()).toContain("stale");
  });

  it("a device without values shows a dash", async () => {
    const wrapper = await viewOf([dev("d", [])], [], []);
    expect(wrapper.get("[data-test=value-d]").text()).toBe("–");
  });
});

describe("computed values in the list", () => {
  const COMPUTED_DEVICE = {
    uid: "computed:werte", integration: "computed", device_key: "werte", name: "Werte",
    manufacturer: "", model: "", firmware: null, instance: "werte",
    display: { points: ["ok"], source: "plugin", available: ["ok", "gone"] },
  };
  const entity = (point: string, label: string) => ({
    uid: `computed:werte:${point}`, entity_id: `sensor.${point}`, device_uid: "computed:werte",
    entity_type: "sensor", unit: "W", measurement_class: "power", point, name_text: label,
  });

  async function show(editable: boolean) {
    mockApi({
      "GET /api/v1/devices": reply(200, { items: [COMPUTED_DEVICE] }),
      "GET /api/v1/entities": reply(200, { items: [entity("ok", "PV gesamt"), entity("gone", "Rest")] }),
      "GET /api/v1/states": reply(200, {
        items: [{ ...state("computed:werte:ok", "sensor.ok", "5"), flags: ["substituted"] }],
      }),
      "GET /api/v1/integrations": reply(200, {
        items: [
          {
            id: "werte", plugin: "computed", state: "running", editable,
            value_problems: [{ point: "gone", code: "source_missing", message: "Eine Quelle fehlt." }],
          },
        ],
      }),
    });
    const pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    await useDevices().loadAll();
    const wrapper = mount(DevicesView, { global: { plugins: [pinia] } });
    await flushPromises();
    return wrapper;
  }

  it.each([true, false])(
    "shows why a computed value has no result, also for a value that is not in the row (editable: %s)",
    async (editable) => {
      const wrapper = await show(editable);
      const line = wrapper.get("[data-test='problem-value-computed:werte-gone']").text();
      expect(line).toContain("Rest");
      expect(line).toContain("Eine Quelle fehlt.");
    },
  );

  it("marks an incomplete value in the row", async () => {
    const wrapper = await show(true);
    expect(wrapper.get("[data-test='value-computed:werte-ok']").text()).toContain("unvollständig");
  });
});

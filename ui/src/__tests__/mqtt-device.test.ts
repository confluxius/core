import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { createMemoryHistory, RouterView, type Router } from "vue-router";
import StepKind from "../components/wizard/StepKind.vue";
import de from "../locales/de.json";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import DevicesView from "../views/DevicesView.vue";
import MqttDeviceView from "../views/MqttDeviceView.vue";
import { masterDoc, mockApi, nth, reply, START, defined, instance, shaped, isSentIntegration, isSentChange, type Routes } from "./helpers";

const TEST = "POST /api/v1/setup/broker/test";
const LISTEN = "POST /api/v1/setup/broker/listen";
const ADD = "POST /api/v1/integrations";
const READ = "GET /api/v1/integrations/wp";
const CHANGE = "PATCH /api/v1/integrations/wp";

const HEARD = {
  ok: true,
  problem: null,
  truncated: false,
  topics: [
    { topic: "keller/wp/leistung", retained: false, text: "1250", type: "number", fields: [] },
    {
      topic: "keller/wp/status",
      retained: true,
      text: '{"modus":"heizen"}',
      type: null,
      fields: [{ path: "modus", value: "heizen", type: "text" }],
    },
  ],
};
const STORED = [
  { key: "v_alt1", name: "Leistung", topic: "keller/wp/leistung", path: "", type: "number", unit: "W", timeout_minutes: 0 },
  { key: "v_alt2", name: "Modus", topic: "keller/wp/status", path: "modus", type: "text", unit: "", timeout_minutes: 5 },
];
const DETAILS = { id: "wp", revision: 7, plugin: "mqtt_device", title: "Wärmepumpe", settings: { values: STORED } };

const DEVICES = {
  items: [
    { uid: "mqtt_device:wp", integration: "mqtt_device", device_key: "wp", name: "Wärmepumpe", manufacturer: "", model: "", firmware: "", instance: "wp", orphaned: false },
  ],
};
const ENTITIES = {
  items: [
    { uid: "mqtt_device:wp:v_alt2", entity_id: "sensor.wp_modus", device_uid: "mqtt_device:wp", point: "v_alt2", name_text: "Modus", entity_type: "text", unit: null, measurement_class: "other", role: "none", orphaned: false },
  ],
};
const INTEGRATIONS = {
  items: [
    { id: "wp", plugin: "mqtt_device", state: "running", editable: true, value_problems: [{ point: "v_alt2", code: "field_missing", message: "Das Feld fehlt." }] },
  ],
};

const world = (extra: Routes = {}): Routes =>
  ({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/setup/catalog": reply(200, { measurement_classes: [], units: ["W", "kWh", "°C"] }),
    "GET /api/v1/setup/plugins": reply(200, { items: [] }),
    "GET /api/v1/system/ports": reply(200, { ports: [] }),
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/entities": reply(200, ENTITIES),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, INTEGRATIONS),
    "GET /api/v1/exports": reply(200, { revision: 7, items: [] }),
    [READ]: reply(200, DETAILS),
    [TEST]: reply(200, { ok: true, problem: null }),
    [LISTEN]: reply(200, HEARD),
    [ADD]: reply(201, { ok: true, state: "running", revision: 8, restart_required: false }),
    [CHANGE]: reply(200, { ok: true, revision: 8, restart_required: false }),
    ...extra,
  });

let mounted: VueWrapper | null = null;
let router: Router;

async function settle(): Promise<void> {
  await flushPromises();
  await vi.dynamicImportSettled();
  await flushPromises();
}

async function open(path = "/geraete/mqtt/neu", extra: Routes = {}) {
  const api = mockApi(world(extra));
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  router = createAppRouter(createMemoryHistory());
  await router.push(path);
  await router.isReady();
  const Host = defineComponent({
    render: () =>
      h(RouterView, null, {
        default: () =>
          String(router.currentRoute.value.name).startsWith("mqtt-") ? h(MqttDeviceView) : h("p", "anderswo"),
      }),
  });
  mounted = mount(Host, { global: { plugins: [pinia, router] } });
  await settle();
  return { wrapper: mounted, api };
}

type Wrapper = VueWrapper;
const find = (w: Wrapper, name: string) => w.find(`[data-test='${name}']`);
const get = (w: Wrapper, name: string) => w.get(`[data-test='${name}']`);
const all = (w: Wrapper, name: string) => w.findAll(`[data-test='${name}']`);
const click = async (w: Wrapper, name: string) => {
  await get(w, name).trigger("click");
  await settle();
};
const type = (w: Wrapper, name: string, value: string) => get(w, name).setValue(value);
const valueOf = (w: Wrapper, name: string) => instance(get(w, name).element, HTMLInputElement).value;
const sent = (api: ReturnType<typeof mockApi>, key: string) => api.calls.filter((c) => c.key === key).map((c) => c.body);
const tick = async (w: Wrapper, name: string) => {
  await get(w, name).setValue(true);
  await settle();
};

async function typeBroker(w: Wrapper) {
  await type(w, "mqtt-title", "Wärmepumpe im Keller");
  await type(w, "mqtt-host", "192.168.1.10");
  await type(w, "mqtt-username", "confluxius");
  await type(w, "mqtt-password", "geheim-123");
}
const RESOURCE = { kind: "mqtt", host: "192.168.1.10", port: 1883, username: "confluxius", password: "geheim-123" };

beforeEach(() => {
  language.value = "de";
});
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("adding an MQTT device", () => {
  it("is offered among the kinds of device", async () => {
    mockApi(world());
    const pinia = createPinia();
    setActivePinia(pinia);
    router = createAppRouter(createMemoryHistory());
    const wrapper = mount(StepKind, { global: { plugins: [pinia, router] } });
    const pushed = vi.spyOn(router, "push");
    await click(wrapper, "kind-mqtt");
    expect(pushed).toHaveBeenCalledWith({ name: "mqtt-new" });
    wrapper.unmount();
  });

  it("tests the typed broker and says what is wrong", async () => {
    const { wrapper, api } = await open("/geraete/mqtt/neu", {
      [TEST]: reply(200, { ok: false, problem: "auth_failed" }),
    });
    await typeBroker(wrapper);
    await click(wrapper, "mqtt-test");
    expect(sent(api, TEST)).toEqual([{ resource: RESOURCE }]);
    expect(get(wrapper, "mqtt-test-result").text()).toBe(de["exports.test.problem.auth_failed"]);
  });

  it("makes a value of what is ticked and saves the device", async () => {
    const { wrapper, api } = await open();
    await typeBroker(wrapper);
    await type(wrapper, "mqtt-filter", "keller/#");
    await click(wrapper, "mqtt-listen");
    expect(sent(api, LISTEN)).toEqual([{ filter: "keller/#", resource: RESOURCE }]);

    await tick(wrapper, "heard-keller/wp/leistung");
    await tick(wrapper, "heard-keller/wp/status#modus");
    expect(all(wrapper, "value-name").map((e) => instance(e.element, HTMLInputElement).value)).toEqual(["leistung", "modus"]);
    await nth(all(wrapper, "value-unit"), 0).setValue("W");
    expect(all(wrapper, "value-unit")).toHaveLength(1); // a text has no unit
    await click(wrapper, "mqtt-save");

    const body = shaped(nth(sent(api, ADD), 0), isSentIntegration);
    expect(body.base_revision).toBe(2);
    expect(body.integration).toMatchObject({
      id: "waermepumpe_im_keller",
      plugin: "mqtt_device",
      title: "Wärmepumpe im Keller",
      connection: { resource: "waermepumpe_im_keller_broker" },
    });
    expect(body.resource).toEqual({ id: "waermepumpe_im_keller_broker", ...RESOURCE });
    const values = defined(body.integration.settings.values);
    expect(values.map((v) => [v.name, v.topic, v.path, v.type, v.unit])).toEqual([
      ["leistung", "keller/wp/leistung", "", "number", "W"],
      ["modus", "keller/wp/status", "modus", "text", ""],
    ]);
    const keys = values.map((v) => v.key);
    expect(new Set(keys).size).toBe(2);
    expect(keys.every((k: string) => /^[a-z0-9_]{1,32}$/.test(k))).toBe(true);
    expect(router.currentRoute.value.name).toBe("devices");
  });

  it("takes a value away again when it is unticked", async () => {
    const { wrapper } = await open();
    await typeBroker(wrapper);
    await click(wrapper, "mqtt-listen");
    await tick(wrapper, "heard-keller/wp/leistung");
    await get(wrapper, "heard-keller/wp/leistung").setValue(false);
    expect(all(wrapper, "value-name")).toHaveLength(0);
  });

  it("says that nothing was heard and lets a value be typed", async () => {
    const { wrapper } = await open("/geraete/mqtt/neu", {
      [LISTEN]: reply(200, { ok: true, problem: null, truncated: false, topics: [] }),
    });
    await typeBroker(wrapper);
    await click(wrapper, "mqtt-listen");
    expect(find(wrapper, "mqtt-nothing").exists()).toBe(true);
    await click(wrapper, "mqtt-add");
    expect(all(wrapper, "value-topic")).toHaveLength(1);
  });

  it("asks for a narrower filter when not everything fits", async () => {
    const { wrapper } = await open("/geraete/mqtt/neu", { [LISTEN]: reply(200, { ...HEARD, truncated: true }) });
    await typeBroker(wrapper);
    await click(wrapper, "mqtt-listen");
    expect(find(wrapper, "mqtt-truncated").exists()).toBe(true);
  });

  it("does not save with gaps", async () => {
    const { wrapper, api } = await open();
    await click(wrapper, "mqtt-save");
    await typeBroker(wrapper);
    await click(wrapper, "mqtt-save"); // no value yet
    await click(wrapper, "mqtt-add");
    await click(wrapper, "mqtt-save"); // a value without name and topic
    await nth(all(wrapper, "value-name"), 0).setValue("A");
    await nth(all(wrapper, "value-topic"), 0).setValue("a/#");
    await click(wrapper, "mqtt-save"); // a filter is no topic
    expect(sent(api, ADD)).toEqual([]);
    expect(find(wrapper, "mqtt-failure").exists()).toBe(true);
  });

  it("shows what the platform refuses", async () => {
    const { wrapper } = await open("/geraete/mqtt/neu", {
      [ADD]: reply(422, { error: { code: "address_not_allowed", params: {}, message: "FROM THE API" } }),
    });
    await typeBroker(wrapper);
    await click(wrapper, "mqtt-add");
    await nth(all(wrapper, "value-name"), 0).setValue("A");
    await nth(all(wrapper, "value-topic"), 0).setValue("a");
    await click(wrapper, "mqtt-save");
    expect(get(wrapper, "mqtt-failure").text()).toContain(de["error.address_not_allowed"]);
  });

  it("shows a refused address next to the button that was pressed", async () => {
    const refused = reply(422, { error: { code: "address_not_allowed", params: {}, message: "x" } });
    const { wrapper } = await open("/geraete/mqtt/neu", { [TEST]: refused, [LISTEN]: refused.clone() });
    await typeBroker(wrapper);
    for (const button of ["mqtt-test", "mqtt-listen"]) {
      await click(wrapper, button);
      const group = defined(get(wrapper, button).element.closest("fieldset"));
      expect(group.textContent).toContain(de["error.address_not_allowed"]);
      expect(all(wrapper, "mqtt-failure")).toHaveLength(1);
    }
    expect(de["error.address_not_allowed"]).toContain("127.0.0.1");
  });

  it("asks before it drops a draft", async () => {
    const { wrapper } = await open();
    await type(wrapper, "mqtt-title", "Neu");
    await router.push("/geraete");
    await settle();
    expect(find(wrapper, "confirm-dialog").exists()).toBe(true);
    expect(router.currentRoute.value.name).toBe("mqtt-new");
    await click(wrapper, "confirm-ok");
    await settle();
    expect(router.currentRoute.value.name).toBe("devices");
  });
});

describe("changing the values of an MQTT device", () => {
  const EDIT = "/geraete/mqtt/wp";

  it("loads them, listens over the device and keeps the keys", async () => {
    const { wrapper, api } = await open(EDIT);
    expect(find(wrapper, "mqtt-host").exists()).toBe(false);
    expect(all(wrapper, "value-name").map((e) => instance(e.element, HTMLInputElement).value)).toEqual(["Leistung", "Modus"]);
    await click(wrapper, "mqtt-listen");
    expect(sent(api, LISTEN)).toEqual([{ filter: "#", id: "wp" }]);

    await nth(all(wrapper, "value-name"), 1).setValue("Betriebsart");
    await nth(all(wrapper, "value-remove"), 0).trigger("click");
    expect(get(wrapper, "confirm-dialog").classes()).toContain("danger-question");
    await click(wrapper, "confirm-ok");
    await click(wrapper, "mqtt-save");

    expect(sent(api, CHANGE)).toEqual([
      { base_revision: 7, changes: { settings: { values: [{ ...STORED[1], name: "Betriebsart" }] } } },
    ]);
    expect(find(wrapper, "mqtt-saved").exists()).toBe(true);
  });

  it("shows a stored value as taken among what is heard", async () => {
    const { wrapper } = await open(EDIT);
    await click(wrapper, "mqtt-listen");
    expect(instance(get(wrapper, "heard-keller/wp/leistung").element, HTMLInputElement).checked).toBe(true);
  });

  it("gives a stored value its key again when it is ticked a second time", async () => {
    const { wrapper, api } = await open(EDIT);
    await click(wrapper, "mqtt-listen");
    await get(wrapper, "heard-keller/wp/leistung").setValue(false);
    await tick(wrapper, "heard-keller/wp/leistung");
    await click(wrapper, "mqtt-save");
    expect(sent(api, CHANGE)).toEqual([]); // nothing changed, apart from the order
  });

  it("never gives two values the same key", async () => {
    const { wrapper, api } = await open(EDIT);
    await nth(all(wrapper, "value-topic"), 0).setValue("keller/woanders");
    await click(wrapper, "mqtt-listen");
    await tick(wrapper, "heard-keller/wp/leistung");
    await click(wrapper, "mqtt-save");
    const body = shaped(nth(sent(api, CHANGE), 0), isSentChange);
    const keys = body.changes.settings.values.map((v) => v.key);
    expect(keys).toHaveLength(3);
    expect(new Set(keys).size).toBe(3);
  });

  it("keeps type and unit of a stored value, a new one may choose", async () => {
    const { wrapper } = await open(EDIT);
    const locked = (name: string) => all(wrapper, name).map((e) => instance(e.element, HTMLSelectElement).disabled);
    await click(wrapper, "mqtt-add");
    expect(locked("value-type")).toEqual([true, true, false]);
    expect(locked("value-unit")).toEqual([true, false]);
  });

  it("says why a value has none", async () => {
    const { wrapper } = await open(EDIT);
    expect(all(wrapper, "value-problem").map((e) => e.text())).toEqual(["Das Feld fehlt."]);
  });

  it("does not write over a change made elsewhere", async () => {
    const { wrapper, api } = await open(EDIT, {
      [CHANGE]: reply(409, { error: { code: "stale_revision", params: { active: 9 }, message: "x" } }),
    });
    await nth(all(wrapper, "value-name"), 0).setValue("Neu");
    await click(wrapper, "mqtt-save");
    await click(wrapper, "mqtt-save");
    expect(sent(api, CHANGE)).toHaveLength(1);
    expect(find(wrapper, "mqtt-reload").exists()).toBe(true);
    await click(wrapper, "mqtt-reload");
    expect(valueOf(wrapper, "value-name")).toBe("Leistung");
  });

  it("refuses a device of another kind", async () => {
    const { wrapper } = await open(EDIT, { [READ]: reply(200, { ...DETAILS, plugin: "meter" }) });
    expect(find(wrapper, "mqtt-status").exists()).toBe(true);
    expect(find(wrapper, "mqtt-save").exists()).toBe(false);
  });

  it("offers nothing to switch in the dialog of the device", async () => {
    mockApi(
      world({ "GET /api/v1/outputs?device=mqtt_device%3Awp": reply(200, { items: [] }) }),
    );
    const pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    useSession().role = "operator";
    router = createAppRouter(createMemoryHistory());
    await router.push("/geraete");
    await router.isReady();
    mounted = mount(DevicesView, { global: { plugins: [pinia, router] } });
    await settle();
    await click(mounted, "edit-mqtt_device:wp");
    expect(mounted.text()).toContain(de["devices.cancel"]); // the dialog is open
    expect(find(mounted, "output-section").exists()).toBe(false);
  });

  it("is reached from the list of devices", async () => {
    mockApi(world());
    const pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    router = createAppRouter(createMemoryHistory());
    await router.push("/geraete");
    await router.isReady();
    mounted = mount(DevicesView, { global: { plugins: [pinia, router] } });
    await settle();
    const pushed = vi.spyOn(router, "push");
    await click(mounted, "values-mqtt_device:wp");
    expect(pushed).toHaveBeenCalledWith({ name: "mqtt-edit", params: { instance: "wp" } });
  });
});

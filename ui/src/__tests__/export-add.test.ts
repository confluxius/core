import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { createMemoryHistory, RouterView, type Router } from "vue-router";
import de from "../locales/de.json";
import en from "../locales/en.json";
import { createAppRouter } from "../router";
import { useDevices } from "../stores/devices";
import { useExports } from "../stores/exports";
import { useExportWizard } from "../stores/exportWizard";
import { useSession } from "../stores/session";
import { language, translateIssue } from "../text";
import AddExportView from "../views/AddExportView.vue";
import { EXPORT_DEVICES, EXPORT_PLUGINS, exportTarget, exportWorld } from "./exportHelpers";
import { mockApi, reply, defined, instance, text, readPath, type Routes } from "./helpers";

const TEST = "POST /api/v1/setup/test";
const ADD = "POST /api/v1/integrations";
const refused = (status: number, code: string, params: Record<string, unknown> = {}, body = {}) =>
  reply(status, { error: { code, params, message: "FROM THE API" }, ...body });
const created = () => reply(201, { ok: true, state: "running", revision: 8, restart_required: false });
const lost = () => {
  throw new TypeError("Failed to fetch");
};
const issue = (field: string, code: string) =>
  refused(422, "invalid", {}, {
    issues: [{ path: ["integrations", 1, "settings", field], code, params: {}, message: `M ${code}`, hint: `H ${code}` }],
  });

let mounted: VueWrapper | null = null;
let router: Router;

async function open(routes: Routes = {}) {
  const api = mockApi({
    ...exportWorld([]),
    [TEST]: reply(200, { ok: true, problem: null }),
    [ADD]: created,
    ...routes,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  router = createAppRouter(createMemoryHistory());
  await router.push("/exporte/neu");
  await router.isReady();
  const Host = defineComponent({
    render: () => h(RouterView, null, {
      default: () => (router.currentRoute.value.name === "export-new" ? h(AddExportView) : h("p", "anderswo")),
    }),
  });
  mounted = mount(Host, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper: mounted, api };
}

type Wrapper = VueWrapper;
const settle = async () => {
  await flushPromises();
  await vi.dynamicImportSettled();
  await flushPromises();
};
const find = (w: Wrapper, name: string) => w.find(`[data-test='${name}']`);
const get = (w: Wrapper, name: string) => w.get(`[data-test='${name}']`);
const click = async (w: Wrapper, name: string) => {
  await get(w, name).trigger("click");
  await settle();
};
const disabled = (w: Wrapper, name: string) => instance(get(w, name).element, HTMLButtonElement).disabled;
const type = (w: Wrapper, name: string, value: string) => get(w, name).setValue(value);
const field = (w: Wrapper, name: string, value: string) => w.get(`#sf-${name}`).setValue(value);
const sent = (api: ReturnType<typeof mockApi>, key: string) => api.calls.filter((c) => c.key === key).map((c) => c.body);
const writes = (api: ReturnType<typeof mockApi>) => api.calls.filter((c) => !c.key.startsWith("GET ")).map((c) => c.key);
const shown = (w: Wrapper, uid: string) => instance(get(w, `choice-${uid}`).element, HTMLSelectElement).value;
const onStep = (w: Wrapper) => w.get("[aria-current=step]").text();

async function toConnection(w: Wrapper, kind = "mqtt_export") {
  await click(w, `export-kind-${kind}`);
}
async function fill(w: Wrapper) {
  await type(w, "export-name", "Broker im Keller");
  await type(w, "net-host", "192.168.1.10");
  await type(w, "net-username", "confluxius");
  await type(w, "net-password", "geheim-123");
}
async function toSend(w: Wrapper, kind = "mqtt_export") {
  await toConnection(w, kind);
  await fill(w);
  await click(w, "test-broker");
  await click(w, "wizard-next");
}

const BODY = {
  base_revision: 7,
  integration: {
    id: "broker_im_keller",
    plugin: "mqtt_export",
    title: "Broker im Keller",
    connection: { resource: "broker_im_keller_broker" },
    settings: { base_topic: "confluxius" },
    export_selection: { new_devices: true, devices: {} },
  },
  resource: {
    id: "broker_im_keller_broker", kind: "mqtt", host: "192.168.1.10", port: 1883,
    username: "confluxius", password: "geheim-123",
  },
};

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  useDevices().stop();
  useExports().stopPolling();
  vi.unstubAllGlobals();
});

describe("adding a target: kind and connection", () => {
  it("does not offer a target the wizard cannot add yet", async () => {
    const [first] = EXPORT_PLUGINS.items;
    const influx = {
      ...first, id: "influxdb_export", name: "InfluxDB-Export",
      setup: { ...defined(first).setup, attachment: { ...defined(first).setup.attachment, kinds: ["network"], adapter: "http" } },
    };
    const { wrapper } = await open({
      "GET /api/v1/setup/plugins?kind=export": reply(200, { items: [...EXPORT_PLUGINS.items, influx] }),
    });
    expect(find(wrapper, "export-kind-mqtt_export").exists()).toBe(true);
    expect(find(wrapper, "export-kind-influxdb_export").exists()).toBe(false);
  });

  it("offers the export plugins and fills the base topic with its default", async () => {
    const { wrapper } = await open();
    expect(wrapper.text()).toContain("MQTT-Export");
    expect(wrapper.text()).toContain("Home Assistant");
    await toConnection(wrapper, "homeassistant_mqtt");
    expect(instance(wrapper.get("#sf-base_topic").element, HTMLInputElement).value).toBe("confluxius/ha");
    expect(wrapper.text()).toContain("tragen Sie 127.0.0.1 oder localhost ein");
    expect(instance(get(wrapper, "export-advanced").element, HTMLDetailsElement).open).toBe(false);
  });

  it("another kind starts over, the password included", async () => {
    const { wrapper } = await open();
    await toConnection(wrapper);
    await fill(wrapper);
    await field(wrapper, "base_topic", "haus");
    await click(wrapper, "wizard-back");
    await click(wrapper, "export-kind-homeassistant_mqtt");
    expect(useExportWizard().password).toBe("");
    expect(useExportWizard().host).toBe("");
    expect(instance(wrapper.get("#sf-base_topic").element, HTMLInputElement).value).toBe("confluxius/ha");
  });

  it("tests only the connection, whatever else was typed", async () => {
    const { wrapper, api } = await open();
    await toConnection(wrapper);
    await fill(wrapper);
    await field(wrapper, "base_topic", "haus");
    await click(wrapper, "test-broker");
    expect(sent(api, TEST)).toEqual([{
      plugin: "mqtt_export",
      resource: { kind: "mqtt", host: "192.168.1.10", port: 1883, username: "confluxius", password: "geheim-123" },
    }]);
    expect(find(wrapper, "test-ok").exists()).toBe(true);
  });

  it("shows that the test runs and takes no second one", async () => {
    let answer: (r: Response) => void = () => undefined;
    const { wrapper, api } = await open({ [TEST]: () => new Promise<Response>((done) => (answer = done)) });
    await toConnection(wrapper);
    await fill(wrapper);
    await get(wrapper, "test-broker").trigger("click");
    expect(get(wrapper, "testing").text()).toContain("einige Sekunden");
    expect(disabled(wrapper, "test-broker")).toBe(true);
    await get(wrapper, "test-broker").trigger("click");
    answer(reply(200, { ok: true, problem: null }));
    await settle();
    expect(sent(api, TEST)).toHaveLength(1);
  });

  it("an answer for a connection that was changed meanwhile does not count", async () => {
    let answer: (r: Response) => void = () => undefined;
    const { wrapper } = await open({ [TEST]: () => new Promise<Response>((done) => (answer = done)) });
    await toConnection(wrapper);
    await fill(wrapper);
    await get(wrapper, "test-broker").trigger("click");
    await type(wrapper, "net-host", "192.168.1.11");
    answer(reply(200, { ok: true, problem: null }));
    await settle();
    expect(find(wrapper, "test-ok").exists()).toBe(false);
    expect(disabled(wrapper, "wizard-next")).toBe(true);
  });

  it.each(["unreachable", "auth_required", "auth_failed", "refused", "not_a_broker"])(
    "the problem %s has its own text and can be passed over",
    async (problem) => {
      const key = `exports.test.problem.${problem}`;
      expect(text(de, key)).toBeTruthy();
      expect(text(de, key)).not.toBe(text(en, key));
      const { wrapper } = await open({ [TEST]: reply(200, { ok: false, problem }) });
      await toConnection(wrapper);
      await fill(wrapper);
      await click(wrapper, "test-broker");
      expect(get(wrapper, "test-problem").text()).toContain(text(de, key));
      expect(disabled(wrapper, "wizard-next")).toBe(true);
      await click(wrapper, "anyway");
      expect(onStep(wrapper)).toContain("Was senden");
    },
  );

  it("does not go on without a test, and a changed connection voids the result", async () => {
    const { wrapper } = await open();
    await toConnection(wrapper);
    await fill(wrapper);
    expect(disabled(wrapper, "wizard-next")).toBe(true);
    expect(find(wrapper, "anyway").exists()).toBe(false);
    for (const [name, value] of [["net-host", "10.0.0.9"], ["net-port", "8883"], ["net-username", "x"], ["net-password", "y"]]) {
      await click(wrapper, "test-broker");
      expect(disabled(wrapper, "wizard-next")).toBe(false);
      await type(wrapper, defined(name), defined(value));
      expect(find(wrapper, "test-ok").exists()).toBe(false);
      expect(disabled(wrapper, "wizard-next")).toBe(true);
    }
  });

  it("a password without a user name locks the test and says why", async () => {
    const { wrapper } = await open();
    await toConnection(wrapper);
    await type(wrapper, "export-name", "Keller");
    await type(wrapper, "net-host", "192.168.1.10");
    await type(wrapper, "net-password", "geheim-123");
    expect(disabled(wrapper, "test-broker")).toBe(true);
    expect(wrapper.text()).toContain("Zu einem Passwort gehört ein Benutzername.");
  });

  it("needs a name to go on", async () => {
    const { wrapper } = await open();
    await toConnection(wrapper);
    await type(wrapper, "net-host", "192.168.1.10");
    await click(wrapper, "test-broker");
    expect(disabled(wrapper, "wizard-next")).toBe(true);
    await type(wrapper, "export-name", "Keller");
    expect(disabled(wrapper, "wizard-next")).toBe(false);
  });
});

describe("adding a target: what to send", () => {
  it("a device without a pick follows the switch, a picked one keeps its pick", async () => {
    const { wrapper } = await open();
    await toSend(wrapper);
    expect(instance(get(wrapper, "new-devices").element, HTMLInputElement).checked).toBe(true);
    await get(wrapper, "choice-m:a").setValue("some");
    await get(wrapper, "new-devices").setValue(false);
    expect(shown(wrapper, "m:b")).toBe("none");
    expect(shown(wrapper, "m:a")).toBe("some");
  });

  it("writes nothing before it is saved, then exactly the target", async () => {
    const { wrapper, api } = await open();
    await toSend(wrapper);
    expect(writes(api)).toEqual([TEST]);
    await click(wrapper, "create-export");
    expect(sent(api, ADD)).toEqual([BODY]);
    expect(router.currentRoute.value.path).toBe("/exporte/ziel/broker_im_keller");
  });

  it("names only the picks that differ from the switch, only changed settings, and a free id", async () => {
    const { wrapper, api } = await open({
      "GET /api/v1/integrations": reply(200, { items: [{ id: "broker_im_keller", plugin: "meter", state: "running" }] }),
      "GET /api/v1/exports": reply(200, { revision: 7, items: [exportTarget({ id: "broker_im_keller_2" })] }),
    });
    await toConnection(wrapper);
    await fill(wrapper);
    await field(wrapper, "base_topic", "");
    await wrapper.get("#sf-qos").setValue("1");
    await click(wrapper, "test-broker");
    await click(wrapper, "wizard-next");
    await get(wrapper, "new-devices").setValue(false);
    await get(wrapper, "choice-m:a").setValue("all");
    await get(wrapper, "choice-m:b").setValue("some"); // nothing ticked: as the switch says
    await click(wrapper, "create-export");
    const body = readPath(sent(api, ADD), 0);
    expect(readPath(body, "integration", "id")).toBe("broker_im_keller_3");
    expect(readPath(body, "resource", "id")).toBe("broker_im_keller_3_broker");
    expect(readPath(body, "integration", "settings")).toEqual({ qos: 1 });
    expect(readPath(body, "integration", "export_selection")).toEqual({ new_devices: false, devices: { "m:a": "all" } });
  });

  it("a double click sends one", async () => {
    let answer: (r: Response) => void = () => undefined;
    const { wrapper, api } = await open({ [ADD]: () => new Promise<Response>((done) => (answer = done)) });
    await toSend(wrapper);
    await get(wrapper, "create-export").trigger("click");
    await get(wrapper, "create-export").trigger("click");
    await flushPromises();
    answer(created());
    await settle();
    expect(sent(api, ADD)).toHaveLength(1);
  });

  it.each(["base_topic_taken", "base_topic_reserved"])("%s goes back to the base topic", async (code) => {
    const answers = [() => issue("base_topic", code), created];
    const { wrapper, api } = await open({ [ADD]: () => defined(answers.shift())() });
    await toSend(wrapper);
    await get(wrapper, "choice-m:a").setValue("none");
    await get(wrapper, "new-devices").setValue(false);
    await click(wrapper, "create-export");
    expect(onStep(wrapper)).toContain("Verbindung");
    const message = get(wrapper, "error-base_topic").text();
    const expected = translateIssue({ code, params: {}, message: "", hint: "" });
    expect(expected.message).not.toBe(code); // the UI has a text for it
    expect(message).toContain(expected.message);
    expect(message).toContain(expected.hint);
    await field(wrapper, "base_topic", "haus/keller");
    expect(find(wrapper, "error-base_topic").exists()).toBe(false);
    await click(wrapper, "wizard-next");
    expect(instance(get(wrapper, "new-devices").element, HTMLInputElement).checked).toBe(false);
    await get(wrapper, "choice-m:b").setValue("all");
    await click(wrapper, "create-export");
    const second = readPath(sent(api, ADD), 1);
    expect(readPath(second, "integration", "settings")).toEqual({ base_topic: "haus/keller" });
    expect(readPath(second, "integration", "export_selection")).toEqual({ new_devices: false, devices: { "m:b": "all" } });
  });

  it("a finding at a field under Erweitert opens it", async () => {
    const { wrapper } = await open({ [ADD]: () => issue("qos", "too_large") });
    await toSend(wrapper);
    await click(wrapper, "create-export");
    expect(instance(get(wrapper, "export-advanced").element, HTMLDetailsElement).open).toBe(true);
    expect(get(wrapper, "error-qos").text()).toContain("Der Wert darf höchstens");
  });

  it("an address that is not allowed is said at the address", async () => {
    const { wrapper } = await open({ [ADD]: () => refused(422, "address_not_allowed") });
    await toSend(wrapper);
    await click(wrapper, "create-export");
    expect(onStep(wrapper)).toContain("Verbindung");
    expect(get(wrapper, "net-host-error").text()).toContain("Heimnetz");
  });

  it("an address the test does not accept is said at the address", async () => {
    const { wrapper } = await open({ [TEST]: () => refused(422, "unsupported_host") });
    await toConnection(wrapper);
    await fill(wrapper);
    await click(wrapper, "test-broker");
    expect(get(wrapper, "net-host-error").text()).toContain("localhost");
    expect(find(wrapper, "anyway").exists()).toBe(false);
  });

  it("a device that vanished keeps the step and reads the devices again", async () => {
    const { wrapper, api } = await open({
      [ADD]: () => refused(422, "invalid_parameter", { name: "integration.export_selection.devices" }),
    });
    await toSend(wrapper);
    const before = sent(api, "GET /api/v1/devices").length;
    await click(wrapper, "create-export");
    expect(onStep(wrapper)).toContain("Was senden");
    expect(get(wrapper, "create-failure").text()).toContain("gibt es nicht mehr");
    expect(sent(api, "GET /api/v1/devices").length).toBeGreaterThan(before);
  });

  it("a pick of a device that is gone is not sent", async () => {
    let devices = EXPORT_DEVICES;
    const { wrapper, api } = await open({ "GET /api/v1/devices": () => reply(200, devices) });
    await toSend(wrapper);
    await get(wrapper, "choice-m:b").setValue("none");
    devices = { items: devices.items.filter((d) => d.uid !== "m:b") };
    await useDevices().loadAll();
    await click(wrapper, "create-export");
    expect(readPath(sent(api, ADD), 0, "integration", "export_selection", "devices")).toEqual({});
  });

  it.each([
    ["a lost answer", lost],
    ["id_taken", () => refused(409, "id_taken")],
  ])("after %s a target that is there counts as added", async (_name, answer) => {
    let items: unknown[] = [];
    const { wrapper, api } = await open({
      "GET /api/v1/exports": () => reply(200, { revision: 7, items }),
      [ADD]: () => {
        items = [exportTarget({ id: "broker_im_keller" })];
        return answer();
      },
    });
    await toSend(wrapper);
    await click(wrapper, "create-export");
    expect(router.currentRoute.value.path).toBe("/exporte/ziel/broker_im_keller");
    expect(sent(api, ADD)).toHaveLength(1);
  });

  it("after a lost answer without the target the next try takes the same id", async () => {
    const answers = [lost, created];
    const { wrapper, api } = await open({ [ADD]: () => defined(answers.shift())() });
    await toSend(wrapper);
    await click(wrapper, "create-export");
    expect(get(wrapper, "create-failure").text()).toContain("nicht erreichbar");
    await click(wrapper, "create-export");
    expect(sent(api, ADD).map((b) => readPath(b, "integration", "id"))).toEqual(["broker_im_keller", "broker_im_keller"]);
  });

  it("after id_taken without a matching target the next try takes the next id", async () => {
    const answers = [() => refused(409, "id_taken"), created];
    const { wrapper, api } = await open({ [ADD]: () => defined(answers.shift())() });
    await toSend(wrapper);
    await click(wrapper, "create-export");
    await click(wrapper, "create-export");
    expect(sent(api, ADD).map((b) => readPath(b, "integration", "id"))).toEqual(["broker_im_keller", "broker_im_keller_2"]);
  });

  it("shows no save while the devices cannot be read, and reads them again on request", async () => {
    let down = true;
    const { wrapper, api } = await open({
      "GET /api/v1/devices": () => (down ? refused(503, "config_unavailable") : reply(200, EXPORT_DEVICES)),
    });
    await toSend(wrapper);
    expect(get(wrapper, "devices-failed").text()).toContain("Geräte");
    expect(disabled(wrapper, "create-export")).toBe(true);
    await useExportWizard().create();
    expect(sent(api, ADD)).toHaveLength(0);
    down = false;
    await click(wrapper, "devices-retry");
    expect(find(wrapper, "choice-m:a").exists()).toBe(true);
    expect(disabled(wrapper, "create-export")).toBe(false);
  });

  it("does not save before the devices of this visit are there, even with an older list", async () => {
    const gate: { open?: (r: Response) => void } = {};
    let slow = false;
    const { wrapper, api } = await open({
      "GET /api/v1/devices": () => (slow ? new Promise<Response>((done) => (gate.open = done)) : reply(200, EXPORT_DEVICES)),
    });
    slow = true;
    await toSend(wrapper);
    expect(get(wrapper, "devices-loading").text()).toContain("geladen");
    expect(find(wrapper, "choice-m:a").exists()).toBe(false);
    expect(disabled(wrapper, "create-export")).toBe(true);
    await useExportWizard().create();
    expect(sent(api, ADD)).toHaveLength(0);
    defined(gate.open)(reply(200, EXPORT_DEVICES));
    await settle();
    expect(find(wrapper, "choice-m:a").exists()).toBe(true);
    expect(disabled(wrapper, "create-export")).toBe(false);
  });

  it.each([
    ["the check also failed", true],
    ["the check came too early", false],
  ])("a target that appears after a lost answer (%s) is not added a second time", async (_name, checkFails) => {
    let items: unknown[] = [];
    let down = false;
    const { wrapper, api } = await open({
      "GET /api/v1/exports": () => (down ? lost() : reply(200, { revision: 7, items })),
      [ADD]: () => {
        down = checkFails;
        return lost();
      },
    });
    await toSend(wrapper);
    await click(wrapper, "create-export");
    expect(router.currentRoute.value.name).toBe("export-new");
    down = false;
    items = [exportTarget({ id: "broker_im_keller" })];
    await click(wrapper, "create-export");
    expect(sent(api, ADD)).toHaveLength(1);
    expect(router.currentRoute.value.path).toBe("/exporte/ziel/broker_im_keller");
  });

  it("an earlier try that arrives during the next one counts, whatever the next one is told", async () => {
    let items: unknown[] = [];
    const answers = [
      lost,
      () => {
        items = [exportTarget({ id: "broker_im_keller" })];
        return refused(409, "stale_revision");
      },
    ];
    const { wrapper, api } = await open({
      "GET /api/v1/exports": () => reply(200, { revision: 7, items }),
      [ADD]: () => defined(answers.shift())(),
    });
    await toSend(wrapper);
    await click(wrapper, "create-export");
    await click(wrapper, "create-export");
    expect(sent(api, ADD).map((b) => readPath(b, "integration", "id"))).toEqual(["broker_im_keller", "broker_im_keller"]);
    expect(router.currentRoute.value.path).toBe("/exporte/ziel/broker_im_keller");
  });

  it("keeps the id of a lost try when the name is changed meanwhile", async () => {
    const answers = [lost, created];
    const { wrapper, api } = await open({ [ADD]: () => defined(answers.shift())() });
    await toSend(wrapper);
    await click(wrapper, "create-export");
    useExportWizard().name = "Anderer Name";
    await click(wrapper, "create-export");
    expect(sent(api, ADD).map((b) => readPath(b, "integration", "id"))).toEqual(["broker_im_keller", "broker_im_keller"]);
  });

  it.each(["success", "cancel", "leaving"])("the password is gone after %s and was never stored", async (way) => {
    const { wrapper } = await open();
    await toSend(wrapper);
    const wizard = useExportWizard();
    expect(wizard.password).toBe("geheim-123");
    if (way === "success") await click(wrapper, "create-export");
    else if (way === "cancel") await click(wrapper, "wizard-cancel");
    else {
      await router.push("/geraete");
      await settle();
    }
    expect(wizard.password).toBe("");
    expect(router.currentRoute.value.fullPath).not.toContain("geheim");
    for (const storage of [localStorage, sessionStorage]) {
      expect(JSON.stringify(Object.entries(storage))).not.toContain("geheim-123");
    }
  });
});

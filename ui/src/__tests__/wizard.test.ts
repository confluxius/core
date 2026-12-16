import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import DevicesView from "../views/DevicesView.vue";
import { masterDoc, mockApi, nth, reply, sentBody, SETUP_METER, START, defined, isSentIntegration } from "./helpers";

const PLUGINS = {
  items: [{ id: "meter", name: "Zähler", form: [], suggested_roles: { obis_1_0_1_8_0_255: "grid_import" }, setup: SETUP_METER }],
};
const PORTS = {
  ports: [{ device: "/dev/ttyUSB0", path: "/dev/serial/by-id/ir", vendor_id: null, product_id: null, serial: null, description: "USB", busy: null }],
};
const LISTEN = { device: "/dev/ttyUSB0", found: { baudrate: 9600, format: "sml" }, tried: [] };
const CREATED = reply(201, { ok: true, state: "running", revision: 3, restart_required: false });

function routes(extra: Record<string, Response> = {}): Record<string, Response> {
  return {
    "GET /api/v1/setup/plugins": reply(200, PLUGINS),
    "GET /api/v1/system/ports": reply(200, PORTS),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
    ...extra,
  };
}

function store() {
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  return useWizard();
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("wizard store", () => {
  it("loads plugins and ports", async () => {
    mockApi(routes());
    const wizard = store();
    await wizard.loadPlugins();
    await wizard.loadPorts();
    expect(wizard.plugins.map((p) => p.id)).toEqual(["meter"]);
    expect(nth(wizard.ports, 0).device).toBe("/dev/ttyUSB0");
  });

  it("listen stores the result", async () => {
    const api = mockApi(routes({ "POST /api/v1/system/listen": reply(200, LISTEN) }));
    const wizard = store();
    await wizard.listen("/dev/ttyUSB0");
    expect(wizard.listenResult?.found).toEqual({ baudrate: 9600, format: "sml" });
    expect(defined(api.calls.find((c) => c.key.startsWith("POST"))).body).toEqual({ device: "/dev/ttyUSB0" });
    expect(wizard.busy).toBe(false);
  });

  it("a failed listen shows the error and keeps the wizard open", async () => {
    mockApi(routes({ "POST /api/v1/system/listen": reply(409, { error: { code: "listen_busy", params: {}, message: "busy" } }) }));
    const wizard = store();
    await wizard.listen("/dev/ttyUSB0");
    expect(wizard.error?.code).toBe("listen_busy");
    expect(wizard.listenResult).toBeNull();
  });

  it("a failed test keeps the wizard open with the answer", async () => {
    const answer = { ok: false, state: "failed", exit_code: 3, device: {}, identity: null, entities: [], items: [] };
    mockApi(routes({ "POST /api/v1/setup/test": reply(200, answer) }));
    const wizard = store();
    wizard.pluginId = "meter";
    wizard.step = 3;
    wizard.resource = { kind: "serial_stream", device: "/dev/ttyUSB0" };
    await wizard.runTest();
    expect(wizard.testResult?.ok).toBe(false);
    expect(wizard.step).toBe(3);
  });

  it("test sends plugin, resource, settings and address", async () => {
    const api = mockApi(routes({ "POST /api/v1/setup/test": reply(200, { ok: true, state: "ok", entities: [], items: [] }) }));
    const wizard = store();
    wizard.pluginId = "meter";
    wizard.resource = { kind: "serial_stream", device: "/dev/ttyUSB0", baudrate: 9600 };
    wizard.settings = { format: "sml" };
    wizard.address = 2;
    await wizard.runTest();
    expect(defined(api.calls.find((c) => c.key === "POST /api/v1/setup/test")).body).toEqual({
      plugin: "meter",
      resource: { kind: "serial_stream", device: "/dev/ttyUSB0", baudrate: 9600 },
      settings: { format: "sml" },
      address: 2,
    });
  });

  it("create sends the documented body with the base revision", async () => {
    const api = mockApi(routes({ "POST /api/v1/integrations": CREATED }));
    const wizard = store();
    wizard.pluginId = "meter";
    wizard.name = "Netzübergabe";
    wizard.resource = { kind: "serial_stream", device: "/dev/ttyUSB0", baudrate: 9600 };
    wizard.settings = { format: "sml" };
    const outcome = await wizard.create();
    expect(outcome).toEqual({ ok: true, state: "running", id: "netzuebergabe" });
    const body = sentBody(api, "POST /api/v1/integrations", isSentIntegration);
    expect(body.base_revision).toBe(2);
    expect(body.integration).toMatchObject({
      id: "netzuebergabe",
      plugin: "meter",
      settings: { format: "sml" },
      connection: { resource: "netzuebergabe_port" },
      title: "Netzübergabe",
    });
    expect(body.resource).toMatchObject({ id: "netzuebergabe_port", kind: "serial_stream", device: "/dev/ttyUSB0" });
  });

  it("an existing resource is used without a new entry", async () => {
    const api = mockApi(routes({ "POST /api/v1/integrations": CREATED }));
    const wizard = store();
    wizard.pluginId = "schueco_inverter";
    wizard.name = "Wechselrichter 2";
    wizard.existingResource = "bus1";
    wizard.address = 2;
    await wizard.create();
    const body = sentBody(api, "POST /api/v1/integrations", isSentIntegration);
    expect(body.resource).toBeUndefined();
    expect(body.integration.connection).toEqual({ resource: "bus1", address: 2 });
  });

  it("409 stale_revision offers a reload", async () => {
    const stale = reply(409, { error: { code: "stale_revision", params: { active: 5 }, message: "stale" } });
    mockApi(routes({ "POST /api/v1/integrations": stale }));
    const wizard = store();
    wizard.pluginId = "meter";
    wizard.name = "X";
    wizard.resource = { kind: "serial_stream", device: "/dev/ttyUSB0" };
    expect(await wizard.create()).toMatchObject({ ok: false, kind: "stale", active: 5 });
  });

  it("invalid carries the issues", async () => {
    const issue = { path: ["integrations", 0, "id"], code: "duplicate_id", params: {}, message: "m", hint: "h" };
    mockApi(
      routes({
        "POST /api/v1/integrations": reply(422, { error: { code: "invalid", params: {}, message: "x" }, issues: [issue] }),
      }),
    );
    const wizard = store();
    wizard.pluginId = "meter";
    wizard.name = "X";
    wizard.resource = { kind: "serial_stream", device: "/dev/ttyUSB0" };
    expect(await wizard.create()).toMatchObject({ ok: false, kind: "invalid", issues: [issue] });
  });

  it("back keeps the inputs, reset clears everything", async () => {
    mockApi(routes());
    const wizard = store();
    await wizard.loadPlugins();
    wizard.choosePlugin("meter");
    wizard.step = 2;
    wizard.settings = { format: "sml" };
    wizard.name = "Netz";
    wizard.back();
    expect(wizard.step).toBe(1);
    expect(wizard.settings).toEqual({ format: "sml" });
    wizard.next();
    expect(wizard.step).toBe(2);
    wizard.reset();
    expect(wizard.pluginId).toBe("");
    expect(wizard.step).toBe(0);
    expect(wizard.settings).toEqual({});
    expect(wizard.name).toBe("");
    expect(wizard.testResult).toBeNull();
  });
});

describe("device list", () => {
  it("the add button is active and leads to the wizard", async () => {
    mockApi({
      "GET /api/v1/ui/start": reply(200, START),
      "GET /api/v1/devices": reply(200, { items: [] }),
      "GET /api/v1/entities": reply(200, { items: [] }),
      "GET /api/v1/states": reply(200, { items: [] }),
      "GET /api/v1/integrations": reply(200, { items: [] }),
    });
    const pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    const router = createAppRouter(createMemoryHistory());
    await router.push("/geraete");
    await router.isReady();
    const wrapper = mount(DevicesView, { global: { plugins: [pinia, router] } });
    await flushPromises();
    const button = wrapper.get("[data-test=add-device]");
    expect(button.attributes("disabled")).toBeUndefined();
    await button.trigger("click");
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("add-device"));
  });
});

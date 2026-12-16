import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import de from "../locales/de.json";
import en from "../locales/en.json";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { addressKey, useWizard } from "../stores/wizard";
import { language, translateIssue } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { masterDoc, mockApi, nth, reply, sentBody, SETUP_METER, SETUP_SCHUECO, START, defined, instance, isSentIntegration, isSentTest, shaped } from "./helpers";

const PLUGINS = {
  items: [
    { id: "meter", name: "Zähler", form: [], suggested_roles: {}, profiles: [], setup: SETUP_METER },
    {
      id: "schueco_inverter",
      setup: SETUP_SCHUECO,
      name: "Schüco",
      form: [],
      suggested_roles: {},
      profiles: [
        {
          key: "sgi_3502",
          manufacturer: "Schüco",
          model: "SGI 3502",
          produces_pv: true,
          variants: [{ name: "serial", defaults: { baudrate: 9600, bytesize: 8, parity: "N", stopbits: 1 } }, { name: "tcp", defaults: {} }],
        },
      ],
    },
  ],
};
const PORTS = {
  ports: [
    { device: "/dev/ttyUSB0", path: "p0", vendor_id: null, product_id: null, serial: null, description: "RS485-Adapter", busy: null },
    { device: "/dev/ttyUSB1", path: "p1", vendor_id: null, product_id: null, serial: "0042", description: "RS485-Adapter 2", busy: "resource:sgi_bus", busy_adapter: "schueco" },
    { device: "/dev/ttyUSB2", path: "p2", vendor_id: null, product_id: null, serial: "0036", description: "CP2102 USB to UART Bridge Controller", busy: "resource:zaehler_port", busy_adapter: "" },
  ],
};
const GOOD = {
  ok: true,
  state: "ok",
  exit_code: 0,
  device: {},
  identity: { model: "SG3502", firmware: null, serial: null, checks: [], suggestions: ["sgi_3502"] },
  entities: [
    { point: "ac_power", value: "776", quality: "valid", unit: "W", role_default: "pv_production", role_suggested: null },
    { point: "temperature", value: "27", quality: "valid", unit: "°C", role_default: null, role_suggested: null },
    {
      point: "status",
      value: "mpp_search",
      quality: "valid",
      unit: null,
      entity_type: "sensor",
      name_text: "Status",
      value_texts: { mpp_search: "MPP-Suche" },
      role_default: null,
      role_suggested: null,
    },
    {
      point: "fan_locked",
      value: true,
      quality: "valid",
      unit: null,
      entity_type: "sensor",
      name_text: "Lüfter blockiert",
      value_texts: {},
      role_default: null,
      role_suggested: null,
    },
  ],
  items: [],
};
const BAD = { ok: false, state: "failed", exit_code: 3, device: {}, identity: null, entities: [], items: [] };
const CREATED = reply(201, { ok: true, state: "running", revision: 3, restart_required: false });

function base(extra: Record<string, Response> = {}): Record<string, Response> {
  return {
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, PLUGINS),
    "GET /api/v1/system/ports": reply(200, PORTS),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
    ...extra,
  };
}

async function open(extra: Record<string, Response> = {}) {
  const api = mockApi(base(extra));
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete/neu");
  await router.isReady();
  const wrapper = mount(AddDeviceView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper, api, router, wizard: useWizard() };
}

type W = ReturnType<typeof mount>;

async function click(wrapper: W, selector: string) {
  await wrapper.get(selector).trigger("click");
  await flushPromises();
}

async function toAddress(wrapper: W, device = "/dev/ttyUSB0") {
  await click(wrapper, "[data-test=kind-schueco_inverter]");
  await wrapper.get(`[data-test='port-${device}']`).setValue(true);
  await click(wrapper, "[data-test=wizard-next]");
}

async function toTest(wrapper: W) {
  await toAddress(wrapper);
  await wrapper.get("#wizard-address").setValue("1");
  await click(wrapper, "[data-test=wizard-next]");
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("wizard, Schüco inverter", () => {
  it("a bus query needs an explicit click and warns", async () => {
    const { wrapper, api } = await open({ "POST /api/v1/setup/test": reply(200, GOOD) });
    await toAddress(wrapper);
    expect(wrapper.get("[data-test=bus-warning]").text()).toContain("gesendet");
    expect(api.calls.some((c) => c.key === "POST /api/v1/setup/test")).toBe(false);
    await click(wrapper, "[data-test=query-bus]");
    const tests = api.calls.filter((c) => c.key === "POST /api/v1/setup/test");
    expect(tests.length).toBeGreaterThan(0);
    expect(shaped(nth(tests, 0).body, isSentTest).address).toBe(1);
    expect(wrapper.get("[data-test=bus-found]").text()).toContain("1");
  });

  it("the test shows identity and the matching profile", async () => {
    const { wrapper, api } = await open({ "POST /api/v1/setup/test": reply(200, GOOD) });
    await toTest(wrapper);
    expect(wrapper.get("[data-test=identity]").text()).toContain("SG3502");
    expect(wrapper.get("[data-test=identity]").text()).toContain("SGI 3502");
    expect(wrapper.get("[data-test=test-values]").text()).toContain("776");
    const values = wrapper.get("[data-test=test-values]").text();
    expect(values).toContain("Status");
    expect(values).toContain("MPP-Suche");
    expect(values).not.toContain("mpp_search");
    expect(values).toContain("Lüfter blockiert");
    expect(values).toContain("ja");
    expect(values).not.toContain("true");
    const body = sentBody(api, "POST /api/v1/setup/test", isSentTest);
    expect(body).toMatchObject({
      plugin: "schueco_inverter",
      profile: "sgi_3502",
      variant: "serial",
      address: 1,
      resource: { kind: "serial", adapter: "schueco", device: "/dev/ttyUSB0", baudrate: 9600 },
    });
  });

  it("the suggested name is the kind of device and its address on the bus", async () => {
    await open({ "POST /api/v1/setup/test": reply(200, GOOD) }).then(({ wrapper }) => toTest(wrapper));
    expect(useWizard().name).toBe("Schüco 1");
  });

  it("a failed test allows create anyway with a night hint", async () => {
    const { wrapper } = await open({ "POST /api/v1/setup/test": reply(200, BAD) });
    await toTest(wrapper);
    expect(wrapper.get("[data-test=test-night]").text()).toContain("Nacht");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    await click(wrapper, "[data-test=create-anyway]");
    expect(wrapper.find("#wizard-name").exists()).toBe(true);
  });

  it("a device without solar power gets no night hint when its test fails", async () => {
    const { wrapper } = await open({ "POST /api/v1/setup/test": reply(200, BAD) });
    const plugin = defined(useWizard().plugins.find((p) => p.id === "schueco_inverter"));
    nth(plugin.profiles ?? [], 0).produces_pv = false;
    await toTest(wrapper);
    expect(wrapper.find("[data-test=test-failed]").exists()).toBe(true);
    expect(wrapper.find("[data-test=test-night]").exists()).toBe(false);
  });

  it("a port that a meter holds cannot be chosen, and ports are named for people", async () => {
    const { wrapper } = await open();
    await click(wrapper, "[data-test=kind-schueco_inverter]");
    expect(wrapper.get("[data-test='port-/dev/ttyUSB2']").attributes("disabled")).toBeDefined();
    const row = wrapper.get("[data-test='port-row-/dev/ttyUSB2']").text();
    expect(row).toContain("Seriennummer 0036");
    expect(row).toContain("zaehler");
    expect(row).not.toContain("mitbenutzt");
    expect(wrapper.get("[data-test='port-/dev/ttyUSB1']").attributes("disabled")).toBeUndefined();
  });

  it("the note on a shared connection speaks in the plural when several devices read over it", async () => {
    const { wrapper } = await open({
      "GET /api/v1/setup/resources?taken=sgi_bus": reply(200, {
        items: [
          { address: "1", id: "sgi_1", title: "WR 1" },
          { address: "2", id: "sgi_2", title: "WR 2" },
        ],
      }),
    });
    await click(wrapper, "[data-test=kind-schueco_inverter]");
    await wrapper.get("[data-test='port-/dev/ttyUSB1']").setValue(true);
    await click(wrapper, "[data-test=wizard-next]");
    await wrapper.get("#wizard-address").setValue("3");
    await click(wrapper, "[data-test=wizard-next]");
    expect(wrapper.get("[data-test=test-shared]").text()).toContain("über die schon WR 1, WR 2 lesen.");
  });

  it("a second inverter reuses the existing resource and is tested over it", async () => {
    const { wrapper, api } = await open({
      "GET /api/v1/setup/resources?taken=sgi_bus": reply(200, { items: [{ address: "1", id: "sgi_1", title: "WR 1" }] }),
      "POST /api/v1/setup/test": reply(200, GOOD),
      "POST /api/v1/integrations": CREATED,
    });
    await click(wrapper, "[data-test=kind-schueco_inverter]");
    const row = wrapper.get("[data-test='port-row-/dev/ttyUSB1']");
    expect(row.text()).toContain("mitbenutzt");
    await wrapper.get("[data-test='port-/dev/ttyUSB1']").setValue(true);
    await click(wrapper, "[data-test=wizard-next]");
    await wrapper.get("#wizard-address").setValue("2");
    await click(wrapper, "[data-test=wizard-next]");
    // the note names the device that reads over the connection now, not the name of the connection
    expect(wrapper.get("[data-test=test-shared]").text()).toContain("über die schon WR 1 liest");
    expect(wrapper.get("[data-test=test-shared]").text()).not.toContain("sgi_bus");
    // the test borrows the running connection: only its id goes out, no port of its own
    const sent = sentBody(api, "POST /api/v1/setup/test", isSentTest);
    expect(sent.resource).toEqual({ id: "sgi_bus" });
    expect(sent.address).toBe(2);
    await click(wrapper, "[data-test=wizard-next]");
    await wrapper.get("#wizard-name").setValue("Wechselrichter 2");
    await click(wrapper, "[data-test=wizard-next]");
    await click(wrapper, "[data-test=create]");
    const body = sentBody(api, "POST /api/v1/integrations", isSentIntegration);
    expect(body.resource).toBeUndefined();
    expect(body.integration.connection).toEqual({ resource: "sgi_bus", address: 2 });
  });

  it("a second inverter at an address of the bus another device uses cannot go on", async () => {
    const { wrapper } = await open({
      "GET /api/v1/setup/resources?taken=sgi_bus": reply(200, {
        items: [{ address: "1", id: "sgi_1", title: "Wechselrichter 1" }],
      }),
    });
    await click(wrapper, "[data-test=kind-schueco_inverter]");
    await wrapper.get("[data-test='port-/dev/ttyUSB1']").setValue(true);
    await click(wrapper, "[data-test=wizard-next]");
    await wrapper.get("#wizard-address").setValue("1");
    await flushPromises();
    expect(wrapper.get("[data-test=address-taken]").text()).toContain("„Wechselrichter 1“");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    await wrapper.get("#wizard-address").setValue("2");
    await flushPromises();
    expect(wrapper.find("[data-test=address-taken]").exists()).toBe(false);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
  });

  it("compares addresses as the server does, and names the other device when the server refuses", () => {
    expect([addressKey(225), addressKey("225"), addressKey(" 0225 "), addressKey("+225")]).toEqual(["225", "225", "225", "225"]);
    expect([addressKey(null), addressKey(""), addressKey("A1")]).toEqual(["", "", "A1"]);
    const shown = translateIssue({ code: "address_taken", params: { address: "225", device: "Batteriewächter" }, message: "" });
    expect(shown.message).toBe("Die Adresse 225 ist an dieser Verbindung schon an das Gerät „Batteriewächter“ vergeben.");
  });

  it("a new bus asks for no taken addresses", async () => {
    const { wrapper, api } = await open();
    await toAddress(wrapper);
    await wrapper.get("#wizard-address").setValue("1");
    await flushPromises();
    expect(api.calls.some((c) => c.key.includes("taken="))).toBe(false);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
  });

  it("create posts profile, variant and address", async () => {
    const { wrapper, api } = await open({
      "POST /api/v1/setup/test": reply(200, GOOD),
      "POST /api/v1/integrations": CREATED,
    });
    await toTest(wrapper);
    await click(wrapper, "[data-test=wizard-next]");
    await wrapper.get("#wizard-name").setValue("Wechselrichter Süd");
    expect(instance(wrapper.get("[data-test=role-ac_power]").element, HTMLSelectElement).value).toBe("pv_production");
    await click(wrapper, "[data-test=wizard-next]");
    await click(wrapper, "[data-test=create]");
    const body = sentBody(api, "POST /api/v1/integrations", isSentIntegration);
    expect(body.integration).toMatchObject({
      id: "wechselrichter_sued",
      plugin: "schueco_inverter",
      profile: "sgi_3502",
      variant: "serial",
      connection: { resource: "wechselrichter_sued_port", address: 1 },
      entities: { ac_power: { role: "pv_production" } },
    });
    expect(body.resource).toEqual({
      id: "wechselrichter_sued_port",
      kind: "serial",
      adapter: "schueco",
      device: "/dev/ttyUSB0",
      baudrate: 9600,
      bytesize: 8,
      parity: "N",
      stopbits: 1,
    });
  });

  it("all wizard texts exist in both languages", () => {
    const keys = Object.keys(de).filter((k) => k.startsWith("wizard."));
    for (const key of keys) expect(Object.keys(en), key).toContain(key);
    for (const key of Object.keys(en).filter((k) => k.startsWith("wizard."))) {
      expect(Object.keys(de), key).toContain(key);
    }
    expect(keys).toContain("wizard.address.bus_warning");
  });
});

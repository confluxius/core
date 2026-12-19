import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import de from "../locales/de.json";
import en from "../locales/en.json";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { masterDoc, mockApi, reply, sentBody, SETUP_METER, SETUP_SCHUECO, START, instance, isSentIntegration } from "./helpers";

const PLUGINS = {
  items: [
    {
      id: "meter",
      name: "Zähler",
      form: [],
      suggested_roles: { obis_1_0_1_8_0_255: "grid_import", obis_1_0_2_8_0_255: "grid_export" },
      setup: SETUP_METER,
    },
    { id: "schueco_inverter", name: "Schüco", form: [], suggested_roles: {}, setup: SETUP_SCHUECO },
  ],
};
const PORTS = {
  ports: [
    { device: "/dev/ttyUSB0", path: "/dev/serial/by-id/ir", vendor_id: "10c4", product_id: "ea60", serial: null, description: "USB-Lesekopf", busy: null },
    { device: "/dev/ttyUSB1", path: "/dev/serial/by-id/bus", vendor_id: null, product_id: null, serial: null, description: "RS485", busy: "resource:sgi_bus" },
  ],
};
const FOUND = {
  device: "/dev/ttyUSB0",
  found: {
    baudrate: 9600,
    bytesize: 8,
    parity: "N",
    stopbits: 1,
    format: "sml",
    server_id: "1EMH0012345",
    manufacturer: "EMH",
    known: ["1-0:1.8.0*255", "1-0:2.8.0*255", "1-0:16.7.0*255", "1-0:32.7.0*255"],
    unknown: [],
    coarse_counters: false,
  },
  tried: [],
};
const SILENT = { device: "/dev/ttyUSB0", found: null, tried: [{ baudrate: 9600, outcome: "silent" }] };
const CREATED = reply(201, { ok: true, state: "running", revision: 3, restart_required: false });

function base(extra: Record<string, Response> = {}): Record<string, Response> {
  return {
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, PLUGINS),
    "GET /api/v1/system/ports": reply(200, PORTS),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [{ id: "netz", plugin: "meter", state: "running" }] }),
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

async function toListen(wrapper: ReturnType<typeof mount>) {
  await wrapper.get("[data-test=kind-meter]").trigger("click");
  await flushPromises();
  await wrapper.get("[data-test='port-/dev/ttyUSB0']").setValue(true);
  await wrapper.get("[data-test=wizard-next]").trigger("click");
  await flushPromises();
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("wizard, SML meter", () => {
  it("lists ports and greys busy ones", async () => {
    const { wrapper } = await open();
    await wrapper.get("[data-test=kind-meter]").trigger("click");
    await flushPromises();
    const free = wrapper.get("[data-test='port-/dev/ttyUSB0']");
    const busy = wrapper.get("[data-test='port-/dev/ttyUSB1']");
    expect(free.attributes("disabled")).toBeUndefined();
    expect(busy.attributes("disabled")).toBeDefined();
    expect(wrapper.get("[data-test='port-row-/dev/ttyUSB1']").text()).toContain("sgi_bus");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    await free.setValue(true);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
  });

  it("shows an own name from /dev first and the USB socket of each adapter", async () => {
    const named = {
      ports: [
        { device: "/dev/zaehler", path: "/dev/ttyUSB0", vendor_id: "10c4", product_id: "ea60", serial: "0035", description: "CP2102", busy: null, names: ["zaehler"], usb_port: "1.2" },
        { device: "/dev/ttyAMA0", path: "/dev/ttyAMA0", vendor_id: null, product_id: null, serial: null, description: null, busy: null, names: [], usb_port: null },
      ],
    };
    const { wrapper } = await open({ "GET /api/v1/system/ports": reply(200, named) });
    await wrapper.get("[data-test=kind-meter]").trigger("click");
    await flushPromises();
    const row = wrapper.get("[data-test='port-row-/dev/zaehler']");
    expect(row.get("b").text()).toBe("zaehler");
    expect(row.text()).toContain("CP2102");
    expect(row.get("[data-test=usb-socket]").text()).toBe("USB-Buchse 1.2");
    const uart = wrapper.get("[data-test='port-row-/dev/ttyAMA0']");
    expect(uart.get("b").text()).toBe("Interne serielle Schnittstelle");
    expect(uart.find("[data-test=usb-socket]").exists()).toBe(false);
  });

  it("listen shows values and proposes roles", async () => {
    const { wrapper } = await open({ "POST /api/v1/system/listen": reply(200, FOUND) });
    await toListen(wrapper);
    expect(wrapper.get("[data-test=found]").text()).toContain("SML");
    expect(wrapper.get("[data-test=found]").text()).toContain("9600");
    expect(wrapper.get("[data-test=found]").text()).toContain("1EMH0012345");
    // the values by name; an unknown one by its short code
    expect(wrapper.get("[data-test=found]").text()).toContain("Bezug gesamt (1.8.0), Einspeisung gesamt (2.8.0), Wirkleistung (16.7.0)");
    expect(wrapper.get("[data-test=found]").text()).toContain("Wirkleistung (16.7.0), 32.7.0");
    expect(wrapper.get("[data-test=found]").text()).not.toContain("1-0:1.8.0*255");
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    const grid = instance(wrapper.get("[data-test=role-obis_1_0_1_8_0_255]").element, HTMLSelectElement);
    expect(grid.value).toBe("grid_import");
    expect(instance(wrapper.get("[data-test=role-obis_1_0_2_8_0_255]").element, HTMLSelectElement).value).toBe("grid_export");
    expect(wrapper.find("[data-test=role-obis_1_0_16_7_0_255]").exists()).toBe(false);
    expect(instance(wrapper.get("#wizard-name").element, HTMLInputElement).value).toContain("EMH");
  });

  it("no telegram explains and allows a retry", async () => {
    let calls = 0;
    const { wrapper } = await open({});
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init: RequestInit = {}) => {
        const key = `${init.method ?? "GET"} ${url}`;
        if (key === "POST /api/v1/system/listen") {
          calls += 1;
          return reply(200, calls === 1 ? SILENT : FOUND);
        }
        const found = base()[key];
        if (!found) throw new Error(`unexpected ${key}`);
        return found.clone();
      }),
    );
    await toListen(wrapper);
    expect(wrapper.get("[data-test=no-telegram]").text()).toContain("Lesekopf");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    await wrapper.get("[data-test=retry-listen]").trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-test=found]").exists()).toBe(true);
  });

  async function fillAndCreate(extra: Record<string, Response>) {
    const opened = await open({ "POST /api/v1/system/listen": reply(200, FOUND), ...extra });
    const { wrapper } = opened;
    await toListen(wrapper);
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    await wrapper.get("#wizard-name").setValue("Netzübergabe");
    await wrapper.get("[data-test=role-obis_1_0_2_8_0_255]").setValue("none");
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    return opened;
  }

  it("create posts resource and integration with roles", async () => {
    const { wrapper, api } = await fillAndCreate({ "POST /api/v1/integrations": CREATED });
    expect(wrapper.get("[data-test=summary]").text()).toContain("Netzübergabe");
    expect(wrapper.get("[data-test=summary]").text()).toContain("SML");
    expect(wrapper.get("[data-test=summary]").text()).not.toMatch(/\bsml\b/);
    await wrapper.get("[data-test=create]").trigger("click");
    await flushPromises();
    const body = sentBody(api, "POST /api/v1/integrations", isSentIntegration);
    expect(body.base_revision).toBe(2);
    expect(body.integration).toMatchObject({
      id: "netzuebergabe",
      plugin: "meter",
      settings: { format: "sml" },
      entities: { obis_1_0_1_8_0_255: { role: "grid_import" }, obis_1_0_2_8_0_255: { role: "none" } },
      connection: { resource: "netzuebergabe_port" },
    });
    expect(body.resource).toEqual({
      id: "netzuebergabe_port",
      kind: "serial_stream",
      device: "/dev/ttyUSB0",
      baudrate: 9600,
      bytesize: 8,
      parity: "N",
      stopbits: 1,
    });
  });

  it("an id that is taken gets a counter", async () => {
    const { wrapper, api } = await open({
      "POST /api/v1/system/listen": reply(200, FOUND),
      "POST /api/v1/integrations": CREATED,
    });
    await toListen(wrapper);
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    await wrapper.get("#wizard-name").setValue("Netz");
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=create]").trigger("click");
    await flushPromises();
    const body = sentBody(api, "POST /api/v1/integrations", isSentIntegration);
    expect(body.integration.id).toBe("netz_2");
    expect(body.integration.connection.resource).toBe("netz_2_port");
  });

  it("shows the state after create on the device list", async () => {
    const { wrapper, router } = await fillAndCreate({ "POST /api/v1/integrations": CREATED });
    await wrapper.get("[data-test=create]").trigger("click");
    await flushPromises();
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("devices"));
    expect(router.currentRoute.value.query).toMatchObject({ added: "netzuebergabe", state: "running" });
  });

  it("a failed create shows the reason and keeps the inputs", async () => {
    const failed = reply(502, { error: { code: "start_failed", params: { cause: "start_failed" }, message: "x" }, rolled_back: true });
    const { wrapper, wizard, router } = await fillAndCreate({ "POST /api/v1/integrations": failed });
    await wrapper.get("[data-test=create]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=create-error]").text()).toContain("zurückgenommen");
    expect(router.currentRoute.value.name).toBe("add-device");
    expect(wizard.name).toBe("Netzübergabe");
    expect(wizard.resource?.device).toBe("/dev/ttyUSB0");
    expect(wrapper.get("[data-test=create]").attributes("disabled")).toBeUndefined();
  });

  it("works at phone width without a fixed width", async () => {
    const { wrapper } = await open();
    expect(wrapper.html()).not.toMatch(/style="[^"]*width:\s*\d+px/);
    expect(wrapper.find(".steps").exists()).toBe(true);
  });

  it("all wizard texts exist in German and English", () => {
    const keys = Object.keys(de).filter((k) => k.startsWith("wizard."));
    expect(keys.length).toBeGreaterThan(20);
    for (const key of keys) {
      expect(Object.keys(en), key).toContain(key);
    }
    for (const key of Object.keys(en).filter((k) => k.startsWith("wizard."))) {
      expect(Object.keys(de), key).toContain(key);
    }
  });
});

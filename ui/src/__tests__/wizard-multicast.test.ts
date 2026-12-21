import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { attachment, defined, masterDoc, mockApi, reply, START, type SentIntegration } from "./helpers";

const GROUP = "239.12.255.254";
const PLUGIN = {
  id: "sma_energy_meter",
  name: "SMA Energy Meter",
  form: [],
  suggested_roles: {},
  setup: {
    attachment: attachment("multicast", { multicast: { group: GROUP, port: 9522 } }),
    steps: ["connection", "detect", "test", "name"],
  },
  profiles: [],
};
const CREATED = reply(201, { ok: true, state: "running", revision: 3, restart_required: false });
const HEARD = {
  items: [
    { address: "1900000001", label: "SMA Energy Meter 2.0", summary: "Bezug 1,2 kW", taken_by: "" },
    { address: "1900000002", label: "Sunny Home Manager 2.0", summary: "<b>Einspeisung</b>", taken_by: "Zähler Keller" },
  ],
  heard: 12,
  truncated: false,
};
let created: SentIntegration | null = null;
let tested: Record<string, unknown> | null = null;
let testOk = true;
let testBody: Record<string, unknown> | null = null;

async function open(listen: unknown = HEARD, resources: unknown[] = [], extra: Record<string, Response> = {}) {
  created = null;
  tested = null;
  testOk = true;
  const api = mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, { items: [PLUGIN] }),
    "GET /api/v1/system/ports": reply(200, { ports: [] }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
    "GET /api/v1/setup/resources?kind=multicast": reply(200, { items: resources }),
    "POST /api/v1/setup/multicast/listen": reply(200, listen),
    "POST /api/v1/setup/test": (init: RequestInit) => {
      tested = JSON.parse(String(init.body));
      return reply(200, testBody ?? { ok: testOk, state: testOk ? "ok" : "error", entities: [] });
    },
    "POST /api/v1/integrations": (init: RequestInit) => {
      created = JSON.parse(String(init.body));
      return CREATED.clone();
    },
    ...extra,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete/neu");
  await router.isReady();
  const wrapper = mount(AddDeviceView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  const wizard = useWizard();
  wizard.choosePlugin("sma_energy_meter");
  await flushPromises();
  return { wrapper, api, wizard };
}

async function atDetect(listen: unknown = HEARD, resources: unknown[] = []) {
  const opened = await open(listen, resources);
  opened.wizard.next();
  await flushPromises();
  return opened;
}

beforeEach(() => {
  testBody = null;
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("the multicast connection step", () => {
  it("says the meter sends by itself and that confluxius only listens", async () => {
    const { wrapper, wizard } = await open();
    expect(wizard.attachmentKind).toBe("multicast");
    expect(wrapper.text()).toContain("confluxius hört nur zu und sendet nichts");
    expect(wrapper.get("[data-test=search-meters]").text()).toBe("Zähler suchen");
  });
});

describe("the listen step", () => {
  it("lists the senders and disables a taken one", async () => {
    const { wrapper } = await atDetect();
    expect(wrapper.text()).toContain("Gefunden in 5 Sekunden:");
    const free = wrapper.get("[data-test=sender-1900000001]");
    expect(free.attributes("disabled")).toBeUndefined();
    const taken = wrapper.get("[data-test=sender-1900000002]");
    expect(taken.attributes("disabled")).toBeDefined();
    const row = wrapper.get("[data-test=sender-row-1900000002]").text();
    expect(row).toContain("Seriennummer …0002");
    expect(row).not.toContain("1900000002");
    expect(row).toContain("wird schon benutzt: „Zähler Keller“");
  });

  it("separates label, serial, summary and note by a space in the text", async () => {
    const { wrapper } = await atDetect();
    expect(wrapper.get("[data-test=sender-row-1900000001]").text()).toBe(
      "SMA Energy Meter 2.0 Seriennummer …0001 Bezug 1,2 kW",
    );
    expect(wrapper.get("[data-test=sender-row-1900000002]").text()).toBe(
      "Sunny Home Manager 2.0 Seriennummer …0002 <b>Einspeisung</b> wird schon benutzt: „Zähler Keller“",
    );
  });

  it("renders what the network sent as text, never as markup", async () => {
    const { wrapper } = await atDetect();
    expect(wrapper.findAll("b").map((b) => b.text())).not.toContain("Einspeisung");
    expect(wrapper.text()).toContain("<b>Einspeisung</b>");
  });

  it("chooses a sender: its serial becomes the address and the step may go on", async () => {
    const { wrapper, wizard } = await atDetect();
    await wrapper.get("[data-test=sender-1900000001]").setValue(true);
    expect(wizard.address).toBe("1900000001");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
  });

  it("says why nothing was found and offers the serial by hand", async () => {
    const { wrapper } = await atDetect({ items: [], heard: 0, truncated: false });
    expect(wrapper.text()).toContain("Kein Zähler gefunden.");
    expect(wrapper.text()).toContain("VLAN");
    expect(wrapper.find("[data-test=serial-input]").exists()).toBe(true);
    expect(wrapper.find("[data-test=retry-multicast]").exists()).toBe(true);
  });

  it("opens the manual field from the list and takes digits only, 1 to 10", async () => {
    const { wrapper, wizard } = await atDetect();
    expect(wrapper.find("[data-test=serial-input]").exists()).toBe(false);
    await wrapper.get("[data-test=manual-serial]").trigger("click");
    const input = wrapper.get("[data-test=serial-input]");
    await input.setValue("19000x");
    expect(wizard.address).toBeNull();
    expect(wrapper.find("[data-test=serial-bad]").exists()).toBe(true);
    await input.setValue("12345678901");
    expect(wizard.address).toBeNull();
    await input.setValue("1900000003");
    expect(wizard.address).toBe("1900000003");
    expect(wrapper.find("[data-test=serial-bad]").exists()).toBe(false);
  });

  it("refuses a serial no meter can have and drops leading zeros", async () => {
    const { wrapper, wizard } = await atDetect();
    await wrapper.get("[data-test=manual-serial]").trigger("click");
    const input = wrapper.get("[data-test=serial-input]");
    for (const bad of ["4294967296", "0"]) {
      await input.setValue(bad);
      expect(wizard.address).toBeNull();
      expect(wrapper.find("[data-test=serial-bad]").exists()).toBe(true);
    }
    await input.setValue("4294967295");
    expect(wizard.address).toBe("4294967295");
    await input.setValue("0190000003");
    expect(wizard.address).toBe("190000003");
  });

  it("listens again", async () => {
    const { wrapper, api } = await atDetect();
    const before = api.calls.filter((c) => c.key.includes("multicast/listen")).length;
    await wrapper.get("[data-test=retry-multicast]").trigger("click");
    await flushPromises();
    expect(api.calls.filter((c) => c.key.includes("multicast/listen"))).toHaveLength(before + 1);
  });
});

describe("a listen that failed", () => {
  it("still offers searching again and the serial by hand", async () => {
    const opened = await open();
    let fail = true;
    const route = reply(500, { error: { code: "internal", params: {}, message: "x" } });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url.includes("multicast/listen") && fail) return route.clone();
        return reply(200, HEARD);
      }),
    );
    opened.wizard.next();
    await flushPromises();
    const wrapper = opened.wrapper;
    expect(wrapper.find("[data-test=listen-error]").exists()).toBe(true);
    expect(wrapper.find("[data-test=retry-multicast]").exists()).toBe(true);
    await wrapper.get("[data-test=serial-input]").setValue("1900000003");
    expect(opened.wizard.address).toBe("1900000003");
    fail = false;
    await wrapper.get("[data-test=retry-multicast]").trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-test=sender-1900000001]").exists()).toBe(true);
  });
});

describe("coming back to the listen step", () => {
  it("shows the chosen sender again", async () => {
    const { wrapper, wizard } = await atDetect();
    await wrapper.get("[data-test=sender-1900000001]").setValue(true);
    wizard.next();
    await flushPromises();
    wizard.back();
    await flushPromises();
    expect(wrapper.get("[data-test=sender-1900000001]").element).toHaveProperty("checked", true);
  });

  it("shows a typed serial again in its field", async () => {
    const { wrapper, wizard } = await atDetect();
    await wrapper.get("[data-test=manual-serial]").trigger("click");
    await wrapper.get("[data-test=serial-input]").setValue("1900000003");
    wizard.next();
    await flushPromises();
    wizard.back();
    await flushPromises();
    expect(wrapper.get("[data-test=serial-input]").element).toHaveProperty("value", "1900000003");
    expect(wizard.address).toBe("1900000003");
  });
});

describe("the test step", () => {
  it("goes on to the name step although an unverified profile heard nothing", async () => {
    // what the server answers for a profile that needs confirmation and a silent meter
    testBody = {
      ok: false,
      problem: null,
      state: "failed",
      entities: [],
      profile_check: { required: true, profile: "em", variant: "multicast", content_hash: "h", problem: "no_answer", points: [] },
    };
    const { wrapper, wizard } = await atDetect({ items: [], heard: 0, truncated: false });
    await wrapper.get("[data-test=serial-input]").setValue("1900000003");
    wizard.next();
    await flushPromises();
    expect(wizard.steps[wizard.step]).toBe("test");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    expect(wizard.steps[wizard.step]).toBe("check");
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    expect(wizard.steps[wizard.step]).toBe("name");
  });

  it("offers to create anyway when a typed serial sent no packet", async () => {
    const { wrapper, wizard } = await atDetect({ items: [], heard: 0, truncated: false });
    await wrapper.get("[data-test=serial-input]").setValue("1900000003");
    testOk = false;
    wizard.next();
    await flushPromises();
    expect(wrapper.find("[data-test=create-anyway]").exists()).toBe(true);
  });

  it("tests with the plugin's multicast connection and the serial as address", async () => {
    const { wrapper, wizard } = await atDetect();
    await wrapper.get("[data-test=sender-1900000001]").setValue(true);
    wizard.next();
    await flushPromises();
    expect(tested).toMatchObject({ plugin: "sma_energy_meter", resource: { kind: "multicast" }, address: "1900000001" });
  });
});

describe("saving", () => {
  async function save(resources: unknown[]) {
    const { wrapper, wizard } = await atDetect(HEARD, resources);
    await wrapper.get("[data-test=sender-1900000001]").setValue(true);
    wizard.name = "Zähler";
    const outcome = await wizard.create();
    expect(outcome.ok).toBe(true);
    return defined(created);
  }

  it("sends the multicast resource of the plugin and names it in the connection", async () => {
    const sent = await save([]);
    expect(sent.resource).toEqual({ id: "multicast_9522", kind: "multicast", group: GROUP, port: 9522 });
    expect(sent.integration.connection).toEqual({ resource: "multicast_9522", address: "1900000001" });
  });

  it("names the device with the end of the serial only when nothing is typed", async () => {
    const { wrapper, wizard } = await atDetect();
    await wrapper.get("[data-test=sender-1900000001]").setValue(true);
    wizard.next();
    await flushPromises();
    expect(wizard.name).toBe("SMA Energy Meter 0001");
    expect((await wizard.create()).ok).toBe(true);
    const { integration } = defined(created);
    expect(integration).toMatchObject({ id: "sma_energy_meter_0001", title: "SMA Energy Meter 0001" });
    expect(JSON.stringify({ ...integration, connection: null })).not.toContain("1900000001");
  });

  it("reuses a multicast resource of the same group and port", async () => {
    const sent = await save([{ id: "multicast_9522", group: GROUP, port: 9522, interface: "" }]);
    expect(sent.resource).toBeUndefined();
    expect(sent.integration.connection.resource).toBe("multicast_9522");
  });

  it("reuses an existing one of another id as well", async () => {
    const sent = await save([{ id: "sma_bus", group: GROUP, port: 9522, interface: "" }]);
    expect(sent.resource).toBeUndefined();
    expect(sent.integration.connection.resource).toBe("sma_bus");
  });
});

import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { attachment, masterDoc, mockApi, reply, START, type SentIntegration, shaped, isSentIntegration } from "./helpers";

const TCP = { key: "modbus_tcp", adapter: "modbus_tcp", serial_bus: false, label: "Modbus TCP", default_port: 502 };
const RTU = { key: "rtu_over_tcp", adapter: "modbus_rtu", serial_bus: true, label: "RTU über TCP", default_port: 8899 };

function plugin(kinds: string[], modes: unknown[]) {
  return {
    id: "modbus_geraet",
    name: "Modbus-Gerät",
    form: [],
    suggested_roles: {},
    setup: {
      attachment: attachment("serial", { adapter: "modbus_rtu", kinds, tcp_modes: modes }),
      steps: ["connection", "address", "test", "name"],
    },
    profiles: [],
  };
}

const NONE = reply(200, { items: [] });
const CREATED = reply(201, { ok: true, state: "running", revision: 3, restart_required: false });

async function open(kinds = ["serial", "tcp"], modes: unknown[] = [TCP, RTU], extra: Record<string, Response> = {}) {
  const api = mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, { items: [plugin(kinds, modes)] }),
    "GET /api/v1/system/ports": reply(200, { ports: [] }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
    "GET /api/v1/setup/resources": NONE,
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
  return { wrapper, api, wizard: useWizard() };
}

/** The wizard at the connection step with the way "tcp" chosen. */
async function atConnection(kinds = ["serial", "tcp"], modes: unknown[] = [TCP, RTU], extra: Record<string, Response> = {}) {
  const opened = await open(kinds, modes, extra);
  opened.wizard.choosePlugin("modbus_geraet");
  await flushPromises();
  if (kinds.length > 1) {
    await opened.wrapper.get("[data-test=attachment-tcp]").setValue(true);
  }
  return opened;
}

async function fill(wrapper: ReturnType<typeof mount>, host: string, port = "") {
  await wrapper.get("[data-test=net-host]").setValue(host);
  if (port !== "") await wrapper.get("[data-test=net-port]").setValue(port);
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("the tcp connection step", () => {
  it("shows host, port and both modes for a plugin with two modes", async () => {
    const { wrapper } = await atConnection();
    expect(wrapper.find("[data-test=net-host]").exists()).toBe(true);
    expect(wrapper.find("[data-test=net-port]").exists()).toBe(true);
    expect(wrapper.find("[data-test=tcp-mode-modbus_tcp]").exists()).toBe(true);
    expect(wrapper.find("[data-test=tcp-mode-rtu_over_tcp]").exists()).toBe(true);
    expect(wrapper.text()).toContain("RTU über TCP");
  });

  it("asks nothing about the mode for a plugin with a single mode and takes it", async () => {
    const { wrapper, wizard } = await atConnection(["tcp"], [RTU]);
    expect(wrapper.find("[data-test=tcp-mode-rtu_over_tcp]").exists()).toBe(false);
    expect(wizard.attachmentKind).toBe("tcp");
    expect(wizard.tcpMode).toBe("rtu_over_tcp");
  });

  it("goes on only with a host, a valid port and a mode", async () => {
    const { wrapper } = await atConnection();
    const next = () => wrapper.get("[data-test=wizard-next]").attributes("disabled");
    expect(next()).toBeDefined();
    await fill(wrapper, "192.168.1.5");
    expect(next()).toBeDefined(); // no mode yet
    await wrapper.get("[data-test=tcp-mode-modbus_tcp]").setValue(true);
    expect(next()).toBeUndefined(); // the port may stay empty: the mode has one
    await wrapper.get("[data-test=net-port]").setValue("70000");
    expect(next()).toBeDefined();
    await wrapper.get("[data-test=net-port]").setValue("1502");
    expect(next()).toBeUndefined();
  });

  it("shows the default port of the chosen mode as the placeholder", async () => {
    const { wrapper } = await atConnection();
    await wrapper.get("[data-test=tcp-mode-modbus_tcp]").setValue(true);
    expect(wrapper.get("[data-test=net-port]").attributes("placeholder")).toBe("502");
    await wrapper.get("[data-test=tcp-mode-rtu_over_tcp]").setValue(true);
    expect(wrapper.get("[data-test=net-port]").attributes("placeholder")).toBe("8899");
  });

  it("sends the tcp connection and the unit id with the test", async () => {
    const { wrapper, wizard, api } = await atConnection(["tcp"], [TCP]);
    await fill(wrapper, "192.168.1.5", "1502");
    wizard.address = 3;
    wizard.settings = { serial: "sn1" };
    mockApi({
      "POST /api/v1/setup/test": reply(200, { ok: true, state: "ok", entities: [], items: [] }),
    });
    await wizard.runTest();
    const call = vi.mocked(fetch).mock.calls.find((c) => String(c[1]?.method) === "POST");
    expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
      resource: { kind: "tcp", host: "192.168.1.5", port: 1502, mode: "modbus_tcp" },
      address: 3,
    });
    expect(api).toBeDefined();
  });

  it("creates a modbus tcp resource without serial_bus", async () => {
    const { wrapper, wizard, api } = await atConnection(["tcp"], [TCP, RTU]);
    await fill(wrapper, "192.168.1.5");
    await wrapper.get("[data-test=tcp-mode-modbus_tcp]").setValue(true);
    wizard.address = 1;
    wizard.name = "Dach";
    mockApiWithCreate(api);
    const outcome = await wizard.create();
    expect(outcome.ok).toBe(true);
    const body = createBody();
    expect(body.integration.connection).toEqual({ resource: "dach_tcp", address: 1 });
    expect(body.resource).toEqual({ id: "dach_tcp", kind: "tcp", adapter: "modbus_tcp", host: "192.168.1.5", port: 502 });
  });

  it("creates an rtu over tcp resource as a serial bus", async () => {
    const { wrapper, wizard, api } = await atConnection(["tcp"], [TCP, RTU]);
    await fill(wrapper, "192.168.1.5", "9000");
    await wrapper.get("[data-test=tcp-mode-rtu_over_tcp]").setValue(true);
    wizard.address = 2;
    wizard.name = "Dach";
    mockApiWithCreate(api);
    await wizard.create();
    expect(createBody().resource).toEqual({
      id: "dach_tcp",
      kind: "tcp",
      adapter: "modbus_rtu",
      host: "192.168.1.5",
      port: 9000,
      serial_bus: true,
    });
  });

  it("reuses the resource of a second device at the same host, port and mode", async () => {
    const same = { id: "bus", host: "192.168.1.5", port: 502, adapter: "modbus_tcp", serial_bus: false };
    const { wrapper, wizard, api } = await atConnection(["tcp"], [TCP], {
      "GET /api/v1/setup/resources": reply(200, { items: [same] }),
    });
    await fill(wrapper, "192.168.1.5");
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    expect(wizard.existingResource).toBe("bus");
    expect(wizard.tcpConflict).toBe("");
    expect(wizard.steps[wizard.step]).toBe("address");
    wizard.address = 2;
    wizard.name = "Zweites";
    mockApiWithCreate(api);
    await wizard.create();
    const body = createBody();
    expect(body.integration.connection).toEqual({ resource: "bus", address: 2 });
    expect(body.resource).toBeUndefined();
  });

  it("refuses a unit id that another device at the same connection uses", async () => {
    // the GX case: the battery monitor runs at 225, a second service needs its own unit id
    const same = { id: "victron_gx_225_tcp", host: "192.168.1.5", port: 502, adapter: "modbus_tcp", serial_bus: false };
    const { wrapper, wizard } = await atConnection(["tcp"], [TCP], {
      "GET /api/v1/setup/resources": reply(200, { items: [same] }),
      "GET /api/v1/setup/resources?taken=victron_gx_225_tcp": reply(200, {
        items: [{ address: "225", id: "victron_gx_225", title: "Batteriewächter" }],
      }),
    });
    await fill(wrapper, "192.168.1.5");
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    expect(wizard.steps[wizard.step]).toBe("address");
    await wrapper.get("#wizard-address").setValue("225");
    await flushPromises();
    expect(wrapper.get("[data-test=address-taken]").text()).toContain("225");
    expect(wrapper.get("[data-test=address-taken]").text()).toContain("„Batteriewächter“");
    // a tcp device has a unit id, in the heading, the field and the message alike
    expect(wrapper.get("[data-test=address-taken]").text()).toContain("Die Unit-ID 225");
    expect(wrapper.get("h2").text()).toBe("Unit-ID");
    expect(wrapper.get("label[for=wizard-address]").text()).toBe("Unit-ID");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    await wrapper.get("#wizard-address").setValue("226");
    await flushPromises();
    expect(wrapper.find("[data-test=address-taken]").exists()).toBe(false);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
  });

  it("names the unit id when something else answers, and says the reason only once", async () => {
    const failed = { ok: false, state: "failed", exit_code: 2, problem: "not_a_device", device: {}, identity: null, entities: [], items: [] };
    const { wrapper, wizard } = await atConnection(["tcp"], [TCP], { "POST /api/v1/setup/test": reply(200, failed) });
    await fill(wrapper, "192.168.1.5");
    wizard.address = 100;
    wizard.step = wizard.steps.indexOf("test");
    await flushPromises();
    const shown = wrapper.get("[data-test=test-failed]").text();
    expect(shown).toContain("Unter dieser Unit-ID antwortet etwas");
    expect(shown).not.toContain("hat nicht geantwortet");
    expect(wrapper.get("[data-test=test-problem]").classes()).toContain("bad");
  });

  it("compares the host without case", async () => {
    const same = { id: "bus", host: "Adapter.local", port: 502, adapter: "modbus_tcp", serial_bus: false };
    const { wrapper, wizard } = await atConnection(["tcp"], [TCP], {
      "GET /api/v1/setup/resources": reply(200, { items: [same] }),
    });
    await fill(wrapper, "adapter.LOCAL");
    await wizard.matchTcpResource();
    expect(wizard.existingResource).toBe("bus");
  });

  it("reports a conflict at the same host and port with another mode and stays", async () => {
    const other = { id: "bus", host: "192.168.1.5", port: 502, adapter: "modbus_rtu", serial_bus: true };
    const { wrapper, wizard } = await atConnection(["tcp"], [TCP], {
      "GET /api/v1/setup/resources": reply(200, { items: [other] }),
    });
    await fill(wrapper, "192.168.1.5");
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    expect(wizard.tcpConflict).toBe("bus");
    expect(wizard.existingResource).toBe("");
    expect(wizard.steps[wizard.step]).toBe("connection");
    expect(wrapper.get("[data-test=tcp-conflict]").text()).toContain("bus");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
  });

  it("forgets the conflict and the resource when the host changes", async () => {
    const other = { id: "bus", host: "192.168.1.5", port: 502, adapter: "modbus_rtu", serial_bus: true };
    const { wrapper, wizard } = await atConnection(["tcp"], [TCP], {
      "GET /api/v1/setup/resources": reply(200, { items: [other] }),
    });
    await fill(wrapper, "192.168.1.5");
    await wizard.matchTcpResource();
    expect(wizard.tcpConflict).toBe("bus");
    await wrapper.get("[data-test=net-host]").setValue("192.168.1.6");
    await flushPromises();
    expect(wizard.tcpConflict).toBe("");
  });

  it("forgets the tcp fields but keeps the profile when the way of connecting changes", async () => {
    const { wrapper, wizard } = await atConnection();
    await fill(wrapper, "192.168.1.5", "1502");
    await wrapper.get("[data-test=tcp-mode-modbus_tcp]").setValue(true);
    wizard.profile = "ex_1000";
    await wrapper.get("[data-test=attachment-serial]").setValue(true);
    expect([wizard.host, wizard.port, wizard.tcpMode, wizard.tcpConflict]).toEqual(["", "", "", ""]);
  });

  it("voids the test result when only the mode changes", async () => {
    const { wrapper, wizard } = await atConnection();
    await fill(wrapper, "192.168.1.5");
    await wrapper.get("[data-test=tcp-mode-modbus_tcp]").setValue(true);
    wizard.testResult = { ok: true, state: "ok", entities: [], items: [] };
    wizard.compared = ["ac_power"];
    await flushPromises();
    await wrapper.get("[data-test=tcp-mode-rtu_over_tcp]").setValue(true);
    await flushPromises();
    expect(wizard.testResult).toBeNull();
    expect(wizard.compared).toEqual([]);
  });

  it("compares the host without a trailing dot", async () => {
    const same = { id: "bus", host: "adapter.local.", port: 502, adapter: "modbus_tcp", serial_bus: false };
    const { wrapper, wizard } = await atConnection(["tcp"], [TCP], {
      "GET /api/v1/setup/resources": reply(200, { items: [same] }),
    });
    await fill(wrapper, "Adapter.local");
    await wizard.matchTcpResource();
    expect(wizard.existingResource).toBe("bus");
  });

  it("shows host, port and mode in the summary", async () => {
    const { wrapper, wizard } = await atConnection(["tcp"], [TCP, RTU]);
    await fill(wrapper, "192.168.1.5");
    await wrapper.get("[data-test=tcp-mode-rtu_over_tcp]").setValue(true);
    wizard.name = "Dach";
    wizard.step = wizard.steps.indexOf("summary");
    await flushPromises();
    expect(wrapper.text()).toContain("192.168.1.5:8899");
    expect(wrapper.text()).toContain("RTU über TCP");
  });

  it("asks for the unit id without a bus query for a tcp device", async () => {
    const { wrapper, wizard } = await atConnection(["tcp"], [TCP]);
    wizard.step = wizard.steps.indexOf("address");
    await flushPromises();
    expect(wrapper.find("[data-test=address-input]").exists()).toBe(true);
    expect(wrapper.find("[data-test=query-bus]").exists()).toBe(false);
    expect(wrapper.text()).toContain("Unit-ID");
  });
});

let created: SentIntegration | null = null;

function mockApiWithCreate(_api: unknown): void {
  created = null;
  mockApi({
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
    "POST /api/v1/integrations": (init: RequestInit) => {
      created = JSON.parse(String(init.body));
      return CREATED.clone();
    },
  });
}

function createBody() {
  if (!created) throw new Error("nothing was created");
  return shaped(created, isSentIntegration);
}

describe("the unit id of a tcp device", () => {
  const profile = (key: string, defaults: Record<string, unknown>) => ({
    key,
    manufacturer: "M",
    model: key,
    variants: [{ name: "modbus", defaults }],
  });
  const SEVERAL = [profile("three", { address: 3 }), profile("other", { address: 126 }), profile("none", {})];

  async function withProfiles(profiles: unknown[], kinds = ["tcp"]) {
    const items = [{ ...plugin(kinds, [TCP]), profiles }];
    return atConnection(kinds, [TCP], { "GET /api/v1/setup/plugins": reply(200, { items }) });
  }

  async function choose(wizard: ReturnType<typeof useWizard>, key: string) {
    wizard.chooseProfile(key);
    await flushPromises();
  }

  it("is suggested by the only profile", async () => {
    const { wizard } = await withProfiles([SEVERAL[0]]);
    expect(wizard.address).toBe(3);
  });

  it("is suggested again when the same kind of device is chosen anew", async () => {
    const { wizard } = await withProfiles([SEVERAL[0]]);
    wizard.address = 7;
    wizard.choosePlugin("modbus_geraet");
    await flushPromises();
    expect(wizard.address).toBe(3);
  });

  it("follows another profile while untouched", async () => {
    const { wizard } = await withProfiles(SEVERAL);
    await choose(wizard, "three");
    expect(wizard.address).toBe(3);
    await choose(wizard, "other");
    expect(wizard.address).toBe(126);
  });

  it("keeps what was typed", async () => {
    const { wizard } = await withProfiles(SEVERAL);
    await choose(wizard, "three");
    wizard.address = 7;
    await choose(wizard, "other");
    expect(wizard.address).toBe(7);
    await choose(wizard, "none");
    expect(wizard.address).toBe(7);
  });

  it("goes away with a profile that names none", async () => {
    const { wizard } = await withProfiles(SEVERAL);
    await choose(wizard, "three");
    await choose(wizard, "none");
    expect(wizard.address).toBeNull();
  });

  it("is not suggested for a serial connection", async () => {
    const { wrapper, wizard } = await withProfiles(SEVERAL, ["serial", "tcp"]);
    await choose(wizard, "three");
    expect(wizard.address).toBe(3);
    await wrapper.get("[data-test=attachment-serial]").setValue(true);
    await flushPromises();
    expect(wizard.address).toBeNull();
  });
});

describe("the port a profile names", () => {
  const profile = (key: string, defaults: Record<string, unknown>) => ({
    key,
    manufacturer: "M",
    model: key,
    variants: [{ name: "modbus", defaults }],
  });
  const PROFILES = [profile("inverter", { address: 71, port: 1502 }), profile("meter", { address: 1 })];

  async function atPort(chosen: string, extra: Record<string, Response> = {}) {
    const items = [{ ...plugin(["tcp"], [TCP]), profiles: PROFILES }];
    const opened = await atConnection(["tcp"], [TCP], { "GET /api/v1/setup/plugins": reply(200, { items }), ...extra });
    await choose(opened.wizard, chosen);
    await fill(opened.wrapper, "192.168.1.5");
    return opened;
  }

  async function choose(wizard: ReturnType<typeof useWizard>, key: string) {
    wizard.chooseProfile(key);
    await flushPromises();
  }

  const placeholder = (wrapper: ReturnType<typeof mount>) => wrapper.get("[data-test=net-port]").attributes("placeholder");

  async function testedPort(wizard: ReturnType<typeof useWizard>) {
    mockApi({ "POST /api/v1/setup/test": reply(200, { ok: true, state: "ok", entities: [], items: [] }) });
    await wizard.runTest();
    const call = vi.mocked(fetch).mock.calls.find((c) => String(c[1]?.method) === "POST");
    return JSON.parse(String(call?.[1]?.body)).resource.port;
  }

  async function createdPort(wizard: ReturnType<typeof useWizard>) {
    wizard.name = "Dach";
    mockApiWithCreate(null);
    await wizard.create();
    return createBody().resource?.port;
  }

  it("is suggested, tested and stored", async () => {
    const { wrapper, wizard } = await atPort("inverter");
    expect(placeholder(wrapper)).toBe("1502");
    expect(await testedPort(wizard)).toBe(1502);
    expect(await createdPort(wizard)).toBe(1502);
  });

  it("falls back to the port of the mode", async () => {
    const { wrapper, wizard } = await atPort("meter");
    expect(placeholder(wrapper)).toBe("502");
    expect(await testedPort(wizard)).toBe(502);
  });

  it("gives way to a typed one, also after another profile", async () => {
    const { wrapper, wizard } = await atPort("inverter");
    await wrapper.get("[data-test=net-port]").setValue("1600");
    expect(await testedPort(wizard)).toBe(1600);
    await choose(wizard, "meter");
    expect(await createdPort(wizard)).toBe(1600);
  });

  it("follows a change of the profile", async () => {
    const { wizard } = await atPort("inverter");
    await choose(wizard, "meter");
    expect(await createdPort(wizard)).toBe(502);
  });

  it("finds an existing resource at the suggested port", async () => {
    const same = { id: "bus", host: "192.168.1.5", port: 1502, adapter: "modbus_tcp", serial_bus: false };
    const { wizard } = await atPort("inverter", { "GET /api/v1/setup/resources": reply(200, { items: [same] }) });
    await wizard.matchTcpResource();
    expect(wizard.existingResource).toBe("bus");
    await choose(wizard, "meter"); // another port: the resource found is no longer the one meant
    expect(wizard.existingResource).toBe("");
  });
});

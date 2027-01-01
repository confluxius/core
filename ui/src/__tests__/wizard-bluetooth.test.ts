import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { attachment, masterDoc, mockApi, reply, START } from "./helpers";

const A = "AA:BB:CC:DD:EE:01";
const B = "AA:BB:CC:DD:EE:02";
const PQ = "power_queen_p24100bnn160";
const HY = "hysincere_hy24314b";
const profileOf = (key: string, manufacturer: string, model: string) => ({
  key,
  manufacturer,
  model,
  verification: "unverified",
  variants: [{ name: "bluetooth", defaults: {} }],
});
const PLUGIN = {
  id: "bluetooth_battery",
  name: "Batterie über Bluetooth",
  form: [],
  suggested_roles: {},
  setup: {
    attachment: attachment("bluetooth", { adapter: "ble_bms", shared: true }),
    steps: ["connection", "detect", "test", "name"],
  },
  profiles: [profileOf(HY, "Hysincere", "HY24314B"), profileOf(PQ, "Power Queen", "P-24100BNN160")],
};
const battery = (address: string, change: Record<string, unknown> = {}) => ({
  address,
  name: "P-24100BNN160-A1B2",
  label: "Power Queen P-24100BNN160",
  profile: PQ,
  signal: "good",
  taken_by: "",
  ...change,
});
const FOUND = {
  items: [battery(A), battery(B, { name: "<i>HY24314B-C3D4</i>", profile: HY, signal: "weak", taken_by: "Akku links" })],
  others: 7,
};
const refusedWith = (code: string) => reply(503, { error: { code, message: code, params: {} } });

const sent: { test: unknown; created: unknown } = { test: null, created: null };

async function open(search: Response = reply(200, FOUND), radios: unknown[] = [], test: unknown = { ok: true }) {
  sent.test = null;
  sent.created = null;
  const api = mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, { items: [PLUGIN] }),
    "GET /api/v1/system/ports": reply(200, { ports: [] }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
    "GET /api/v1/setup/resources?kind=bluetooth": reply(200, { items: radios }),
    "GET /api/v1/setup/resources?taken=bluetooth": reply(200, { items: [] }),
    "POST /api/v1/setup/bluetooth/search": () => search.clone(),
    "POST /api/v1/setup/test": (init: RequestInit) => {
      sent.test = JSON.parse(String(init.body));
      return reply(200, { state: "ok", entities: [], ...Object(test) });
    },
    "POST /api/v1/integrations": (init: RequestInit) => {
      sent.created = JSON.parse(String(init.body));
      return reply(201, { ok: true, state: "running", revision: 3, restart_required: false });
    },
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
  wizard.choosePlugin("bluetooth_battery");
  await flushPromises();
  return { wrapper, api, wizard };
}

async function atDetect(...given: Parameters<typeof open>) {
  const opened = await open(...given);
  await opened.wrapper.get("[data-test=search-batteries]").trigger("click");
  await flushPromises();
  return opened;
}
type Opened = Awaited<ReturnType<typeof open>>;

const nextOff = ({ wrapper }: Opened) => wrapper.get("[data-test=wizard-next]").attributes("disabled") !== undefined;

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("the connection step", () => {
  it("says what has to be so before the search", async () => {
    const { wrapper } = await open();
    expect(wrapper.text()).toContain("Trennen Sie vorher die App");
    expect(wrapper.get("[data-test=search-batteries]").text()).toBe("Akkus suchen");
  });
});

describe("the list of batteries", () => {
  it("shows the end of the name, the kind and the signal in words, never the address", async () => {
    const { wrapper } = await atDetect();
    const row = wrapper.get(`[data-test=battery-row-0]`).text();
    expect(row).toBe("Power Queen P-24100BNN160 …A1B2 Signal gut");
    expect(wrapper.text()).not.toContain(A);
  });

  it("locks a battery that is set up already and names its device", async () => {
    const { wrapper } = await atDetect();
    expect(wrapper.get("[data-test=battery-0]").attributes("disabled")).toBeUndefined();
    expect(wrapper.get("[data-test=battery-1]").attributes("disabled")).toBeDefined();
    const row = wrapper.get("[data-test=battery-row-1]");
    expect(row.text()).toContain("schon eingerichtet als „Akku links“");
    expect(row.text()).toContain("Signal schwach");
    expect(row.find("i").exists()).toBe(false);
  });

  it("goes on only after a choice, which sets address, profile and variant", async () => {
    const opened = await atDetect();
    expect(nextOff(opened)).toBe(true);
    await opened.wrapper.get("[data-test=battery-0]").setValue(true);
    expect(opened.wizard.address).toBe(A);
    expect([opened.wizard.profile, opened.wizard.variant]).toEqual([PQ, "bluetooth"]);
    expect(nextOff(opened)).toBe(false);
  });

  it("says that an app hides a battery when none is found, and counts the others", async () => {
    const { wrapper, api } = await atDetect(reply(200, { items: [], others: 7 }));
    const text = wrapper.get("[data-test=no-battery]").text();
    expect(text).toContain("außer Reichweite");
    expect(text).toContain("App");
    expect(text).toContain("7 andere Bluetooth-Geräte");
    const searches = () => api.calls.filter(({ key }) => key.endsWith("/bluetooth/search")).length;
    expect(searches()).toBe(1);
    await wrapper.get("[data-test=retry-bluetooth]").trigger("click");
    await flushPromises();
    expect(searches()).toBe(2);
  });

  it("says that nothing at all was received", async () => {
    const { wrapper } = await atDetect(reply(200, { items: [], others: 0 }));
    expect(wrapper.get("[data-test=no-battery]").text()).toContain("kein einziges Bluetooth-Gerät");
  });
});

describe("the entry by hand", () => {
  it("takes an address and a model, and nothing less", async () => {
    const opened = await atDetect();
    const { wrapper, wizard } = opened;
    await wrapper.get("[data-test=manual-battery]").trigger("click");
    const input = wrapper.get("[data-test=battery-address]");
    await input.setValue("aa:bb");
    expect(wrapper.find("[data-test=address-bad]").exists()).toBe(true);
    expect(wizard.address).toBeNull();
    await input.setValue(" aa:bb:cc:dd:ee:ff ");
    expect(wrapper.find("[data-test=address-bad]").exists()).toBe(false);
    expect(wizard.address).toBe("AA:BB:CC:DD:EE:FF");
    expect(nextOff(opened)).toBe(true);
    await wrapper.get("[data-test=battery-model]").setValue(HY);
    expect([wizard.profile, wizard.variant]).toEqual([HY, "bluetooth"]);
    expect(nextOff(opened)).toBe(false);
  });

  it("refuses an address that is set up already", async () => {
    const opened = await atDetect();
    await opened.wrapper.get("[data-test=manual-battery]").trigger("click");
    await opened.wrapper.get("[data-test=battery-model]").setValue(HY);
    await opened.wrapper.get("[data-test=battery-address]").setValue(B.toLowerCase());
    expect(opened.wrapper.get("[data-test=address-taken]").text()).toContain("Akku links");
    expect(nextOff(opened)).toBe(true);
  });

  it("is kept when the person comes back to the step", async () => {
    const { wrapper, wizard } = await atDetect();
    await wrapper.get("[data-test=manual-battery]").trigger("click");
    await wrapper.get("[data-test=battery-address]").setValue("AA:BB:CC:DD:EE:FF");
    await wrapper.get("[data-test=battery-model]").setValue(HY);
    wizard.next();
    await flushPromises();
    wizard.back();
    await flushPromises();
    expect(wrapper.get<HTMLInputElement>("[data-test=battery-address]").element.value).toBe("AA:BB:CC:DD:EE:FF");
    expect(wizard.profile).toBe(HY);
  });
});

describe("a radio that cannot be used", () => {
  const FIXES: Record<string, string[]> = {
    bluetooth_missing: ["USB-Bluetooth-Stick"],
    bluetooth_service: ["sudo apt install bluez", "sudo systemctl enable --now bluetooth"],
    bluetooth_off: ["sudo rfkill unblock bluetooth", "bluetoothctl power on"],
    bluetooth_denied: ["Anleitung"],
  };
  it.each(Object.entries(FIXES))("%s says what to do", async (code, parts) => {
    const { wrapper } = await atDetect(refusedWith(code));
    const text = wrapper.get("[data-test=bluetooth-fix]").text();
    for (const part of parts) expect(text).toContain(part);
    expect(wrapper.find("[data-test=retry-bluetooth]").exists()).toBe(true);
    expect(wrapper.text()).not.toContain(code);
  });

  it.each(Object.entries(FIXES))("%s in the test says the same", async (code, parts) => {
    const { wrapper } = await atDetect(reply(200, FOUND), [], { ok: false, problem: code });
    await wrapper.get("[data-test=battery-0]").setValue(true);
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    const text = wrapper.get("[data-test=test-problem]").text();
    for (const part of parts) expect(text).toContain(part);
  });

  it.each([
    ["device_not_found", "App"],
    ["connect_failed", "Verbindung"],
    ["timeout", "Firmware"],
    ["not_a_device", "Firmware"],
  ])("a failed test with %s fits a battery", async (problem, part) => {
    const { wrapper } = await atDetect(reply(200, FOUND), [], { ok: false, problem });
    await wrapper.get("[data-test=battery-0]").setValue(true);
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    const text = wrapper.get("[data-test=test-problem]").text();
    expect(text).toContain(part);
    expect(text).not.toMatch(/Busadresse|Port|wizard\./);
  });
});

describe("the test and the creation", () => {
  async function toTheEnd(radios: unknown[]) {
    const opened = await atDetect(reply(200, FOUND), radios);
    await opened.wrapper.get("[data-test=battery-0]").setValue(true);
    opened.wizard.next();
    await flushPromises();
    return opened;
  }

  it("creates the first battery with the radio, named without its address", async () => {
    const { wizard } = await toTheEnd([]);
    expect(sent.test).toMatchObject({ resource: { kind: "bluetooth" }, address: A, profile: PQ, variant: "bluetooth" });
    expect(wizard.name).toBe("Power Queen P-24100BNN160 A1B2");
    await wizard.create();
    expect(sent.created).toMatchObject({
      resource: { id: "bluetooth", kind: "bluetooth" },
      integration: { profile: PQ, connection: { resource: "bluetooth", address: A } },
    });
  });

  it("lets the second battery use the radio that is there", async () => {
    const { wizard } = await toTheEnd([{ id: "funk", device: "hci1" }]);
    expect(sent.test).toMatchObject({ resource: { id: "funk" }, address: A });
    await wizard.create();
    expect(sent.created).toMatchObject({ integration: { connection: { resource: "funk" } } });
    expect(sent.created).not.toHaveProperty("resource");
  });
});

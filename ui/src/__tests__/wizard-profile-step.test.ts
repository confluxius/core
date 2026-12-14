import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import type { SetupProfile } from "../api/types";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard, variantName } from "../stores/wizard";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { attachment, masterDoc, mockApi, nth, reply, START } from "./helpers";

function profile(key: string, extra: Partial<SetupProfile> = {}, baud = 9600): SetupProfile {
  return {
    key,
    manufacturer: "Growatt",
    model: key.toUpperCase(),
    variants: [{ name: "serial", defaults: { baudrate: baud } }],
    ...extra,
  };
}

const PROFILES: SetupProfile[] = [
  profile("a", { title: "MIC / MIN TL-X", hint: "einphasig, ohne Akku", group: "Einphasig", verification: "unverified" }),
  profile("b", { title: "MID / MAX", hint: "dreiphasig", group: "Dreiphasig", verification: "field_tested" }, 19200),
  profile("c", { title: "MIN TL-XH", hint: "mit Akku", group: "Einphasig", verification: "unverified" }),
];

function plugin(
  profiles: SetupProfile[],
  steps = ["profile", "connection", "address", "test", "name"],
  kinds = ["serial"],
) {
  return {
    id: "modbus_geraet",
    name: "Modbus-Gerät",
    form: [],
    suggested_roles: {},
    setup: { attachment: attachment("serial", { adapter: "modbus_rtu", kinds }), steps },
    profiles,
  };
}

async function open(profiles = PROFILES, steps?: string[], kinds?: string[]) {
  mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, { items: [plugin(profiles, steps, kinds)] }),
    "GET /api/v1/system/ports": reply(200, { ports: [] }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete/neu");
  await router.isReady();
  const wrapper = mount(AddDeviceView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper, wizard: useWizard() };
}

async function atProfileStep(profiles = PROFILES) {
  const opened = await open(profiles);
  opened.wizard.choosePlugin("modbus_geraet");
  await flushPromises();
  return opened;
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("the profile step of the device wizard", () => {
  it("lists the profiles in groups in the order of their first profile", async () => {
    const { wrapper } = await atProfileStep();
    const groups = wrapper.findAll("[data-test=profile-group]");
    expect(groups.map((g) => g.get("legend").text())).toEqual(["Einphasig", "Dreiphasig"]);
    expect(nth(groups, 0).findAll("input[type=radio]").map((r) => r.attributes("data-test"))).toEqual([
      "profile-a",
      "profile-c",
    ]);
    expect(nth(groups, 1).findAll("input[type=radio]").map((r) => r.attributes("data-test"))).toEqual(["profile-b"]);
  });

  it("marks an unverified profile and shows the hint", async () => {
    const { wrapper } = await atProfileStep();
    expect(wrapper.find("[data-test=profile-unverified-a]").exists()).toBe(true);
    expect(wrapper.find("[data-test=profile-unverified-b]").exists()).toBe(false);
    expect(wrapper.get("[data-test=profile-row-a]").text()).toContain("einphasig, ohne Akku");
  });

  it("shows manufacturer and model for a profile without texts, and no group heading", async () => {
    const { wrapper } = await atProfileStep([profile("x"), profile("y")]);
    expect(wrapper.get("[data-test=profile-row-x]").text()).toContain("Growatt X");
    expect(wrapper.find("legend").exists()).toBe(false);
  });

  it("goes on only after a profile is chosen", async () => {
    const { wrapper } = await atProfileStep();
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    await wrapper.get("[data-test=profile-b]").setValue(true);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
  });

  it("keeps the chosen profile and its variant", async () => {
    const { wrapper, wizard } = await atProfileStep();
    await wrapper.get("[data-test=profile-b]").setValue(true);
    expect([wizard.profile, wizard.variant]).toEqual(["b", "serial"]);
  });

  it("takes the line settings of the chosen profile when the port is chosen", async () => {
    const { wizard } = await atProfileStep();
    wizard.chooseProfile("b");
    wizard.choosePort({ device: "/dev/ttyUSB0", path: "p", vendor_id: null, product_id: null, serial: null, description: "", busy: null });
    expect(wizard.resource).toMatchObject({ kind: "serial", device: "/dev/ttyUSB0", adapter: "modbus_rtu", baudrate: 19200 });
    expect(wizard.profile).toBe("b");
  });

  it("suggests the bus address of the profile for a serial device, not as a line setting", async () => {
    const withAddress = (key: string, address: number) => profile(key, { variants: [{ name: "serial", defaults: { baudrate: 9600, address } }] });
    const { wizard } = await atProfileStep([withAddress("one", 1), withAddress("goodwe", 247)]);
    wizard.chooseProfile("goodwe");
    wizard.choosePort({ device: "/dev/ttyUSB0", path: "p", vendor_id: null, product_id: null, serial: null, description: "", busy: null });
    await flushPromises();
    expect(wizard.address).toBe(247);
    expect(wizard.resource).not.toHaveProperty("address");
    wizard.chooseProfile("one");
    await flushPromises();
    expect(wizard.address).toBe(1);
  });

  it("says that the suggested address is the factory one, and no more once another is typed", async () => {
    const withAddress = profile("goodwe", { variants: [{ name: "serial", defaults: { baudrate: 9600, address: 247 } }] });
    const { wrapper, wizard } = await atProfileStep([withAddress, profile("other")]);
    wizard.chooseProfile("goodwe");
    wizard.step = wizard.steps.indexOf("address");
    await flushPromises();
    expect(wrapper.find("[data-test=address-suggested]").text()).toContain("Werkseinstellung");
    await wrapper.get("[data-test=address-input]").setValue("3");
    expect(wrapper.find("[data-test=address-suggested]").exists()).toBe(false);
  });

  it("forgets port, test and confirmation when another profile is chosen", async () => {
    const { wizard } = await atProfileStep();
    wizard.chooseProfile("a");
    wizard.choosePort({ device: "/dev/ttyUSB0", path: "p", vendor_id: null, product_id: null, serial: null, description: "", busy: "resource:bus" });
    wizard.testResult = { ok: true, state: "ok", entities: [], items: [] } as never;
    wizard.compared = ["ac_power"];
    await flushPromises();
    wizard.chooseProfile("b");
    await flushPromises();
    expect(wizard.resource).toBeNull();
    expect(wizard.existingResource).toBe("");
    expect(wizard.testResult).toBeNull();
    expect(wizard.compared).toEqual([]);
  });

  it("choosing the same profile again keeps the port", async () => {
    const { wizard } = await atProfileStep();
    wizard.chooseProfile("a");
    wizard.choosePort({ device: "/dev/ttyUSB0", path: "p", vendor_id: null, product_id: null, serial: null, description: "", busy: null });
    wizard.chooseProfile("a");
    expect(wizard.resource).not.toBeNull();
  });

  it("chooses a single profile by itself and leaves the step out", async () => {
    const { wizard } = await open([profile("only")]);
    wizard.choosePlugin("modbus_geraet");
    expect(wizard.steps).toEqual(["kind", "connection", "address", "test", "name", "summary"]);
    expect(wizard.profile).toBe("only");
  });

  it("leaves the step out for a plugin that declares it but has no profile", async () => {
    const { wizard } = await open([]);
    wizard.choosePlugin("modbus_geraet");
    expect(wizard.steps).not.toContain("profile");
  });

  it("starts with the profile step for a plugin with several profiles", async () => {
    const { wizard } = await atProfileStep();
    expect(wizard.steps).toEqual(["kind", "profile", "connection", "address", "test", "name", "summary"]);
  });
});

describe("the profile and a choice of the way of connecting", () => {
  const PORT = { device: "/dev/ttyUSB0", path: "p", vendor_id: null, product_id: null, serial: null, description: "", busy: null };

  it("keeps the chosen profile when the way of connecting is chosen afterwards", async () => {
    const { wrapper, wizard } = await open(PROFILES, undefined, ["serial", "network"]);
    wizard.choosePlugin("modbus_geraet");
    wizard.chooseProfile("b");
    wizard.step = wizard.steps.indexOf("connection");
    await flushPromises();
    await wrapper.get("[data-test=attachment-serial]").setValue(true);
    expect(wizard.profile).toBe("b");
    expect(wizard.variant).toBe("serial");
    wizard.choosePort(PORT);
    expect(wizard.resource).toMatchObject({ baudrate: 19200 });
    expect(wizard.profile).toBe("b");
  });

  it("keeps the profile also when the other way of connecting is chosen", async () => {
    const { wrapper, wizard } = await open(PROFILES, undefined, ["serial", "network"]);
    wizard.choosePlugin("modbus_geraet");
    wizard.chooseProfile("c");
    wizard.step = wizard.steps.indexOf("connection");
    await flushPromises();
    await wrapper.get("[data-test=attachment-network]").setValue(true);
    expect(wizard.profile).toBe("c");
  });

  it("still starts over a plugin without the profile step", async () => {
    const { wrapper, wizard } = await open(PROFILES, ["connection", "address", "test", "name"], ["serial", "network"]);
    wizard.choosePlugin("modbus_geraet");
    wizard.profile = "a";
    wizard.step = wizard.steps.indexOf("connection");
    await flushPromises();
    await wrapper.get("[data-test=attachment-network]").setValue(true);
    expect(wizard.profile).toBe("");
  });
});

describe("variantName", () => {
  it("takes the variant that is named like the attachment", () => {
    const p = profile("m", { variants: [{ name: "http", defaults: {} }, { name: "serial", defaults: {} }] });
    expect(variantName(p, "serial")).toBe("serial");
  });

  it("takes the only variant", () => {
    expect(variantName(profile("m", { variants: [{ name: "modbus", defaults: {} }] }), "serial")).toBe("modbus");
  });

  it("takes the first of several that do not fit, and nothing without variants", () => {
    const p = profile("m", { variants: [{ name: "a", defaults: {} }, { name: "b", defaults: {} }] });
    expect(variantName(p, "serial")).toBe("a");
    expect(variantName(profile("m", { variants: [] }), "serial")).toBe("");
  });
});

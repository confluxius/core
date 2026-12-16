import type { ProfileCheckPoint, ProfileCheckBlock, TestResult } from "../api/types";
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { masterDoc, mockApi, nth, reply, SETUP_SCHUECO, START, instance, readPath, bodyOf } from "./helpers";

const PLUGINS = {
  items: [
    {
      id: "schueco_inverter",
      name: "Wechselrichter",
      form: [],
      suggested_roles: {},
      setup: SETUP_SCHUECO,
      profiles: [],
    },
  ],
};

const RECORD = {
  profile: "sgi",
  variant: "serial",
  content_hash: "ab".repeat(32),
  model: "SGI 3502",
  firmware: "1.2",
  confirmed_at: "2026-12-01T12:00:00Z",
  compared: ["ac_power"],
};

function row(point: string, extra: Partial<ProfileCheckPoint> = {}): ProfileCheckPoint {
  return {
    point,
    raw: "500",
    value: "5000",
    unit: "W",
    verdict: "plausible",
    comparable: true,
    ...extra,
  };
}

function checkBlock(points: ProfileCheckPoint[], problem: string | null = null): ProfileCheckBlock {
  return {
    required: true,
    profile: "sgi",
    variant: "serial",
    content_hash: "ab".repeat(32),
    problem,
    points,
  };
}

function tested(profile_check?: ProfileCheckBlock, ok = true): TestResult {
  return {
    ok,
    problem: null,
    state: ok ? "ok" : "failed",
    device: {},
    identity: { model: "SGI 3502", firmware: "1.2", serial: null },
    entities: [],
    items: [],
    ...(profile_check ? { profile_check } : {}),
  };
}

const CONFIRMED = reply(200, { profile_check: RECORD });
const CREATED = reply(201, { ok: true, state: "running", revision: 3, restart_required: false });

function routes(extra: Record<string, Response> = {}): Record<string, Response> {
  return {
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, PLUGINS),
    "GET /api/v1/system/ports": reply(200, { ports: [] }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
    ...extra,
  };
}

async function open(extra: Record<string, Response> = {}) {
  const api = mockApi(routes(extra));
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

/** The wizard of the Schüco plugin, tested, standing on the step "check" (or "test"). */
async function atCheck(result: TestResult, extra: Record<string, Response> = {}, prepare?: (wizard: ReturnType<typeof useWizard>) => void) {
  const opened = await open(extra);
  const { wizard, wrapper } = opened;
  wizard.choosePlugin("schueco_inverter");
  prepare?.(wizard);
  wizard.resource = { kind: "serial", device: "/dev/ttyUSB0", adapter: "schueco" };
  wizard.address = 1;
  wizard.profile = "sgi";
  wizard.variant = "serial";
  await flushPromises(); // the watch of the connection data runs now, not after the result is set
  wizard.testResult = result;
  wizard.step = wizard.steps.indexOf("check");
  await flushPromises();
  return { ...opened, wrapper };
}

async function click(wrapper: ReturnType<typeof mount>, selector: string) {
  await wrapper.get(selector).trigger("click");
  await flushPromises();
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("the check step of the device wizard", () => {
  it("is there only for an unverified profile", async () => {
    const { wizard } = await open();
    wizard.choosePlugin("schueco_inverter");
    wizard.testResult = tested();
    expect(wizard.steps).toEqual(["kind", "connection", "address", "test", "name", "summary"]);
    wizard.testResult = tested(checkBlock([row("ac_power")]));
    expect(wizard.steps).toEqual(["kind", "connection", "address", "test", "check", "name", "summary"]);
  });

  it("lists the points with raw value, value, unit and verdict", async () => {
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power"), row("grid_voltage", { raw: "2314", value: "231.4", unit: "V" })])));
    const first = wrapper.get("[data-test=check-row-ac_power]").text();
    expect(first).toContain("500");
    expect(first).toContain("5000 W");
    expect(first).toContain("plausibel");
    expect(wrapper.get("[data-test=check-row-grid_voltage]").text()).toContain("231.4 V");
  });

  it("names the points and the codes of their values, the raw value stays", async () => {
    const status = row("status", { raw: "3", value: "mpp_search", unit: null, name_text: "Status", value_texts: { mpp_search: "MPP-Suche" } });
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power", { name_text: "AC-Leistung" }), status])));
    const text = wrapper.get("[data-test=check-row-status]").text();
    expect(text).toContain("Status");
    expect(text).toContain("MPP-Suche");
    expect(text).toContain("3");
    expect(text).not.toContain("mpp_search");
    expect(wrapper.get("[data-test=check-row-ac_power]").text()).toContain("AC-Leistung");
    expect(wrapper.get("[data-test=check-row-ac_power]").text()).toContain("5000 W");
  });

  it("writes a yes/no value as yes or no", async () => {
    const fan = row("fan_locked", { raw: "0", value: false, unit: null, name_text: "Lüfter blockiert" });
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power"), fan])));
    const text = wrapper.get("[data-test=check-row-fan_locked]").text();
    expect(text).toContain("nein");
    expect(text).not.toContain("false");
  });

  it("lets one go on without an answer", async () => {
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power")])));
    expect(wrapper.find("[data-test=profile-question]").exists()).toBe(true);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
  });

  it("asks no question without a value to compare, and lets one go on", async () => {
    const { wrapper } = await atCheck(
      tested(
        checkBlock([
          row("ac_power", { value: "0", raw: "0", comparable: false }),
          row("grid_voltage", { verdict: "out_of_range", comparable: false, value: "2314" }),
          row("frequency", { verdict: "invalid_value", comparable: false, value: null }),
        ]),
      ),
    );
    expect(wrapper.find("[data-test=question-none]").exists()).toBe(true);
    expect(wrapper.find("[data-test=question-yes]").exists()).toBe(false);
    expect(wrapper.get("[data-test=check-row-grid_voltage]").text()).toContain("außerhalb");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
  });

  it("names a missing answer and tells to try again by day, and offers to create the device anyway", async () => {
    const { wrapper, wizard } = await atCheck(tested(checkBlock([row("ac_power", { verdict: "not_read", comparable: false, raw: null, value: null })], "no_answer"), false));
    expect(wrapper.get("[data-test=check-problem]").text()).toContain("tagsüber");
    expect(wrapper.find("[data-test=question-yes]").exists()).toBe(false);
    // no button of its own doubles "Weiter": going on creates the device with this profile
    expect(wrapper.find("[data-test=check-create-anyway]").exists()).toBe(false);
    await click(wrapper, "[data-test=wizard-next]");
    expect(wizard.steps[wizard.step]).toBe("name");
  });

  it("names rejected addresses as a wrong series or profile", async () => {
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power", { verdict: "not_read", comparable: false })], "address_rejected")));
    expect(wrapper.get("[data-test=check-problem]").text()).toContain("Serie");
  });

  it("confirms with the shown values when they match", async () => {
    const points = [row("ac_power"), row("pv_power"), row("energy_today", { unit: "kWh", value: "4.2" }), row("grid_voltage", { unit: "V", value: "231.4" })];
    const { wrapper, api, wizard } = await atCheck(tested(checkBlock(points)), {
      "POST /api/v1/setup/profile-check": CONFIRMED,
    });
    await click(wrapper, "[data-test=question-yes]");
    expect(api.calls.find((c) => c.key === "POST /api/v1/setup/profile-check")?.body).toEqual({
      plugin: "schueco_inverter",
      profile: "sgi",
      variant: "serial",
      compared: ["ac_power", "pv_power", "energy_today"],
      model: "SGI 3502",
      firmware: "1.2",
    });
    expect(wizard.profileCheckRecord).toEqual(RECORD);
    expect(wrapper.find("[data-test=check-confirmed]").exists()).toBe(true);
    expect(wrapper.find("[data-test=profile-question]").exists()).toBe(false);
  });

  it("opens the report preset to fails when the values do not match, and offers another profile", async () => {
    const { wrapper, wizard } = await atCheck(tested(checkBlock([row("ac_power")])), {}, (w) => {
      const plugin = nth(w.plugins, 0);
      plugin.setup &&= { ...plugin.setup, steps: ["connection", "profile", "address", "test", "name"] };
      plugin.profiles = [
        { key: "sgi", manufacturer: "X", model: "Y", variants: [], verification: "unverified" },
        { key: "sgi_old", manufacturer: "X", model: "Z", variants: [], verification: "unverified" },
      ];
    });
    await click(wrapper, "[data-test=question-no]");
    expect(instance(wrapper.get("[data-test=feedback-verdict-fails]").element, HTMLInputElement).checked).toBe(true);
    expect(wizard.profileCheckRecord).toBeNull();
    await click(wrapper, "[data-test=check-other-profile]");
    expect(wizard.steps[wizard.step]).toBe("profile");
  });

  it("creates the device unconfirmed when the values do not match and the person goes on", async () => {
    const { wrapper, wizard } = await atCheck(tested(checkBlock([row("ac_power")])));
    await click(wrapper, "[data-test=question-no]");
    expect(wrapper.find("[data-test=check-other-profile]").exists()).toBe(false); // only one profile
    await click(wrapper, "[data-test=wizard-next]");
    expect(wizard.steps[wizard.step]).toBe("name");
    expect(wizard.profileCheckRecord).toBeNull();
  });

  it("goes on unconfirmed when the person checks later", async () => {
    const { wrapper, wizard, api } = await atCheck(tested(checkBlock([row("ac_power")])));
    await click(wrapper, "[data-test=question-later]");
    expect(wizard.steps[wizard.step]).toBe("name");
    expect(wizard.profileCheckRecord).toBeNull();
    expect(api.calls.some((c) => c.key === "POST /api/v1/setup/profile-check")).toBe(false);
  });

  it("offers no section for the configuration file", async () => {
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power")])), {
      "POST /api/v1/setup/profile-check": CONFIRMED,
    });
    await click(wrapper, "[data-test=question-yes]");
    expect(wrapper.find("[data-test=check-yaml]").exists()).toBe(false);
    expect(wrapper.find("[data-test=check-yaml-help]").exists()).toBe(false);
  });

  it("sends the record with the new device", async () => {
    const { wizard, api } = await atCheck(tested(checkBlock([row("ac_power")])), {
      "POST /api/v1/integrations": CREATED,
    });
    wizard.profileCheckRecord = RECORD;
    wizard.name = "Dach";
    const outcome = await wizard.create();
    expect(outcome.ok).toBe(true);
    expect(readPath(bodyOf(api, "POST /api/v1/integrations"), "integration", "profile_check")).toEqual(RECORD);
  });

  it("goes back to the test step to ask again, and does not jump to another step meanwhile", async () => {
    const { wrapper, wizard, api } = await atCheck(tested(checkBlock([row("ac_power")])), {
      "POST /api/v1/setup/test": reply(200, tested(checkBlock([row("ac_power")]))),
    });
    await click(wrapper, "[data-test=check-retest]");
    expect(api.calls.some((c) => c.key === "POST /api/v1/setup/test")).toBe(true);
    expect(wizard.steps[wizard.step]).toBe("test");
    expect(wizard.compared).toEqual([]);
    expect(wizard.profileCheckRecord).toBeNull();
  });

  it("forgets a confirmation when the address of the device changes", async () => {
    const { wizard } = await atCheck(tested(checkBlock([row("ac_power")])));
    wizard.profileCheckRecord = RECORD;
    wizard.compared = ["ac_power"];
    wizard.address = 2;
    await flushPromises();
    expect(wizard.testResult).toBeNull();
    expect(wizard.profileCheckRecord).toBeNull();
    expect(wizard.compared).toEqual([]);
  });

  it("tests an unverified profile over a connection in use and checks it afterwards", async () => {
    const failed = tested(checkBlock([row("ac_power")], "no_answer"), false);
    const { wrapper, wizard, api } = await open({ "POST /api/v1/setup/test": reply(200, failed) });
    wizard.choosePlugin("schueco_inverter");
    wizard.existingResource = "bus";
    wizard.address = 1;
    wizard.step = wizard.steps.indexOf("test");
    await flushPromises();
    expect(api.calls.some((c) => c.key === "POST /api/v1/setup/test")).toBe(true);
    // the devices at the connection are not known here: the note names none
    expect(wrapper.get("[data-test=test-shared]").text()).toContain("ein anderes Gerät");
    expect(wrapper.get("[data-test=test-shared]").text()).not.toContain("bus");
    // a failed test of an unverified profile leads on to the check step, which tells why
    expect(wizard.steps).toContain("check");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
  });

  it("offers create-anyway when a test over a connection in use fails for a checked profile", async () => {
    const { wrapper, wizard, api } = await open({ "POST /api/v1/setup/test": reply(200, tested(undefined, false)) });
    wizard.choosePlugin("schueco_inverter");
    wizard.existingResource = "bus";
    wizard.address = 2;
    wizard.step = wizard.steps.indexOf("test");
    await flushPromises();
    expect(api.calls.some((c) => c.key === "POST /api/v1/setup/test")).toBe(true);
    const before = wizard.step;
    await wrapper.get("[data-test=create-anyway]").trigger("click");
    expect(wizard.step).toBe(before + 1);
  });

  it("offers create-anyway for an unverified profile over a connection in use, past the check", async () => {
    const failed = tested(checkBlock([row("ac_power", { verdict: "not_read", comparable: false })], "no_answer"), false);
    const { wrapper, wizard } = await open({ "POST /api/v1/setup/test": reply(200, failed) });
    wizard.choosePlugin("schueco_inverter");
    wizard.existingResource = "bus";
    wizard.address = 2;
    wizard.step = wizard.steps.indexOf("test");
    await flushPromises();
    expect(wizard.steps).toContain("check");
    await click(wrapper, "[data-test=create-anyway]");
    expect(wizard.steps[wizard.step]).toBe("name");
    expect(wizard.profileCheckRecord).toBeNull();
  });

  it("leads on from a failed test of an unverified profile to the check, which offers to create anyway", async () => {
    const failed = tested(checkBlock([row("ac_power", { verdict: "not_read", comparable: false, raw: null, value: null })], "no_answer"), false);
    const { wrapper, wizard } = await open({ "POST /api/v1/setup/test": reply(200, failed) });
    wizard.choosePlugin("schueco_inverter");
    wizard.resource = { kind: "serial", device: "/dev/ttyUSB0", adapter: "schueco" };
    wizard.address = 1;
    wizard.step = wizard.steps.indexOf("test");
    await flushPromises();
    expect(wrapper.find("[data-test=create-anyway]").exists()).toBe(false); // a new connection
    await click(wrapper, "[data-test=wizard-next]");
    expect(wizard.steps[wizard.step]).toBe("check");
    expect(wrapper.get("[data-test=check-problem]").text()).toContain("tagsüber");
    await click(wrapper, "[data-test=wizard-next]");
    expect(wizard.steps[wizard.step]).toBe("name");
  });

  it("offers no create-anyway at a failed test of an unverified profile", async () => {
    const { wrapper, wizard } = await open();
    wizard.choosePlugin("schueco_inverter");
    wizard.resource = { kind: "serial", device: "/dev/ttyUSB0", adapter: "schueco" };
    wizard.address = 1;
    await flushPromises();
    wizard.testResult = tested(checkBlock([row("ac_power")], "no_answer"), false);
    wizard.step = wizard.steps.indexOf("test");
    await flushPromises();
    expect(wrapper.find("[data-test=test-failed]").exists()).toBe(true);
    expect(wrapper.find("[data-test=create-anyway]").exists()).toBe(false);
  });

  it("forgets a confirmation when the test is made again", async () => {
    const { wizard } = await atCheck(tested(checkBlock([row("ac_power")])));
    wizard.profileCheckRecord = RECORD;
    wizard.compared = ["ac_power"];
    wizard.host = "other";
    await flushPromises();
    expect(wizard.profileCheckRecord).toBeNull();
    expect(wizard.compared).toEqual([]);
  });
});

import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { masterDoc, mockApi, nth, reply, SETUP_SCHUECO, START } from "./helpers";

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

function row(point: string, extra: Record<string, unknown> = {}) {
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

function checkBlock(points: unknown[], problem: string | null = null) {
  return {
    required: true,
    profile: "sgi",
    variant: "serial",
    content_hash: "ab".repeat(32),
    problem,
    points,
  };
}

function tested(profile_check?: unknown, ok = true) {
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
async function atCheck(result: unknown, extra: Record<string, Response> = {}, prepare?: (wizard: ReturnType<typeof useWizard>) => void) {
  const opened = await open(extra);
  const { wizard, wrapper } = opened;
  wizard.choosePlugin("schueco_inverter");
  prepare?.(wizard);
  wizard.resource = { kind: "serial", device: "/dev/ttyUSB0", adapter: "schueco" };
  wizard.address = 1;
  wizard.profile = "sgi";
  wizard.variant = "serial";
  await flushPromises(); // the watch of the connection data runs now, not after the result is set
  wizard.testResult = result as never;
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
    wizard.testResult = tested() as never;
    expect(wizard.steps).toEqual(["kind", "connection", "address", "test", "name", "summary"]);
    wizard.testResult = tested(checkBlock([row("ac_power")])) as never;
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
    await click(wrapper, "[data-test=check-create-anyway]");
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
      if (plugin.setup) plugin.setup = { ...plugin.setup, steps: ["connection", "profile", "address", "test", "name"] };
      plugin.profiles = [
        { key: "sgi", manufacturer: "X", model: "Y", variants: [], verification: "unverified" },
        { key: "sgi_old", manufacturer: "X", model: "Z", variants: [], verification: "unverified" },
      ];
    });
    await click(wrapper, "[data-test=question-no]");
    expect((wrapper.get("[data-test=feedback-verdict-fails]").element as HTMLInputElement).checked).toBe(true);
    expect(wizard.profileCheckRecord).toBeNull();
    await click(wrapper, "[data-test=check-other-profile]");
    expect(wizard.steps[wizard.step]).toBe("profile");
  });

  it("creates the device unconfirmed when the values do not match and the person goes on", async () => {
    const { wrapper, wizard } = await atCheck(tested(checkBlock([row("ac_power")])));
    await click(wrapper, "[data-test=question-no]");
    expect(wrapper.find("[data-test=check-other-profile]").exists()).toBe(false); // only one profile
    await click(wrapper, "[data-test=check-create-anyway]");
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
    const body = api.calls.find((c) => c.key === "POST /api/v1/integrations")?.body as {
      integration: Record<string, unknown>;
    };
    expect(body.integration.profile_check).toEqual(RECORD);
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

  it("lets one go on at the test step when the port is in use and the profile is unverified", async () => {
    const { wrapper, wizard } = await open();
    wizard.choosePlugin("schueco_inverter");
    nth(wizard.plugins, 0).profiles = [
      { key: "sgi", manufacturer: "X", model: "Y", variants: [], verification: "unverified" },
    ];
    wizard.profile = "sgi";
    wizard.existingResource = "bus";
    wizard.address = 1;
    wizard.step = wizard.steps.indexOf("test");
    await flushPromises();
    expect(wrapper.get("[data-test=test-unverified-shared]").text()).toContain("Geräteliste");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
    nth(nth(wizard.plugins, 0).profiles ?? [], 0).verification = "field_tested";
    await flushPromises();
    expect(wrapper.find("[data-test=test-unverified-shared]").exists()).toBe(false);
  });

  it("offers no create-anyway at a failed test of an unverified profile", async () => {
    const { wrapper, wizard } = await open();
    wizard.choosePlugin("schueco_inverter");
    wizard.resource = { kind: "serial", device: "/dev/ttyUSB0", adapter: "schueco" };
    wizard.address = 1;
    await flushPromises();
    wizard.testResult = tested(checkBlock([row("ac_power")], "no_answer"), false) as never;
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

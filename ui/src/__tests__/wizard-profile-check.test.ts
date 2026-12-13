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
async function atCheck(result: unknown, extra: Record<string, Response> = {}) {
  const opened = await open(extra);
  const { wizard, wrapper } = opened;
  wizard.choosePlugin("schueco_inverter");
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

  it("cannot be confirmed without a compared point", async () => {
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power")])));
    expect(wrapper.get("[data-test=check-confirm]").attributes("disabled")).toBeDefined();
    await wrapper.get("[data-test=check-compare-ac_power]").setValue(true);
    expect(wrapper.get("[data-test=check-confirm]").attributes("disabled")).toBeUndefined();
  });

  it("offers no comparison for a zero value or a point beyond its limits", async () => {
    const { wrapper } = await atCheck(
      tested(
        checkBlock([
          row("ac_power", { value: "0", raw: "0", comparable: false }),
          row("grid_voltage", { verdict: "out_of_range", comparable: false, value: "2314" }),
          row("frequency", { verdict: "invalid_value", comparable: false, value: null }),
        ]),
      ),
    );
    for (const point of ["ac_power", "grid_voltage", "frequency"]) {
      expect(wrapper.get(`[data-test=check-compare-${point}]`).attributes("disabled")).toBeDefined();
    }
    expect(wrapper.get("[data-test=check-confirm]").attributes("disabled")).toBeDefined();
    expect(wrapper.get("[data-test=check-row-grid_voltage]").text()).toContain("außerhalb");
  });

  it("names a missing answer and tells to try again by day", async () => {
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power", { verdict: "not_read", comparable: false, raw: null, value: null })], "no_answer"), false));
    expect(wrapper.get("[data-test=check-problem]").text()).toContain("tagsüber");
    expect(wrapper.get("[data-test=check-confirm]").attributes("disabled")).toBeDefined();
  });

  it("names rejected addresses as a wrong series or profile", async () => {
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power", { verdict: "not_read", comparable: false })], "address_rejected")));
    expect(wrapper.get("[data-test=check-problem]").text()).toContain("Serie");
  });

  it("posts the chosen points and keeps the record", async () => {
    const { wrapper, api, wizard } = await atCheck(tested(checkBlock([row("ac_power")])), {
      "POST /api/v1/setup/profile-check": CONFIRMED,
    });
    await wrapper.get("[data-test=check-compare-ac_power]").setValue(true);
    await click(wrapper, "[data-test=check-confirm]");
    expect(api.calls.find((c) => c.key === "POST /api/v1/setup/profile-check")?.body).toEqual({
      plugin: "schueco_inverter",
      profile: "sgi",
      variant: "serial",
      compared: ["ac_power"],
      model: "SGI 3502",
      firmware: "1.2",
    });
    expect(wizard.profileCheckRecord).toEqual(RECORD);
    expect(wrapper.find("[data-test=check-confirmed]").exists()).toBe(true);
  });

  it("cannot go on before the confirmation", async () => {
    const { wrapper, wizard } = await atCheck(tested(checkBlock([row("ac_power")])), {
      "POST /api/v1/setup/profile-check": CONFIRMED,
    });
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    await wrapper.get("[data-test=check-compare-ac_power]").setValue(true);
    await click(wrapper, "[data-test=check-confirm]");
    expect(wizard.profileCheckRecord).not.toBeNull();
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
  });

  it("offers the record as a YAML block", async () => {
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power")])), {
      "POST /api/v1/setup/profile-check": CONFIRMED,
    });
    await wrapper.get("[data-test=check-compare-ac_power]").setValue(true);
    await click(wrapper, "[data-test=check-confirm]");
    const yaml = wrapper.get("[data-test=check-yaml]").text();
    expect(yaml.startsWith("profile_check:")).toBe(true);
    expect(yaml).toContain("content_hash:");
    expect(yaml).toContain("compared: [ac_power]");
    const help = wrapper.get("[data-test=check-yaml-help]").text();
    expect(help).toContain("nicht nötig");
    expect(help).toContain("confluxius.yaml");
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
    await wrapper.get("[data-test=check-compare-ac_power]").setValue(true);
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

  it("cannot go on at the test step when the port is in use and the profile is unverified", async () => {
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
    expect(wrapper.find("[data-test=test-unverified-busy]").exists()).toBe(true);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    nth(nth(wizard.plugins, 0).profiles ?? [], 0).verification = "field_tested";
    await flushPromises();
    expect(wrapper.find("[data-test=test-unverified-busy]").exists()).toBe(false);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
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

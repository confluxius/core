import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { masterDoc, mockApi, reply, SETUP_SCHUECO, START } from "./helpers";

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
  wizard.address = "192.168.1.9";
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

describe("the feedback in the check step", () => {
  it("is not offered before the confirmation", async () => {
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power")])));
    expect(wrapper.find("[data-test=check-feedback]").exists()).toBe(false);
  });

  it("opens with the verdict works after the confirmation and names the compared point, not the address", async () => {
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power")])), {
      "POST /api/v1/setup/profile-check": CONFIRMED,
    });
    await wrapper.get("[data-test=check-compare-ac_power]").setValue(true);
    await click(wrapper, "[data-test=check-confirm]");
    await click(wrapper, "[data-test=check-feedback]");
    const text = wrapper.get("[data-test=feedback-preview]").text();
    expect(text).toContain("Läuft");
    expect(text).not.toContain("Läuft nicht");
    expect(text).toContain("Mit Display oder App verglichen:");
    expect(text).toContain("ac_power=5000 W");
    expect(text).toContain("sgi");
    expect(text).not.toContain("192.168.1.9");
    expect((wrapper.get("[data-test=feedback-verdict-works]").element as HTMLInputElement).checked).toBe(true);
  });

  it("opens with the verdict fails when the device gave no answer", async () => {
    const { wrapper } = await atCheck(
      tested(checkBlock([row("ac_power", { verdict: "not_read", comparable: false, raw: null, value: null })], "no_answer"), false),
    );
    await click(wrapper, "[data-test=check-feedback]");
    expect((wrapper.get("[data-test=feedback-verdict-fails]").element as HTMLInputElement).checked).toBe(true);
  });
});

describe("compared and further values in the wizard report", () => {
  it("lists only the ticked points as compared", async () => {
    const { wrapper } = await atCheck(tested(checkBlock([row("ac_power"), row("grid_voltage", { value: "231.4", unit: "V" })])), {
      "POST /api/v1/setup/profile-check": CONFIRMED,
    });
    await wrapper.get("[data-test=check-compare-ac_power]").setValue(true);
    await click(wrapper, "[data-test=check-confirm]");
    await click(wrapper, "[data-test=check-feedback]");
    const text = wrapper.get("[data-test=feedback-preview]").text();
    const further = text.indexOf("Weitere gelesene Werte:");
    expect(text.indexOf("ac_power")).toBeLessThan(further);
    expect(text.indexOf("grid_voltage")).toBeGreaterThan(further);
  });
});

describe("raw data in the wizard report", () => {
  const RAWS = {
    kind: "profile",
    blocks: [
      {
        profile: "sgi",
        variant: "serial",
        addressing: "field",
        defaults: {},
        groups: [{ group: "main", started_at: null, error: null, requests: [] }],
        points: [],
        withheld: 0,
      },
    ],
  };

  it("uses what the test brought, without asking again, and keeps the serial number out", async () => {
    const result = {
      ...tested(checkBlock([row("ac_power", { verdict: "not_read", comparable: false, raw: null, value: null })], "no_answer"), false),
      identity: { model: "SGI 3502", firmware: "1.2", serial: "SN-77" },
      raw_values: RAWS,
    };
    const { wrapper, api, wizard } = await atCheck(result);
    expect(wizard.feedbackInput?.known).toContain("SN-77");
    await click(wrapper, "[data-test=check-feedback]");
    expect(wrapper.get("[data-test=feedback-preview]").text()).toContain("Rohdaten (letzter Lesedurchlauf");
    expect(api.calls.some((c) => c.key.includes("raw-values"))).toBe(false);
  });
});

import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { createMemoryHistory, RouterView, type Router } from "vue-router";
import StepKind from "../components/wizard/StepKind.vue";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import BatteryGroupEditorView from "../views/BatteryGroupEditorView.vue";
import { bodyOf, instance, masterDoc, mockApi, readPath, reply, START, type Routes } from "./helpers";

const ADD = "POST /api/v1/integrations";
const READ = "GET /api/v1/integrations/bank";
const CHANGE = "PATCH /api/v1/integrations/bank";
const CANDIDATES = "GET /api/v1/battery-candidates";

const PQ = "bluetooth_battery:pq";
const PQ_BATTERY = { soc: `${PQ}:soc`, remaining: `${PQ}:capacity_remaining`, capacity: `${PQ}:capacity`, power: `${PQ}:power` };
const ITEMS = [
  { ...PQ_BATTERY, name: "Power Queen 1", value: "68.5", capacity_value: "100" },
  { soc: "daly_bms:n:soc", name: "Nachtspeicher", remaining: "", capacity: "", power: "", value: "80", capacity_value: null },
  { soc: "victron:s:soc", name: "SmartShunt", remaining: "", capacity: "", power: "", value: "81", capacity_value: null },
];
const LIMITS = { max_age_minutes: 5, hint: 5, warning: 10, clear: 3, hold_minutes: 30, notify: true };

const world = (extra: Routes = {}): Routes => ({
  "GET /api/v1/ui/start": reply(200, START),
  "GET /api/v1/config/master": reply(200, masterDoc()),
  "GET /api/v1/setup/plugins": reply(200, { items: [] }),
  "GET /api/v1/integrations": reply(200, { items: [] }),
  "GET /api/v1/notifications": reply(200, { enabled: true }),
  [CANDIDATES]: reply(200, { items: ITEMS }),
  [ADD]: reply(201, { ok: true, state: "running", revision: 8, restart_required: false }),
  [CHANGE]: reply(200, { ok: true, revision: 8, restart_required: false }),
  ...extra,
});

let mounted: VueWrapper | null = null;
let router: Router;

async function settle(): Promise<void> {
  await flushPromises();
  await vi.dynamicImportSettled();
  await flushPromises();
}

async function open(path = "/geraete/batteriegruppe/neu", extra: Routes = {}) {
  const api = mockApi(world(extra));
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  router = createAppRouter(createMemoryHistory());
  await router.push(path);
  await router.isReady();
  const Host = defineComponent({
    render: () =>
      h(RouterView, null, {
        default: () =>
          ["battery-group-new", "battery-group-edit"].includes(String(router.currentRoute.value.name))
            ? h(BatteryGroupEditorView)
            : h("p", "anderswo"),
      }),
  });
  mounted = mount(Host, { global: { plugins: [pinia, router] } });
  await settle();
  return { wrapper: mounted, api };
}

const find = (w: VueWrapper, name: string) => w.find(`[data-test='${name}']`);
const get = (w: VueWrapper, name: string) => w.get(`[data-test='${name}']`);
const all = (w: VueWrapper, name: string) => w.findAll(`[data-test='${name}']`);
const row = (w: VueWrapper, name: string) => {
  const found = all(w, "battery-row").find((r) => r.text().includes(name));
  if (!found) throw new Error(`no row ${name}`);
  return found;
};
const tick = async (w: VueWrapper, name: string, on = true) => {
  await row(w, name).get("[data-test='battery-on']").setValue(on);
  await settle();
};
const save = async (w: VueWrapper) => {
  await get(w, "battery-save").trigger("click");
  await settle();
};
const sent = (api: ReturnType<typeof mockApi>, key: string) => api.calls.filter((c) => c.key === key);

beforeEach(() => {
  language.value = "de";
});
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

describe("a new battery group", () => {
  it("offers the batteries with their values", async () => {
    const { wrapper } = await open();
    const text = row(wrapper, "Power Queen 1").text();
    expect(text).toContain("68,5 %");
    expect(text).toContain("100 Ah");
    expect(text).toContain("vom Akku");
    expect(all(wrapper, "battery-row")).toHaveLength(3);
  });

  it("passes on that a restart is needed", async () => {
    const { wrapper } = await open(undefined, { [ADD]: reply(201, { ok: true, revision: 8, restart_required: true }) });
    await get(wrapper, "battery-title").setValue("Speicher");
    await tick(wrapper, "Power Queen 1");
    await save(wrapper);
    expect(router.currentRoute.value.query.neustart).toBe("1");
  });

  it("has the person say how several batteries are wired", async () => {
    const { wrapper, api } = await open();
    await get(wrapper, "battery-title").setValue("Speicher");
    await tick(wrapper, "Power Queen 1");
    expect(find(wrapper, "wiring-parallel").exists()).toBe(false); // nothing to wire yet
    await tick(wrapper, "SmartShunt");
    await row(wrapper, "SmartShunt").get("[data-test='battery-capacity']").setValue("100");
    expect(instance(get(wrapper, "wiring-parallel").element, HTMLInputElement).checked).toBe(false);
    expect(instance(get(wrapper, "wiring-strands").element, HTMLInputElement).checked).toBe(false);
    await save(wrapper);
    expect(sent(api, ADD)).toHaveLength(0);
    expect(get(wrapper, "error-wiring").text()).toContain("geschaltet");
    await get(wrapper, "wiring-parallel").setValue(true);
    await save(wrapper);
    expect(readPath(bodyOf(api, ADD), "integration", "settings", "batteries", 1, "strand")).toBe(0);
  });

  it("tells batteries of the same name apart", async () => {
    const twin = (id: string) => ({ ...PQ_BATTERY, soc: `bluetooth_battery:${id}:soc`, name: "Power Queen", value: "50", capacity_value: "100" });
    const { wrapper } = await open(undefined, { [CANDIDATES]: reply(200, { items: [twin("links"), twin("rechts"), ITEMS[1]] }) });
    expect(row(wrapper, "Power Queen (links)").exists()).toBe(true);
    expect(get(wrapper, "battery-reference").text()).toContain("Power Queen (rechts)");
    expect(row(wrapper, "Nachtspeicher").text()).not.toContain("(n)");
  });

  it("saves what was chosen", async () => {
    const { wrapper, api } = await open();
    await get(wrapper, "battery-title").setValue("Victron-Speicher");
    await tick(wrapper, "Power Queen 1");
    await tick(wrapper, "Nachtspeicher");
    await row(wrapper, "Nachtspeicher").get("[data-test='battery-capacity']").setValue("0,5");
    await get(wrapper, "wiring-parallel").setValue(true);
    await get(wrapper, "battery-reference").setValue("victron:s:soc");
    await save(wrapper);
    const integration = readPath(bodyOf(api, ADD), "integration");
    expect(integration).toEqual({
      id: "victron_speicher",
      plugin: "battery_group",
      title: "Victron-Speicher",
      settings: {
        batteries: [
          { ...PQ_BATTERY, strand: 0 },
          { soc: "daly_bms:n:soc", remaining: "", capacity: "", power: "", capacity_ah: 0.5, strand: 0 },
        ],
        reference: "victron:s:soc",
        ...LIMITS,
      },
    });
    expect(router.currentRoute.value.name).toBe("battery-group");
    expect(router.currentRoute.value.params.instance).toBe("victron_speicher");
  });

  it("asks for a missing capacity", async () => {
    const { wrapper, api } = await open();
    await get(wrapper, "battery-title").setValue("Speicher");
    expect(row(wrapper, "Nachtspeicher").find("[data-test='battery-capacity']").exists()).toBe(false);
    await tick(wrapper, "Nachtspeicher");
    for (const typed of ["", "0", "viel"]) {
      await row(wrapper, "Nachtspeicher").get("[data-test='battery-capacity']").setValue(typed);
      await save(wrapper);
      expect(sent(api, ADD)).toHaveLength(0);
      expect(row(wrapper, "Nachtspeicher").text()).toContain("Kapazität in Ah");
    }
    await row(wrapper, "Nachtspeicher").get("[data-test='battery-capacity']").setValue("0.5");
    await save(wrapper);
    expect(readPath(bodyOf(api, ADD), "integration", "settings", "batteries", 0, "capacity_ah")).toBe(0.5);
  });

  it("asks for a name and at least one battery", async () => {
    const { wrapper, api } = await open();
    await save(wrapper);
    expect(get(wrapper, "battery-failure").text()).not.toBe("");
    expect(sent(api, ADD)).toHaveLength(0);
  });

  it("numbers strands only when asked for", async () => {
    const { wrapper, api } = await open();
    await get(wrapper, "battery-title").setValue("Speicher");
    await tick(wrapper, "Power Queen 1");
    await tick(wrapper, "SmartShunt");
    await row(wrapper, "SmartShunt").get("[data-test='battery-capacity']").setValue("100");
    expect(find(wrapper, "battery-strand").exists()).toBe(false);
    await get(wrapper, "wiring-strands").setValue(true);
    await settle();
    await get(wrapper, "battery-strand").setValue("2");
    await save(wrapper);
    expect(readPath(bodyOf(api, ADD), "integration", "settings", "batteries", 0, "strand")).toBe(2);
  });

  it("hides the limits without a reference", async () => {
    const { wrapper } = await open();
    expect(find(wrapper, "limit-hint").exists()).toBe(false);
    await get(wrapper, "battery-reference").setValue("victron:s:soc");
    expect(instance(get(wrapper, "limit-hint").element, HTMLInputElement).value).toBe("5");
  });

  it("does not offer a chosen battery as the shunt", async () => {
    const { wrapper } = await open();
    await tick(wrapper, "Power Queen 1");
    expect(get(wrapper, "battery-reference").text()).not.toContain("Power Queen 1");
    expect(get(wrapper, "battery-reference").text()).toContain("SmartShunt");
  });

  it("drops the shunt when it is chosen as a battery", async () => {
    const { wrapper } = await open();
    await get(wrapper, "battery-reference").setValue("victron:s:soc");
    await tick(wrapper, "SmartShunt");
    expect(instance(get(wrapper, "battery-reference").element, HTMLSelectElement).value).toBe("");
  });

  it("says that notifications are off", async () => {
    const { wrapper } = await open(undefined, { "GET /api/v1/notifications": reply(200, { enabled: false }) });
    await get(wrapper, "battery-reference").setValue("victron:s:soc");
    expect(get(wrapper, "notifications-off").html()).toContain("/benachrichtigungen");
    await get(wrapper, "battery-notify").setValue(false);
    expect(find(wrapper, "notifications-off").exists()).toBe(false);
  });

  it("works without an answer about notifications", async () => {
    const { wrapper } = await open(undefined, { "GET /api/v1/notifications": reply(503, { error: { code: "x" } }) });
    expect(all(wrapper, "battery-row")).toHaveLength(3);
  });

  it("refuses limits out of order and numbers out of range", async () => {
    const { wrapper, api } = await open();
    await get(wrapper, "battery-title").setValue("Speicher");
    await tick(wrapper, "Power Queen 1");
    await get(wrapper, "battery-reference").setValue("victron:s:soc");
    await get(wrapper, "limit-hint").setValue("12");
    await save(wrapper);
    expect(get(wrapper, "error-warning").text()).toContain("Entwarnung");
    await get(wrapper, "limit-hint").setValue("5");
    await get(wrapper, "limit-hold_minutes").setValue("0");
    await save(wrapper);
    expect(find(wrapper, "error-warning").exists()).toBe(false);
    expect(get(wrapper, "error-hold_minutes").text()).toContain("1440");
    expect(sent(api, ADD)).toHaveLength(0);
  });

  it("shows a refusal of the server at its field", async () => {
    const issue = (path: (string | number)[], code: string) => ({
      path: ["integrations", 3, "settings", ...path], code, params: {}, message: `Text ${code}`, hint: "Rat",
    });
    const { wrapper } = await open(undefined, {
      [ADD]: reply(422, {
        error: { code: "invalid", message: "Nein" },
        issues: [issue(["reference"], "eins"), issue(["batteries", 0, "soc"], "zwei"), issue([], "drei")],
      }),
    });
    await get(wrapper, "battery-title").setValue("Speicher");
    await tick(wrapper, "Power Queen 1");
    await get(wrapper, "battery-reference").setValue("victron:s:soc");
    await save(wrapper);
    expect(get(wrapper, "error-reference").text()).toContain("Text eins Rat");
    expect(row(wrapper, "Power Queen 1").text()).toContain("Text zwei");
    expect(get(wrapper, "battery-failure").text()).toContain("Text drei");
  });

  it("points to the setup of a battery when there is none", async () => {
    const { wrapper } = await open(undefined, { [CANDIDATES]: reply(200, { items: [] }) });
    expect(get(wrapper, "no-battery").html()).toContain("/geraete/neu");
    expect(find(wrapper, "battery-save").exists()).toBe(false);
  });

  it("is offered in the wizard", async () => {
    const { wrapper } = await open();
    const step = mount(StepKind, { global: { plugins: [router] } });
    await step.get("[data-test='kind-battery-group']").trigger("click");
    await settle();
    expect(router.currentRoute.value.name).toBe("battery-group-new");
    step.unmount();
    expect(wrapper.exists()).toBe(true);
  });
});

describe("a saved battery group", () => {
  const EDIT = "/geraete/batteriegruppe/bank/aendern";
  const details = (settings: Record<string, unknown> = {}) =>
    reply(200, {
      id: "bank", revision: 7, plugin: "battery_group", title: "Speicher",
      settings: {
        batteries: [
          { ...PQ_BATTERY, strand: 1 },
          { soc: "weg:x:soc", remaining: "", capacity: "", capacity_ah: 50, strand: 1 },
        ],
        reference: "victron:s:soc", hint: 6, notify: false, ...settings,
      },
    });

  it("shows what was saved and drops a battery that is gone", async () => {
    const { wrapper, api } = await open(EDIT, { [READ]: details() });
    expect(instance(get(wrapper, "limit-hint").element, HTMLInputElement).value).toBe("6");
    expect(instance(get(wrapper, "battery-notify").element, HTMLInputElement).checked).toBe(false);
    expect(find(wrapper, "battery-title").exists()).toBe(false);
    await tick(wrapper, "nicht mehr vorhanden", false);
    await save(wrapper);
    expect(bodyOf(api, CHANGE)).toEqual({
      base_revision: 7,
      changes: {
        settings: {
          batteries: [{ ...PQ_BATTERY, strand: 0 }], reference: "victron:s:soc", ...LIMITS, hint: 6, notify: false,
        },
      },
    });
    expect(router.currentRoute.value.name).toBe("battery-group");
  });

  it("adds the power to a group saved without it", async () => {
    const old = { soc: PQ_BATTERY.soc, remaining: PQ_BATTERY.remaining, capacity: PQ_BATTERY.capacity, strand: 0 };
    const { wrapper, api } = await open(EDIT, { [READ]: details({ batteries: [old] }) });
    await save(wrapper);
    expect(readPath(bodyOf(api, CHANGE), "changes", "settings", "batteries", 0, "power")).toBe(PQ_BATTERY.power);
  });

  it("asks before leaving with changes only", async () => {
    const { wrapper } = await open(EDIT, { [READ]: details() });
    await router.push("/geraete");
    await settle();
    expect(router.currentRoute.value.name).toBe("devices");
    await router.push(EDIT);
    await settle();
    await get(wrapper, "limit-hint").setValue("7");
    await router.push("/geraete");
    await settle();
    expect(router.currentRoute.value.name).toBe("battery-group-edit");
    expect(wrapper.text()).toContain("nicht gespeichert");
  });

  it("keeps a reference that is gone visible", async () => {
    const { wrapper } = await open(EDIT, { [READ]: details({ reference: "weg:s:soc" }) });
    expect(get(wrapper, "battery-reference").text()).toContain("nicht mehr vorhanden");
  });

  it("refuses another kind of device", async () => {
    const { wrapper } = await open(EDIT, {
      [READ]: reply(200, { id: "bank", revision: 7, plugin: "sma", settings: {} }),
    });
    expect(get(wrapper, "battery-status").text()).toContain("keine Batteriegruppe");
  });

  it("offers to load again after a change elsewhere", async () => {
    const { wrapper } = await open(EDIT, {
      [READ]: details(),
      [CHANGE]: reply(409, { error: { code: "stale_revision", message: "", params: { active: 9 } } }),
    });
    await get(wrapper, "limit-hint").setValue("7");
    await save(wrapper);
    await get(wrapper, "battery-reload").trigger("click");
    await settle();
    expect(instance(get(wrapper, "limit-hint").element, HTMLInputElement).value).toBe("6");
  });
});

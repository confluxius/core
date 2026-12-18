import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createMemoryHistory, type Router } from "vue-router";
import type { AutomationRule } from "../api/types";
import { createAppRouter } from "../router";
import { actionText } from "../stores/automationText";
import { fromRule, toRule, type RuleForm } from "../stores/ruleForm";
import { useSession } from "../stores/session";
import { language } from "../text";
import AutomationEditorView from "../views/AutomationEditorView.vue";
import { masterDoc, mockApi, reply, START, defined } from "./helpers";

const OK = { ok: true, state: null, revision: 8, restart_required: false };
const TARGETS = { notify_available: true, brokers: [{ id: "broker", connected: true }] };
const doc = (rules: AutomationRule[] = [], targets: unknown = TARGETS) => ({
  revision: 7,
  from_yaml: false,
  items: rules.map((r) => ({ rule: r, status: null })),
  targets,
});
type Routes = Record<string, Response | ((init: RequestInit) => Response | Promise<Response>)>;
const routes = (list: unknown = doc(), more: Routes = {}): Routes => ({
  "GET /api/v1/ui/start": reply(200, START),
  "GET /api/v1/automations": reply(200, list),
  "GET /api/v1/outputs": reply(200, { control_active: true, items: [] }),
  "GET /api/v1/entities": reply(200, { items: [] }),
  "GET /api/v1/config/master": reply(200, masterDoc()),
  ...more,
});

let wrapper: VueWrapper | null = null;
let router: Router;

async function open(path: string, table: Routes) {
  const api = mockApi(table);
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = "operator";
  router = createAppRouter(createMemoryHistory());
  await router.push(path);
  await router.isReady();
  wrapper = mount(AutomationEditorView, { attachTo: document.body, global: { plugins: [pinia, router] } });
  await flushPromises();
  return api;
}
const part = (name: string) => defined(wrapper).get(`[data-test='${name}']`);
const has = (name: string) => defined(wrapper).find(`[data-test='${name}']`).exists();
const click = async (name: string) => {
  await part(name).trigger("click");
  await flushPromises();
};
const disabled = (name: string) => part(name).attributes("disabled") !== undefined;

beforeEach(() => {
  sessionStorage.clear();
  language.value = "de";
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("the form of messages", () => {
  it("goes there and back for every kind of action", () => {
    const form: RuleForm = {
      name: "Speicher",
      enabled: true,
      minInterval: 60,
      triggers: [{ kind: "time", at: "07:00", days: [] }],
      conditions: [],
      actions: [
        { device: "d", output: "o", do: "on", value: null },
        { kind: "notify", title: "", text: "Voll: {sensor.soc}" },
        { kind: "notify", title: "Achtung", text: "x" },
        { kind: "mqtt", resource: "broker", topic: "haus/pumpe", payload: "ON", retain: true, qos: 1 },
        { kind: "mqtt", resource: "broker", topic: "a", payload: "", retain: false, qos: 0 },
      ],
    };
    const rule = toRule(form, "speicher");
    expect(rule.action).toEqual([
      { output: { device: "d", output: "o", do: "on" } },
      { notify: { text: "Voll: {sensor.soc}" } },
      { notify: { title: "Achtung", text: "x" } },
      { mqtt: { resource: "broker", topic: "haus/pumpe", payload: "ON", retain: true, qos: 1 } },
      { mqtt: { resource: "broker", topic: "a" } },
    ]);
    expect(fromRule(rule)).toEqual(form);
  });

  it("refuses what it cannot show", () => {
    const base = { id: "r", name: "R", trigger: [{ time: { at: "07:00" } }] };
    expect(fromRule({ ...base, action: [{ notify: { text: 5 } }] })).toBeNull();
    expect(fromRule({ ...base, action: [{ mqtt: { resource: "b", topic: "t", qos: 2 } }] })).toBeNull();
    expect(fromRule({ ...base, action: [{ shell: { command: "x" } }] })).toBeNull();
  });

  it("names the actions on their cards", () => {
    expect(actionText({ kind: "notify", title: "", text: "Speicher voll" }, [])).toBe("Nachricht: „Speicher voll“");
    expect(actionText({ kind: "mqtt", resource: "broker", topic: "haus/pumpe", payload: "", retain: false, qos: 0 }, [])).toBe(
      "MQTT „haus/pumpe“ über broker",
    );
    expect(actionText({ kind: "notify", title: "", text: " " }, [])).toBe("Nachricht (noch ohne Text)");
  });
});

describe("the editor with messages", () => {
  it("adds a message and saves it", async () => {
    const api = await open("/automationen/neu", routes(doc(), { "PUT /api/v1/automations/speicher": reply(200, OK) }));
    await part("rule-name").setValue("Speicher");
    await click("add-trigger");
    await click("add-trigger-time");
    await click("add-action");
    await click("add-action-notify");
    expect(has("notify-off")).toBe(false);
    expect(defined(wrapper).text()).toContain("{sensor.speicher_soc}"); // the placeholders are explained
    expect(disabled("save")).toBe(true);
    await part("notify-text").setValue("Speicher voll");
    expect(disabled("save")).toBe(false);
    await click("save");
    const put = api.calls.find((c) => c.key === "PUT /api/v1/automations/speicher");
    expect(put?.body).toMatchObject({ rule: { action: [{ notify: { text: "Speicher voll" } }] } });
  });

  it("adds an MQTT message with the only broker chosen and refuses wildcards", async () => {
    await open("/automationen/neu", routes());
    await part("rule-name").setValue("Pumpe");
    await click("add-trigger");
    await click("add-trigger-time");
    await click("add-action");
    await click("add-action-mqtt");
    expect(part("mqtt-broker").element).toHaveProperty("value", "broker");
    expect(has("mqtt-warn")).toBe(true);
    await part("mqtt-topic").setValue("haus/#");
    expect(has("mqtt-topic-bad")).toBe(true);
    expect(disabled("save")).toBe(true);
    await part("mqtt-topic").setValue("haus/pumpe");
    await part("mqtt-payload").setValue('{"state": "ON"}');
    await part("mqtt-retain").setValue(true);
    expect(disabled("save")).toBe(false);
  });

  it("says when notifications are off and no broker is set up", async () => {
    await open("/automationen/neu", routes(doc([], { notify_available: false, brokers: [] })));
    await click("add-action");
    await click("add-action-notify");
    expect(has("notify-off")).toBe(true);
    await click("add-action");
    await click("add-action-mqtt");
    expect(has("mqtt-none")).toBe(true);
  });

  it("opens a stored rule whose broker is gone and says so", async () => {
    const stored: AutomationRule = {
      id: "pumpe",
      name: "Pumpe",
      trigger: [{ time: { at: "07:00" } }],
      action: [{ mqtt: { resource: "alt", topic: "haus/pumpe" } }],
    };
    await open("/automationen/pumpe", routes(doc([stored])));
    await click("edit-action-0");
    expect(has("mqtt-gone")).toBe(true);
  });
});

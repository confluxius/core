import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AutomationItem, AutomationRule } from "../api/types";
import { conditionText, formTriggerText, reasonText, resultText, summary } from "../stores/automationText";
import ConditionForm from "../components/rules/ConditionForm.vue";
import TriggerForm from "../components/rules/TriggerForm.vue";
import { useAutomations } from "../stores/automations";
import { useSession } from "../stores/session";
import { valueText } from "../stores/ruleNames";
import { language, t } from "../text";
import AutomationsView from "../views/AutomationsView.vue";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { defined, instance, mockApi, reply, type Routes, text, catalogs, entityRecord } from "./helpers";
import de from "../locales/de.json";
import en from "../locales/en.json";

const LIST = "GET /api/v1/automations";
const PATCH = "PATCH /api/v1/automations/abends";

const rule = (extra: Partial<AutomationRule> = {}): AutomationRule => ({
  id: "abends",
  name: "Rollladen abends",
  trigger: [{ sun: { event: "sunset", offset_minutes: 15 } }],
  action: [{ output: { device: "d", output: "o", do: "off" } }],
  ...extra,
});
const item = (extra: Partial<AutomationItem> = {}): AutomationItem => ({
  rule: rule(),
  status: {
    id: "abends",
    enabled: true,
    last_fired: "2026-11-29T16:30:00Z",
    result: "ok",
    reason: null,
    fired: 3,
    incomplete: [],
  },
  ...extra,
});
const doc = (items: AutomationItem[] = [item()], extra: Record<string, unknown> = {}) => ({
  revision: 7,
  from_yaml: false,
  items,
  ...extra,
});

async function open(routes: Routes, role: "operator" | "viewer" = "operator") {
  const api = mockApi(routes);
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = role;
  const wrapper = mount(AutomationsView, {
    global: { plugins: [pinia, createAppRouter(createMemoryHistory())] },
  });
  await flushPromises();
  return { wrapper, api, pinia };
}

beforeEach(() => {
  sessionStorage.clear();
  language.value = "de";
  vi.useRealTimers();
});
afterEach(() => vi.unstubAllGlobals());

describe("the list of automations", () => {
  it("lists rules with trigger summary, last result and reason", async () => {
    const skipped = item({
      status: { ...defined(item().status), result: "skipped", reason: "control_off" },
    });
    const { wrapper } = await open({ [LIST]: reply(200, doc([skipped])) });
    const row = wrapper.get("[data-test=rule-abends]");
    expect(row.text()).toContain("Rollladen abends");
    expect(row.get("[data-test=summary]").text()).toBe("Bei Sonnenuntergang +15 min");
    expect(row.get("[data-test=result]").text()).toBe("übersprungen");
    expect(row.get("[data-test=reason]").text()).toBe("Steuerung ist aus");
  });

  it("operator can switch a rule off and the store sends PATCH with the revision", async () => {
    const { wrapper, api } = await open({
      [LIST]: reply(200, doc()),
      [PATCH]: reply(200, { ok: true, state: null, revision: 8, restart_required: false }),
    });
    await wrapper.get("[data-test=enabled-abends]").setValue(false);
    await flushPromises();
    const sent = api.calls.filter((c) => c.key === PATCH);
    expect(sent.map((c) => c.body)).toEqual([{ base_revision: 7, enabled: false }]);
  });

  it("operator sees New rule and Edit; viewer and rules from the file do not", async () => {
    const { wrapper } = await open({ [LIST]: reply(200, doc()) });
    expect(wrapper.find("[data-test=new-rule]").exists()).toBe(true);
    expect(wrapper.get("[data-test=edit-abends]").attributes("href")).toBe("/automationen/abends");
    const viewer = await open({ [LIST]: reply(200, doc()) }, "viewer");
    expect(viewer.wrapper.find("[data-test=new-rule]").exists()).toBe(false);
    expect(viewer.wrapper.find("[data-test=edit-abends]").exists()).toBe(false);
    const yaml = await open({ [LIST]: reply(200, doc([item()], { from_yaml: true })) });
    expect(yaml.wrapper.find("[data-test=new-rule]").exists()).toBe(false);
    expect(yaml.wrapper.find("[data-test=edit-abends]").exists()).toBe(false);
  });

  it("viewer sees no switch", async () => {
    const { wrapper } = await open({ [LIST]: reply(200, doc()) }, "viewer");
    expect(wrapper.find("[data-test=enabled-abends]").exists()).toBe(false);
    expect(wrapper.get("[data-test=state-only]").text()).toBe("Ein");
  });

  it("a rule from the file cannot be switched and says why", async () => {
    const { wrapper } = await open({ [LIST]: reply(200, doc([item()], { from_yaml: true })) });
    expect(wrapper.get("[data-test=enabled-abends]").attributes("disabled")).toBeDefined();
    expect(wrapper.get("[data-test=automations-yaml]").text()).toContain("Konfigurationsdatei");
  });

  it("incomplete rule shows its warning", async () => {
    const broken = item({ status: { ...defined(item().status), incomplete: ["output_unknown"] } });
    const { wrapper } = await open({ [LIST]: reply(200, doc([broken])) });
    expect(wrapper.get("[data-test=incomplete]").text()).toContain("Unvollständig");
    expect(wrapper.get("[data-test=incomplete]").text()).toContain("Ausgang");
  });

  it("empty list shows the hint", async () => {
    const { wrapper } = await open({ [LIST]: reply(200, doc([])) });
    expect(wrapper.get("[data-test=automations-empty]").text()).toContain("Neue Regel");
  });

  it("a rule that was never fired says so", async () => {
    const fresh = item({ status: null });
    const { wrapper } = await open({ [LIST]: reply(200, doc([fresh])) });
    expect(wrapper.get("[data-test=result]").text()).toBe("noch nicht ausgelöst");
    expect(wrapper.get("[data-test=rule-abends]").text()).toContain("noch nie");
  });

  it("a failed read keeps the last state and says so", async () => {
    let answer: Response = reply(200, doc());
    const { wrapper } = await open({ [LIST]: () => answer.clone() });
    expect(wrapper.find("[data-test=automations-failed]").exists()).toBe(false);
    answer = reply(500, { error: { code: "internal_error", params: {}, message: "x" } });
    await useAutomations().load();
    await flushPromises();
    expect(wrapper.find("[data-test=automations-failed]").exists()).toBe(true);
    expect(wrapper.find("[data-test=rule-abends]").exists()).toBe(true);
  });

  it("a stale change reads again and tells the user", async () => {
    const { wrapper } = await open({
      [LIST]: reply(200, doc()),
      [PATCH]: reply(409, { error: { code: "stale_revision", params: {}, message: "x" } }),
    });
    await wrapper.get("[data-test=enabled-abends]").setValue(false);
    await flushPromises();
    expect(wrapper.find("[data-test=automations-stale]").exists()).toBe(true);
  });

  it("refreshes while open and stops when left", async () => {
    vi.useFakeTimers();
    const api = mockApi({ [LIST]: reply(200, doc()) });
    const pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    const wrapper = mount(AutomationsView, {
      global: { plugins: [pinia, createAppRouter(createMemoryHistory())] },
    });
    await flushPromises();
    const reads = () => api.calls.filter((c) => c.key === LIST).length;
    expect(reads()).toBe(1);
    await vi.advanceTimersByTimeAsync(5000);
    expect(reads()).toBe(2);
    wrapper.unmount();
    await vi.advanceTimersByTimeAsync(15000);
    expect(reads()).toBe(2);
  });
});

describe("the texts of automations", () => {
  it("summarises sun, time with days and value with a deadline", () => {
    expect(summary(rule({ trigger: [{ sun: { event: "sunrise", offset_minutes: -30 } }] }))).toBe(
      "Bei Sonnenaufgang −30 min",
    );
    expect(summary(rule({ trigger: [{ sun: { event: "sunset", offset_minutes: 0 } }] }))).toBe(
      "Bei Sonnenuntergang",
    );
    expect(summary(rule({ trigger: [{ time: { at: "22:00", days: ["mo", "di", "fr"] } }] }))).toBe(
      "22:00 (Mo, Di, Fr)",
    );
    expect(summary(rule({ trigger: [{ time: { at: "07:30" } }] }))).toBe("Täglich 07:30");
    expect(
      summary(rule({ trigger: [{ value: { entity: "batterie", below: 20, for_minutes: 5 } }] })),
    ).toBe("Wenn batterie unter 20 fällt, für 5 min");
    expect(summary(rule({ trigger: [{ time: { at: "07:00" } }, { sun: { event: "sunset" } }] }))).toBe(
      "Täglich 07:00; Bei Sonnenuntergang",
    );
  });

  it("names results and reasons, and shows an unknown reason as it is", () => {
    expect(resultText("partial")).toBe("teilweise ausgeführt");
    expect(resultText(null)).toBe("noch nicht ausgelöst");
    expect(reasonText("too_soon")).toBe("Mindestabstand noch nicht erreicht");
    expect(reasonText("confirmation_required")).toContain("fragt vor dem Schalten nach");
    expect(reasonText("neuer_grund")).toBe("neuer_grund");
    expect(reasonText(null)).toBe("");
    language.value = "en";
    expect(reasonText("too_soon")).toBe("minimum interval not reached");
    expect(t("nav.automations")).toBe("Automations");
  });

  it("every key has a text in both languages", () => {
    const keys = [
      ...["none", "ok", "partial", "failed", "skipped"].map((k) => `automation.result.${k}`),
      ...[
        "disabled", "control_off", "incomplete", "too_soon", "running", "condition_false",
        "value_unavailable", "internal_error", "submit_failed", "output_unknown",
      ].map((k) => `automation.skip.${k}`),
      ...["sunrise", "sunset", "time", "time_days", "value_above", "value_below", "value_equals", "for", "unknown"].map(
        (k) => `automation.trigger.${k}`,
      ),
      ...["mo", "di", "mi", "do", "fr", "sa", "so"].map((k) => `automation.day.${k}`),
      "nav.automations",
      "automations.title",
      "automations.empty",
      "automations.incomplete.entity_unknown",
      "automations.incomplete.output_unknown",
    ];
    for (const key of keys) {
      expect(text(de, key), `de ${key}`).toBeTruthy();
      expect(text(en, key), `en ${key}`).toBeTruthy();
    }
  });
});

describe("a refused switch", () => {
  it("puts the checkbox back to the stored state", async () => {
    const { wrapper } = await open({
      [LIST]: reply(200, doc()),
      [PATCH]: reply(409, { error: { code: "stale_revision", params: {}, message: "x" } }),
    });
    const box = wrapper.get("[data-test=enabled-abends]");
    await box.setValue(false);
    await flushPromises();
    expect(instance(box.element, HTMLInputElement).checked).toBe(true);
  });
});

describe("the texts of the editor", () => {
  const editorKeys = (locale: Record<string, string>) =>
    Object.keys(locale).filter((key) => /^automations?\.(editor|cond|do|output)\./.test(key)).sort();

  it("every editor key has a text in both languages, and the lists are the same", () => {
    const german = editorKeys(de);
    expect(german.length).toBeGreaterThan(50);
    expect(editorKeys(en)).toEqual(german);
    for (const key of german) {
      expect(text(de, key), `de ${key}`).toBeTruthy();
      expect(text(en, key), `en ${key}`).toBeTruthy();
    }
  });

  it("no text says any more that an editor is still to come", () => {
    for (const locale of catalogs(de, en)) {
      expect(locale["automations.lead"]).not.toMatch(/Editor folgt|editor follows/i);
      expect(locale["automations.empty"]).not.toMatch(/Editor folgt|editor follows/i);
    }
  });
});

describe("the list is a framed group", () => {
  it("sits in a fieldset titled with its name and count", async () => {
    const { wrapper } = await open({ [LIST]: reply(200, doc([item(), item({ rule: rule({ id: "morgens", name: "Morgens" }) })])) });
    const frame = wrapper.get("fieldset.group");
    expect(frame.get("legend").text()).toContain("Automationen");
    expect(frame.get("legend .n").text()).toBe("2");
    expect(frame.find("ul.list").exists()).toBe(true);
  });

  it("an empty list shows the hint and no frame", async () => {
    const { wrapper } = await open({ [LIST]: reply(200, doc([])) });
    expect(wrapper.find("fieldset").exists()).toBe(false);
    expect(wrapper.find("[data-test=automations-empty]").exists()).toBe(true);
  });
});

describe("texts of choice values in rules", () => {
  it("names the code of an equals trigger by its text, the rule keeps the code", () => {
    const stored = rule({ trigger: [{ value: { entity: "sensor.wr_mode", equals: "battery" } }] });
    const valueOf = (entity: string, code: string) =>
      entity === "sensor.wr_mode" && code === "battery" ? "Batterie" : code;
    expect(summary(stored, (id) => id, valueOf)).toContain("Batterie");
    expect(summary(stored)).toContain("battery");
    const entities = [entityRecord({ entity_id: "sensor.wr_mode", value_texts: { battery: "Batterie" } })];
    expect(valueText("sensor.wr_mode", "constructor", entities)).toBe("constructor");
    expect(valueText("sensor.wr_mode", "battery", entities)).toBe("Batterie");
    expect(stored.trigger[0]).toEqual({ value: { entity: "sensor.wr_mode", equals: "battery" } });
  });
});

describe("limits with their unit, and a value not chosen yet", () => {
  const power = (id: string) => (id === "sensor.pv" ? "W" : "");

  it("names the unit of the value after a limit", () => {
    expect(summary(rule({ trigger: [{ value: { entity: "sensor.pv", above: 1000 } }] }), (id) => id, undefined, power)).toBe(
      "Wenn sensor.pv über 1000 W steigt",
    );
    const cond = { kind: "value", entity: "sensor.pv", op: "above", limit: "1000", negate: false } as const;
    expect(conditionText(cond, (id) => id, undefined, power)).toBe("sensor.pv über 1000 W");
    // a value without unit, or a text compared with, stays as it is
    expect(conditionText({ ...cond, entity: "sensor.x" }, (id) => id, undefined, power)).toBe("sensor.x über 1000");
    expect(conditionText({ ...cond, op: "equals", limit: "on" }, (id) => id, undefined, power)).toBe("sensor.pv gleich on");
  });

  it("says a value is not chosen yet, instead of a bare comparison", () => {
    // it read just "unter" until a value was chosen
    expect(conditionText({ kind: "value", entity: "", op: "below", limit: "", negate: false })).toBe(
      "Wert: noch keiner gewählt",
    );
    expect(formTriggerText({ kind: "value", entity: "", op: "below", limit: "", forMinutes: 0 })).toBe(
      "Wert: noch keiner gewählt",
    );
  });

  it("shows the unit at the limit field", () => {
    const entities = [entityRecord({ entity_id: "sensor.pv", unit: "W" })];
    const cond = mount(ConditionForm, {
      props: { modelValue: { kind: "value", entity: "sensor.pv", op: "above", limit: "", negate: false }, entities },
    });
    expect(cond.text()).toContain("Grenzwert (W)");
    const trigger = mount(TriggerForm, {
      props: {
        modelValue: { kind: "value", entity: "sensor.pv", op: "above", limit: "", forMinutes: 0 },
        entities,
        hasLocation: true,
      },
    });
    expect(trigger.text()).toContain("Grenzwert (W)");
  });
});

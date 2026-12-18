import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory, type Router } from "vue-router";
import type { AutomationRule } from "../api/types";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import AutomationEditorView from "../views/AutomationEditorView.vue";
import { masterDoc, mockApi, reply, START, defined, instance } from "./helpers";

const rule = (extra: Partial<AutomationRule> = {}): AutomationRule => ({
  id: "abends",
  name: "Abends",
  enabled: true,
  min_interval_seconds: 60,
  trigger: [{ time: { at: "21:00" } }],
  action: [{ output: { device: "d", output: "o", do: "off" } }],
  ...extra,
});
const doc = (rules: AutomationRule[] = [rule()], extra: Record<string, unknown> = {}) => ({
  revision: 7,
  from_yaml: false,
  items: rules.map((r) => ({ rule: r, status: null })),
  ...extra,
});
const output = {
  device_uid: "d",
  device_key: "dk",
  instance: "i",
  key: "o",
  kind: "switch",
  editable: true,
  attached_choices: ["other"],
  settings: { allowed: true, attached: "other", confirm: false, name: "Steckdose" },
  withdrawn: false,
  blocked: null,
  values: [],
};
const OK = { ok: true, state: null, revision: 8, restart_required: false };
const error = (status: number, code: string, params: Record<string, unknown> = {}) =>
  reply(status, { error: { code, params, message: code } });

type Routes = Record<string, Response | ((init: RequestInit) => Response | Promise<Response>)>;
const routes = (list: unknown = doc(), more: Routes = {}): Routes => ({
  "GET /api/v1/ui/start": reply(200, START),
  "GET /api/v1/automations": reply(200, list),
  "GET /api/v1/outputs": reply(200, { control_active: true, items: [output] }),
  "GET /api/v1/entities": reply(200, { items: [] }),
  "GET /api/v1/config/master": reply(200, masterDoc()),
  ...more,
});

let wrapper: VueWrapper | null = null;
let router: Router;

async function open(path: string, table: Routes, role: "operator" | "viewer" = "operator") {
  const api = mockApi(table);
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = role;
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

describe("a new rule", () => {
  it("shows three empty sections and cannot be saved yet", async () => {
    await open("/automationen/neu", routes());
    for (const section of ["trigger", "condition", "action"]) {
      expect(has(`section-${section}`)).toBe(true);
    }
    expect(defined(wrapper).findAll("[data-test^='card-']")).toHaveLength(0);
    expect(disabled("save")).toBe(true);
  });

  it("can be saved with a name, a trigger and a complete action", async () => {
    const api = await open("/automationen/neu", routes(doc([]), { "PUT /api/v1/automations/mein_licht": reply(200, OK) }));
    await part("rule-name").setValue("Mein Licht");
    await click("add-trigger");
    await click("add-trigger-time");
    await click("add-action");
    await click("add-action-output");
    expect(disabled("save")).toBe(true); // the action has no output yet
    const store = (await import("../stores/automationEditor")).useAutomationEditor();
    store.form.actions = [{ device: "d", output: "o", do: "on", value: null }];
    await flushPromises();
    expect(disabled("save")).toBe(false);
    await click("save");
    await flushPromises();
    expect(api.calls.some((c) => c.key === "PUT /api/v1/automations/mein_licht")).toBe(true);
    // the list is loaded lazily: the first time that takes a moment
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe("/automationen"));
  });

  it("a value to set must be picked before the rule can be saved", async () => {
    const valueOutput = {
      ...output,
      key: "mode",
      kind: "value",
      values: [
        {
          entity_id: "nu.mode", point: "mode", entity_type: "number", action: null, writable: true,
          limits: { minimum: "0", maximum: "2", step: "1", values: [], unit: null },
        },
      ],
    };
    await open(
      "/automationen/neu",
      routes(doc([]), { "GET /api/v1/outputs": reply(200, { control_active: true, items: [valueOutput] }) }),
    );
    await part("rule-name").setValue("Modus");
    await click("add-trigger");
    await click("add-trigger-time");
    await click("add-action");
    await click("add-action-output");
    await part("action-output").setValue("d|mode");
    await flushPromises();
    expect(disabled("save")).toBe(true); // "set" is chosen, but no value yet
    await part("action-set").setValue("1");
    await flushPromises();
    expect(disabled("save")).toBe(false);
  });

  it("adding and removing cards changes the lists, and ten is the limit", async () => {
    await open("/automationen/neu", routes(doc([])));
    for (let i = 0; i < 10; i++) {
      await click("add-trigger");
      await click("add-trigger-sun");
    }
    expect(defined(wrapper).findAll("[data-test^='card-trigger-']")).toHaveLength(10);
    expect(disabled("add-trigger")).toBe(true);
    await click("remove-trigger-0");
    expect(defined(wrapper).findAll("[data-test^='card-trigger-']")).toHaveLength(9);
    expect(disabled("add-trigger")).toBe(false);
  });
});

describe("an existing rule", () => {
  it("shows its cards in words", async () => {
    await open("/automationen/abends", routes());
    expect(instance(part("rule-name").element, HTMLInputElement).value).toBe("Abends");
    expect(part("card-trigger-0").text()).toContain("Täglich 21:00");
    expect(part("card-action-0").text()).toContain("Steckdose: ausschalten");
  });

  it("an action whose output is gone still shows and can be removed", async () => {
    await open(
      "/automationen/abends",
      routes(doc([rule({ action: [{ output: { device: "weg", output: "x", do: "on" } }] })])),
    );
    expect(part("card-action-0").text()).toContain("unbekannter Ausgang");
    await click("remove-action-0");
    expect(has("card-action-0")).toBe(false);
  });

  it("the arrows change the order of the actions", async () => {
    const two = rule({
      action: [
        { output: { device: "d", output: "o", do: "on" } },
        { output: { device: "d", output: "o", do: "off" } },
      ],
    });
    await open("/automationen/abends", routes(doc([two])));
    expect(part("card-action-0").text()).toContain("einschalten");
    await click("down-action-0");
    expect(part("card-action-0").text()).toContain("ausschalten");
    expect(part("card-action-1").text()).toContain("einschalten");
    await click("up-action-1");
    expect(part("card-action-0").text()).toContain("einschalten");
    expect(has("up-action-0")).toBe(false);
    expect(has("down-action-1")).toBe(false);
  });

  it("a rule the editor cannot show has no save button but a switch and delete", async () => {
    await open(
      "/automationen/abends",
      routes(doc([rule({ condition: { any: [{ sun: { is: "day" } }] } })])),
    );
    expect(has("editor-unsupported")).toBe(true);
    expect(has("save")).toBe(false);
    expect(has("delete-rule")).toBe(true);
    expect(has("unsupported-enabled")).toBe(true);
  });

  it("a rule from the file shows the note and no controls", async () => {
    await open("/automationen/abends", routes(doc([rule()], { from_yaml: true })));
    expect(has("editor-yaml")).toBe(true);
    expect(has("save")).toBe(false);
    expect(has("delete-rule")).toBe(false);
  });

  it("an unknown id says so", async () => {
    await open("/automationen/gibtsnicht", routes());
    expect(part("editor-error-top").text()).toContain("nicht");
  });
});

describe("leaving", () => {
  it("cancel without changes leaves at once", async () => {
    await open("/automationen/abends", routes());
    await click("cancel");
    expect(router.currentRoute.value.path).toBe("/automationen");
  });

  it("cancel with changes asks first and stays on no", async () => {
    await open("/automationen/abends", routes());
    await part("rule-name").setValue("Anders");
    await click("cancel");
    expect(has("confirm-dialog")).toBe(true);
    await click("confirm-cancel");
    expect(router.currentRoute.value.path).toBe("/automationen/abends");
    await click("cancel");
    await click("confirm-ok");
    expect(router.currentRoute.value.path).toBe("/automationen");
  });

  it("deleting asks, then sends DELETE and goes back", async () => {
    const api = await open(
      "/automationen/abends",
      routes(doc(), { "DELETE /api/v1/automations/abends": reply(200, OK) }),
    );
    await click("delete-rule");
    expect(api.calls.some((c) => c.key.startsWith("DELETE"))).toBe(false);
    await click("confirm-ok");
    expect(api.calls.filter((c) => c.key.startsWith("DELETE"))).toHaveLength(1);
    expect(router.currentRoute.value.path).toBe("/automationen");
  });

  it("a viewer is sent to the list", async () => {
    await open("/automationen/abends", routes(), "viewer");
    expect(router.currentRoute.value.path).toBe("/automationen");
  });
});

describe("refusals", () => {
  it("stale keeps the entries and says so", async () => {
    await open(
      "/automationen/abends",
      routes(doc(), { "PUT /api/v1/automations/abends": error(409, "stale_revision") }),
    );
    await part("rule-name").setValue("Neu benannt");
    await click("save");
    expect(has("editor-stale")).toBe(true);
    expect(instance(part("rule-name").element, HTMLInputElement).value).toBe("Neu benannt");
  });

  it("an error of a section shows at the section and marks the card", async () => {
    await open(
      "/automationen/abends",
      routes(doc(), { "PUT /api/v1/automations/abends": error(422, "invalid_parameter", { name: "0.action.0.output" }) }),
    );
    await part("rule-name").setValue("Neu benannt");
    await click("save");
    expect(has("editor-error-action")).toBe(true);
    expect(part("card-action-0").attributes("data-bad")).toBeDefined();
  });
});

describe("the small things of the review", () => {
  it("a minimum interval the server would refuse blocks saving and is explained", async () => {
    await open("/automationen/abends", routes());
    const store = (await import("../stores/automationEditor")).useAutomationEditor();
    expect(disabled("save")).toBe(false);
    store.form.minInterval = 5;
    await flushPromises();
    expect(disabled("save")).toBe(true);
    expect(has("interval-error")).toBe(true);
    // an emptied number field gives the form an empty text, not a number
    await part("rule-interval").setValue("");
    await flushPromises();
    expect(store.form.minInterval).toBe("");
    expect(disabled("save")).toBe(true);
    store.form.minInterval = 60;
    await flushPromises();
    expect(disabled("save")).toBe(false);
  });

  it("an empty time blocks saving", async () => {
    await open("/automationen/abends", routes());
    const store = (await import("../stores/automationEditor")).useAutomationEditor();
    store.form.triggers = [{ kind: "time", at: "", days: [] }];
    await flushPromises();
    expect(disabled("save")).toBe(true);
  });

  it("an action with position or brightness needs its value", async () => {
    await open("/automationen/abends", routes());
    const store = (await import("../stores/automationEditor")).useAutomationEditor();
    store.form.actions = [{ device: "d", output: "o", do: "position", value: null }];
    await flushPromises();
    expect(disabled("save")).toBe(true);
  });

  it("the marker of a server error goes away when the cards change", async () => {
    const two = rule({
      action: [
        { output: { device: "d", output: "o", do: "on" } },
        { output: { device: "d", output: "o", do: "off" } },
      ],
    });
    await open(
      "/automationen/abends",
      routes(doc([two]), { "PUT /api/v1/automations/abends": error(422, "invalid_parameter", { name: "0.action.1.output" }) }),
    );
    await part("rule-name").setValue("Neu benannt");
    await click("save");
    expect(part("card-action-1").attributes("data-bad")).toBeDefined();
    await click("remove-action-0");
    expect(defined(wrapper).find("[data-bad]").exists()).toBe(false);
    expect(has("editor-error-action")).toBe(false);
  });

  it("the buttons of a card say which card they belong to", async () => {
    await open("/automationen/abends", routes());
    expect(part("remove-trigger-0").attributes("aria-label")).toContain("Täglich 21:00");
    expect(part("edit-action-0").attributes("aria-label")).toContain("ausschalten");
  });

  it("the errors of a section are announced", async () => {
    await open(
      "/automationen/abends",
      routes(doc(), { "PUT /api/v1/automations/abends": error(422, "invalid_parameter", { name: "0.trigger" }) }),
    );
    await part("rule-name").setValue("Neu benannt");
    await click("save");
    expect(part("editor-error-trigger").attributes("role")).toBe("alert");
  });

  it("going from one rule to another opens the other", async () => {
    const both = doc([rule({ id: "a", name: "A" }), rule({ id: "b", name: "B" })]);
    await open("/automationen/a", routes(both));
    expect(instance(part("rule-name").element, HTMLInputElement).value).toBe("A");
    await router.push("/automationen/b");
    await flushPromises();
    expect(instance(part("rule-name").element, HTMLInputElement).value).toBe("B");
  });
});

describe("the editor uses framed groups", () => {
  it("the three sections are fieldsets with their titles in the legend", async () => {
    await open("/automationen/neu", routes());
    for (const section of ["trigger", "condition", "action"]) {
      const frame = part(`section-${section}`);
      expect(frame.element.tagName).toBe("FIELDSET");
      expect(frame.find("legend").exists()).toBe(true);
      expect(frame.find("h2").exists()).toBe(false);
    }
    expect(part("section-trigger").get("legend").text()).toContain("Sobald");
  });

  it("name and the active switch sit in a fieldset called Regel", async () => {
    await open("/automationen/neu", routes());
    const frame = part("section-general");
    expect(frame.element.tagName).toBe("FIELDSET");
    expect(frame.get("legend").text()).toBe("Regel");
    expect(frame.find("[data-test=rule-name]").exists()).toBe(true);
    expect(frame.find("[data-test=rule-enabled]").exists()).toBe(true);
  });
});

describe("setting a value", () => {
  const modeOutput = {
    ...output,
    key: "mode",
    kind: "value",
    values: [
      {
        entity_id: "nu.mode", point: "mode", entity_type: "number", action: null, writable: true,
        limits: { minimum: "0", maximum: "2", step: "1", values: [], unit: null },
      },
    ],
  };
  const setRule = (value: number) =>
    rule({ action: [{ output: { device: "d", output: "mode", do: "set", value } }] });
  const withMode = (value: number) =>
    routes(doc([setRule(value)]), {
      "GET /api/v1/outputs": reply(200, { control_active: true, items: [modeOutput] }),
    });

  it("a value inside the limits can be saved", async () => {
    await open("/automationen/abends", withMode(1));
    await part("rule-name").setValue("Neu benannt");
    expect(disabled("save")).toBe(false);
  });

  it("a value outside the limits cannot be saved", async () => {
    await open("/automationen/abends", withMode(9));
    await part("rule-name").setValue("Neu benannt");
    expect(disabled("save")).toBe(true);
  });
});

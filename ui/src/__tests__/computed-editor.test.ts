import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia, type Pinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory, type Router } from "vue-router";
import DeviceActions from "../components/DeviceActions.vue";
import StepKind from "../components/wizard/StepKind.vue";
import { createAppRouter } from "../router";
import { useComputedEditor } from "../stores/computedEditor";
import { useDevices } from "../stores/devices";
import { useSession } from "../stores/session";
import { language } from "../text";
import ComputedEditorView from "../views/ComputedEditorView.vue";
import DevicesView from "../views/DevicesView.vue";
import type { Component } from "vue";
import { masterDoc, mockApi, nth, reply, START, type SentIntegration, defined, instance, shaped, isSentChange, readPath } from "./helpers";

const CATALOG = {
  measurement_classes: [
    { key: "power", units: ["W", "kW"], counter: false },
    { key: "energy", units: ["Wh", "kWh"], counter: true },
    { key: "other", units: null, counter: true },
  ],
  units: ["W", "kW", "Wh", "kWh"],
};
const WR = { uid: "m:wr", integration: "meter", device_key: "wr", name: "WR1", manufacturer: "", model: "", instance: "wr", display: null };
const CALC = {
  uid: "computed:calc", integration: "computed", device_key: "calc", name: "Meine Werte", manufacturer: "", model: "",
  instance: "calc", display: { points: ["old", "gone"], source: "config", available: ["old", "gone"], default: ["old"] },
};
const entity = (uid: string, device_uid: string, point: string, label: string) => ({
  uid, entity_id: `sensor.${point}`, device_uid, point, name_text: label, entity_type: "sensor", unit: "W",
  measurement_class: "power", role: "none", orphaned: false,
});
const ENTITIES = [
  entity("m:wr:p", "m:wr", "p", "Leistung"),
  entity("computed:calc:old", "computed:calc", "old", "Alt"),
  entity("computed:calc:gone", "computed:calc", "gone", "Weg"),
];
const stored = (key: string, name: string, extra: Record<string, unknown> = {}) => ({
  key, name, measurement_class: "power", unit: "W", value_behavior: "measurement", formula: "a",
  inputs: [{ name: "a", source: "m:wr:p" }], ...extra,
});
const VALUES = [stored("old", "Alt"), stored("gone", "Weg")];
const DETAILS = {
  id: "calc", revision: 7, plugin: "computed", title: "Meine Werte", address: null,
  entities: { old: { role: "grid_import" }, other: { role: "none" } }, settings: { values: VALUES },
};
const SAVED = { ok: true, state: "running", revision: 8, restart_required: false };
const refused = (status: number, code: string, extra: Record<string, unknown> = {}) =>
  reply(status, { error: { code, params: {}, message: code }, issues: [], rolled_back: false, ...extra });

const checked = (init: RequestInit) => {
  const body = JSON.parse(String(init.body));
  const previews = Object.fromEntries(
    body.settings.values.map((v: { key: string }) => [v.key, { value: "5", incomplete: false, reason: null }]),
  );
  return reply(200, { revision: 99, uids: {}, findings: [], previews });
};

type Routes = Record<string, Response | ((init: RequestInit) => Response | Promise<Response>)>;
function routes(extra: Routes = {}): Routes {
  return {
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/devices": reply(200, { items: [WR, CALC] }),
    "GET /api/v1/entities": reply(200, { items: ENTITIES }),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, {
      items: [
        { id: "wr", plugin: "meter", state: "running", editable: true },
        { id: "calc", plugin: "computed", state: "running", editable: true },
        { id: "yaml", plugin: "computed", state: "running", editable: false },
      ],
    }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/setup/catalog": reply(200, CATALOG),
    "GET /api/v1/integrations/calc": reply(200, DETAILS),
    "GET /api/v1/exports": reply(200, { revision: 7, items: [] }),
    "POST /api/v1/setup/check": checked,
    ...extra,
  };
}

let wrapper: VueWrapper | null = null;
let pinia: Pinia;
let router: Router;
let confirm: ReturnType<typeof vi.fn>;

async function open(path = "/geraete/berechnet/calc", extra: Routes = {}, keepPinia = false) {
  const api = mockApi(routes(extra));
  if (!keepPinia) pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  router = createAppRouter(createMemoryHistory());
  await router.push(path);
  await router.isReady();
  wrapper = mount(ComputedEditorView, { attachTo: document.body, global: { plugins: [pinia, router] } });
  await flushPromises();
  return { api, editor: useComputedEditor() };
}
const part = (name: string) => defined(wrapper).get(`[data-test='${name}']`);
const has = (name: string) => defined(wrapper).find(`[data-test='${name}']`).exists();
const click = async (name: string) => {
  await part(name).trigger("click");
  await flushPromises();
};
const save = () => click("editor-save");
const calls = (api: ReturnType<typeof mockApi>, key: string) => api.calls.filter((c) => c.key === key).map((c) => c.body);
const cards = () => defined(wrapper).findAll("section.value-card").map((c) => defined(c.attributes("data-test")).slice("card-".length));
const inCard = (key: string, name: string) => part(`card-${key}`).get(`[data-test='${name}']`);

/** Fills the open card: a name, the first value of WR1 as input `a`, the formula `a`. */
async function fill(key: string, name: string) {
  await inCard(key, "value-name").setValue(name);
  await inCard(key, "source-button-0").trigger("click");
  await inCard(key, "source-option-m:wr:p").trigger("click");
  await inCard(key, "value-formula").setValue("a");
  await flushPromises();
}
async function fillNew() {
  await part("editor-title").setValue("PV Summe");
  await fill(defined(cards()[0]), "Gesamt");
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
  confirm = vi.fn(() => true);
  vi.stubGlobal("confirm", confirm);
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  useDevices(pinia)?.stop();
  vi.unstubAllGlobals();
});

describe("the ways to the editor", () => {
  async function mounted(component: Component, props: Record<string, unknown> = {}) {
    mockApi(routes());
    pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    router = createAppRouter(createMemoryHistory());
    await router.push("/geraete");
    await router.isReady();
    wrapper = mount(component, { props, global: { plugins: [pinia, router] } });
    await flushPromises();
  }

  it("the wizard offers computed values as a fixed card", async () => {
    await mounted(StepKind);
    const card = defined(wrapper).get("[data-test=kind-computed]");
    expect(card.text()).toContain("Berechnete Werte");
    await click("kind-computed");
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("computed-new"));
  });

  const view = (extra: Record<string, unknown>) => ({
    uid: "computed:calc", name: "Meine Werte", integration: "computed", instance: "calc", editable: true,
    device_key: "calc", display: null, ...extra,
  });

  it("\u201eGerät bearbeiten\u201c of a computed device opens its editor under it, without a new page", async () => {
    await mounted(DeviceActions, { device: view({}) });
    expect(defined(wrapper).get("[data-test='edit-computed:calc']").text()).toBe("Gerät bearbeiten");
    await click("edit-computed:calc");
    await vi.waitFor(() => expect(has("computed-editor")).toBe(true));
    expect(router.currentRoute.value.name).not.toBe("computed-edit");
    expect(defined(wrapper).get("[data-test=computed-editor] legend").text()).toBe("Allgemein");
    await click("editor-cancel");
    expect(has("computed-editor")).toBe(false);
  });

  it("removing stays as it is, and a YAML device stays locked", async () => {
    await mounted(DeviceActions, { device: view({}) });
    await click("remove-computed:calc");
    expect(has("remove-confirm")).toBe(true);
    defined(wrapper).unmount();
    await mounted(DeviceActions, { device: view({ editable: false }) });
    expect(has("locked-computed:calc")).toBe(true);
    expect(has("edit-computed:calc")).toBe(false);
  });
});

describe("a new computed device", () => {
  const CREATED = reply(201, SAVED);

  it("is added without a connection, with the id it was checked with", async () => {
    const { api, editor } = await open("/geraete/berechnet/neu");
    const made = editor.instance;
    const details = { ...DETAILS, id: made, revision: 8, title: "PV Summe" };
    expect(made).toMatch(/^berechnet_[a-z0-9]{6}$/);
    await fillNew();
    const key = defined(cards()[0]);
    mockApi(
      routes({
        "POST /api/v1/integrations": CREATED,
        [`GET /api/v1/integrations/${made}`]: reply(200, { ...details, settings: { values: editor.settings() } }),
        "GET /api/v1/devices": reply(200, { items: [WR, { ...CALC, instance: made }] }),
      }),
    );
    const sent = vi.mocked(fetch);
    await click("editor-refresh");
    await save();
    const posts = sent.mock.calls.filter(([url, init]) => url === "/api/v1/integrations" && init?.method === "POST");
    expect(posts).toHaveLength(1);
    expect(JSON.parse(String(defined(defined(posts[0])[1]).body))).toEqual({
      base_revision: 2,
      integration: {
        id: made,
        plugin: "computed",
        title: "PV Summe",
        settings: {
          values: [
            {
              key, name: "Gesamt", measurement_class: "other", unit: "", value_behavior: "measurement",
              formula: "a", inputs: [{ name: "a", source: "m:wr:p" }],
            },
          ],
        },
      },
    });
    const checks = sent.mock.calls.filter(([url]) => url === "/api/v1/setup/check");
    expect(JSON.parse(String(defined(defined(checks[0])[1]).body)).id).toBe(made);
    expect(api).toBeDefined();
    // once it exists it is changed in the device list, as every other device
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe("/geraete"));
  });

  it("has no roles and no display choice before it exists", async () => {
    await open("/geraete/berechnet/neu");
    expect(has("values-table")).toBe(false);
    expect(cards()).toHaveLength(1);
    expect(part(`card-${cards()[0]}`).find("[data-test=value-name]").exists()).toBe(true); // open
  });

  it("gaps stop saving and show at their cards", async () => {
    const { api } = await open("/geraete/berechnet/neu");
    await click("editor-add");
    const [first, second] = cards();
    await save();
    expect(calls(api, "POST /api/v1/integrations")).toEqual([]);
    expect(part("editor-failure").text()).toContain("fehlt noch");
    expect(part("editor-title-gap").text()).not.toBe("");
    expect(inCard(defined(first), "gap-name").text()).toContain("ausfüllen"); // the first card with a gap opens
    expect(part(`card-${second}`).find("[data-test=card-attention]").exists()).toBe(true);
  });

  it("needs at least one value and takes at most 100", async () => {
    const { api, editor } = await open("/geraete/berechnet/neu");
    await part("editor-title").setValue("Leer");
    await inCard(defined(cards()[0]), "value-remove").trigger("click");
    await part("confirm-ok").trigger("click");
    await save();
    expect(part("editor-failure").text()).toContain("mindestens einen Wert");
    expect(calls(api, "POST /api/v1/integrations")).toEqual([]);
    for (let n = 0; n < 100; n += 1) editor.addValue();
    await flushPromises();
    expect(instance(part("editor-add").element, HTMLButtonElement).disabled).toBe(true);
  });

  it("a lost answer does not add a second device", async () => {
    let posts = 0;
    let sentValues: unknown[] = [];
    let made = "";
    const { editor } = await open("/geraete/berechnet/neu", {
      "POST /api/v1/integrations": (init) => {
        posts += 1;
        sentValues = JSON.parse(String(init.body)).integration.settings.values;
        throw new TypeError("the connection broke");
      },
    });
    made = editor.instance;
    await fillNew();
    const lookup = () => reply(200, { ...DETAILS, id: made, revision: 8, title: "PV Summe", settings: { values: sentValues } });
    const first = routes({
      "POST /api/v1/integrations": () => {
        posts += 1;
        sentValues = editor.settings();
        throw new TypeError("the connection broke");
      },
      [`GET /api/v1/integrations/${made}`]: lookup,
    });
    mockApi(first);
    await save();
    expect(editor.isNew).toBe(false);
    expect(part("editor-saved").text()).toContain("Gespeichert");
    await save(); // nothing changed since: nothing is sent
    expect(posts).toBe(1);
  });

  it("a lost answer is found at the next try if the platform could not be asked", async () => {
    const { editor } = await open("/geraete/berechnet/neu");
    const made = editor.instance;
    await fillNew();
    mockApi(routes({
      "POST /api/v1/integrations": () => { throw new TypeError("down"); },
      [`GET /api/v1/integrations/${made}`]: () => { throw new TypeError("down"); },
    }));
    await save();
    expect(editor.isNew).toBe(true);
    const again = mockApi(routes({
      "POST /api/v1/integrations": refused(409, "stale_revision"),
      [`GET /api/v1/integrations/${made}`]: reply(200, { ...DETAILS, id: made, revision: 8, title: "PV Summe", settings: { values: editor.settings() } }),
    }));
    await save();
    expect(editor.isNew).toBe(false);
    expect(part("editor-saved").text()).toContain("Gespeichert");
    expect(calls(again, "POST /api/v1/integrations")).toHaveLength(1);
  });

  it("changed elsewhere: only the base is read again", async () => {
    const { editor } = await open("/geraete/berechnet/neu");
    await fillNew();
    const api = mockApi(routes({
      "POST /api/v1/integrations": refused(409, "stale_revision"),
      [`GET /api/v1/integrations/${editor.instance}`]: refused(404, "not_found"),
      "GET /api/v1/config/master": reply(200, masterDoc({})),
    }));
    await save();
    expect(part("editor-failure").text()).toContain("woanders geändert");
    expect(calls(api, "GET /api/v1/config/master")).toHaveLength(1);
    expect(inCard(defined(cards()[0]), "value-name").element).toHaveProperty("value", "Gesamt");
  });
});

describe("changing a computed device", () => {
  const patches = (api: ReturnType<typeof mockApi>) => calls(api, "PATCH /api/v1/integrations/calc");
  const ok = { "PATCH /api/v1/integrations/calc": reply(200, SAVED) };
  const openCard = (key: string) => part(`card-${key}`).get("[data-test=card-head]").trigger("click");

  it("one card is open at a time, none at first", async () => {
    await open();
    expect(cards()).toEqual(["old", "gone"]);
    expect(defined(wrapper).findAll("[data-test=value-name]")).toHaveLength(0);
    await openCard("old");
    await openCard("gone");
    expect(defined(wrapper).findAll("[data-test=value-name]")).toHaveLength(1);
    expect(part("card-gone").find("[data-test=value-name]").exists()).toBe(true);
  });

  it("locks what the platform has created, and nothing else", async () => {
    await open("/geraete/berechnet/calc", {
      "GET /api/v1/integrations/calc": reply(200, { ...DETAILS, settings: { values: [...VALUES, stored("never", "Nie")] } }),
    });
    await openCard("old");
    expect(inCard("old", "value-unit").attributes("disabled")).toBeDefined();
    await openCard("never");
    expect(inCard("never", "value-unit").attributes("disabled")).toBeUndefined();
  });

  it("sends only the values when only a formula changed", async () => {
    const { api } = await open("/geraete/berechnet/calc", ok);
    await openCard("old");
    await inCard("old", "value-formula").setValue("a * 2");
    await save();
    expect(patches(api)).toEqual([
      { base_revision: 7, changes: { settings: { values: [{ ...VALUES[0], formula: "a * 2" }, VALUES[1]] } } },
    ]);
  });

  it("sends a new name with the values", async () => {
    const { api } = await open("/geraete/berechnet/calc", ok);
    await part("editor-title").setValue("  Neu ");
    await save();
    expect(patches(api)).toEqual([{ base_revision: 7, changes: { title: "Neu", settings: { values: VALUES } } }]);
  });

  it("sends roles with the values, on top of the saved overrides", async () => {
    const { api } = await open("/geraete/berechnet/calc", ok);
    useComputedEditor().setRoles({ ...useComputedEditor().roles, gone: "pv_production" });
    await save();
    expect(readPath(nth(patches(api), 0), "changes")).toEqual({
      settings: { values: VALUES },
      entities: { old: { role: "grid_import" }, other: { role: "none" }, gone: { role: "pv_production" } },
    });
  });

  it("has no display and no roles of its own: \u201eWerte bearbeiten\u201c has them", async () => {
    await open("/geraete/berechnet/calc", ok);
    expect(has("values-table")).toBe(false);
  });


  it("sends a display choice alone", async () => {
    const { api } = await open("/geraete/berechnet/calc", ok);
    useComputedEditor().selectionEdit = ["gone", "old"];
    await save();
    expect(patches(api)).toEqual([{ base_revision: 7, changes: { display: { calc: ["gone", "old"] } } }]);
  });

  it("drops a removed value from a display choice it sends", async () => {
    const { api } = await open("/geraete/berechnet/calc", ok);
    useComputedEditor().selectionEdit = ["gone", "old"];
    await openCard("gone");
    await inCard("gone", "value-remove").trigger("click");
    await part("confirm-ok").trigger("click");
    await save();
    expect(readPath(nth(patches(api), 0), "changes")).toEqual({ settings: { values: [VALUES[0]] }, display: { calc: ["old"] } });
  });

  it("sends nothing when nothing changed", async () => {
    const { api } = await open();
    await save();
    expect(patches(api)).toEqual([]);
  });

  it.each([
    [{ settings: {} }],
    [{ settings: { values: "x" } }],
    [{ settings: { values: [] } }],
    [{ plugin: "meter" }],
  ])("does not open a device whose values cannot be read (%o)", async (patch) => {
    await open("/geraete/berechnet/calc", { "GET /api/v1/integrations/calc": reply(200, { ...DETAILS, ...patch }) });
    expect(part("editor-status").text()).toContain("nicht lesen");
    expect(has("editor-save")).toBe(false);
  });

  it("says that a device is gone", async () => {
    await open("/geraete/berechnet/nobody", { "GET /api/v1/integrations/nobody": refused(404, "not_found") });
    expect(part("editor-status").text()).toContain("gibt es nicht mehr");
    expect(has("editor-save")).toBe(false);
  });

  it("keeps a device of the configuration file locked", async () => {
    await open("/geraete/berechnet/yaml", { "GET /api/v1/integrations/yaml": refused(404, "not_found") });
    expect(part("editor-status").text()).toContain("Konfigurationsdatei");
    expect(has("editor-save")).toBe(false);
  });

  it("locks the page when the check says the device is from the file", async () => {
    await open("/geraete/berechnet/calc", { "POST /api/v1/setup/check": refused(409, "from_yaml") });
    expect(part("editor-status").text()).toContain("Konfigurationsdatei");
    expect(has("editor-save")).toBe(false);
  });

  it("checks a saved device when it opens, when a card opens and on request", async () => {
    const faulty = () =>
      reply(200, {
        revision: 7, uids: {}, previews: {},
        findings: [{ severity: "error", code: "resetting_inputs", index: 1, field: "value_behavior", input: null, params: {}, message: "So nicht.", hint: "Anders." }],
      });
    const { api } = await open("/geraete/berechnet/calc", { "POST /api/v1/setup/check": faulty });
    expect(part("card-gone").find("[data-test=card-attention]").exists()).toBe(true);
    const asked = () => calls(api, "POST /api/v1/setup/check").length;
    expect(asked()).toBe(1);
    await openCard("gone");
    await flushPromises();
    expect(asked()).toBe(2);
    expect(part("card-gone").text()).toContain("So nicht.");
    await click("editor-refresh");
    expect(asked()).toBe(3);
  });

  it("says when there is no preview, and still saves", async () => {
    const { api } = await open("/geraete/berechnet/calc", { ...ok, "POST /api/v1/setup/check": refused(403, "forbidden") });
    expect(part("editor-preview-unavailable").text()).toContain("nicht verfügbar");
    await part("editor-title").setValue("Neu");
    await save();
    expect(patches(api)).toHaveLength(1);
  });

  it("shows what belongs to no card at the top", async () => {
    await open("/geraete/berechnet/calc", {
      "POST /api/v1/setup/check": () =>
        reply(200, {
          revision: 7, uids: {}, previews: {},
          findings: [{ severity: "hint", code: "breaks_other", index: null, field: null, input: null, params: {}, message: "Anderes bricht.", hint: "" }],
        }),
    });
    expect(part("editor-global").text()).toContain("Anderes bricht.");
  });

  it("removing a value asks and names its readers", async () => {
    const values = [VALUES[0], stored("gone", "Weg", { inputs: [{ name: "a", source: "computed:calc:old" }] })];
    await open("/geraete/berechnet/calc", { "GET /api/v1/integrations/calc": reply(200, { ...DETAILS, settings: { values } }) });
    await openCard("old");
    const remove = () => inCard("old", "value-remove").trigger("click");
    await remove();
    const question = part("confirm-dialog");
    expect(question.text()).toContain("Alt");
    expect(question.text()).toContain("Weg");
    expect(question.classes()).toContain("danger-question");
    await part("confirm-cancel").trigger("click");
    expect(cards()).toEqual(["old", "gone"]);
    expect(has("confirm-dialog")).toBe(false);
    await remove();
    await part("confirm-ok").trigger("click");
    expect(cards()).toEqual(["gone"]);
  });

  it("copy makes a new open card with inputs and formula", async () => {
    const { editor } = await open();
    await openCard("old");
    await inCard("old", "value-copy").trigger("click");
    await flushPromises();
    const copy = defined(cards()[1]);
    expect(copy).toMatch(/^w[a-z0-9]{8}$/);
    expect(inCard(copy, "value-name").element).toHaveProperty("value", "Alt (Kopie)");
    expect(inCard(copy, "value-unit").attributes("disabled")).toBeUndefined();
    expect(editor.values[1]).toMatchObject({ formula: "a", inputs: [{ name: "a", source: "m:wr:p" }] });
  });

  it("takes the revision read at opening as base, not the one of a check", async () => {
    const { api } = await open("/geraete/berechnet/calc", ok); // the check says 99
    await part("editor-title").setValue("Neu");
    await save();
    expect(readPath(nth(patches(api), 0), "base_revision")).toBe(7);
  });

  it("keeps the inputs of a refused save and shows the issues at their place", async () => {
    const issues = [
      { path: ["integrations", 0, "settings", "values", 1, "inputs", 0], code: "x", params: {}, message: "Eingang falsch.", hint: "" },
      { path: ["integrations", 0, "title"], code: "y", params: {}, message: "Ganz woanders.", hint: "" },
    ];
    await open("/geraete/berechnet/calc", { "PATCH /api/v1/integrations/calc": refused(422, "invalid", { issues }) });
    await part("editor-title").setValue("Neu");
    await save();
    expect(inCard("gone", "findings-input-0").text()).toContain("Eingang falsch."); // its card opens
    expect(part("editor-failure").text()).toContain("Ganz woanders.");
    expect(part("editor-title").element).toHaveProperty("value", "Neu");
  });

  it("says once what the check and a refused save both say", async () => {
    const found = (code: string, field: string, message: string) => ({
      severity: "error", code, index: 1, field, input: null, params: {}, message, hint: "",
    });
    const issue = (code: string, field: string, message: string) => ({
      path: ["integrations", 0, "settings", "values", 1, field], code, params: {}, message, hint: "",
    });
    const both = "Aus beiden.";
    await open("/geraete/berechnet/calc", {
      "POST /api/v1/setup/check": () => reply(200, {
        revision: 7, uids: {}, previews: {},
        findings: [found("resetting_inputs", "formula", both), found("c", "formula", "Nur geprüft.")],
      }),
      "PATCH /api/v1/integrations/calc": refused(422, "invalid", {
        issues: [issue("resetting_inputs", "formula", both), issue("s", "formula", "Nur gespeichert.")],
      }),
    });
    await part("editor-title").setValue("Neu");
    await save();
    const texts = inCard("gone", "findings-formula").findAll("li").map((li) => li.text());
    expect(texts.sort()).toEqual(["Aus beiden.", "Nur geprüft.", "Nur gespeichert."]);
  });

  it("names at the bottom which value stops the save, also when another card is open", async () => {
    const issue = {
      path: ["integrations", 0, "settings", "values", 0, "value_behavior"], code: "resetting_inputs",
      params: {}, message: "Lässt sich nicht berechnen.", hint: "",
    };
    await open("/geraete/berechnet/calc", {
      "PATCH /api/v1/integrations/calc": refused(422, "invalid", { issues: [issue, issue] }),
    });
    await part("card-gone").get("[data-test='card-head']").trigger("click");
    await inCard("gone", "value-name").setValue("Korrigierte Kopie");
    await save();
    const lines = part("editor-failure").findAll("p").map((p) => p.text());
    expect(lines).toEqual([
      "Nichts wurde gespeichert. Das steht im Weg:",
      "„Alt“: Lässt sich nicht berechnen.",
    ]);
    expect(inCard("old", "findings-card").text()).toContain("Lässt sich nicht berechnen.");
  });

  it.each([
    ["a start that failed", () => refused(502, "start_failed", { rolled_back: true })],
    ["a key that was used", () => refused(422, "invalid", {
      issues: [{ path: ["integrations", 0, "settings", "values", 2, "key"], code: "key_used", params: {}, message: "Belegt.", hint: "" }],
    })],
  ])("gives new values new keys after %s", async (_name, answer) => {
    let first = true;
    const { api, editor } = await open("/geraete/berechnet/calc", {
      "PATCH /api/v1/integrations/calc": () => {
        const given = first ? answer() : reply(200, SAVED);
        first = false;
        return given;
      },
    });
    editor.addValue();
    await flushPromises();
    const added = defined(cards()[2]);
    await fill(added, "Neu");
    editor.addValue();
    await flushPromises();
    const reader = defined(cards()[3]);
    await fill(reader, "Liest");
    defined(defined(editor.values[3]).inputs[0]).source = `computed:calc:${added}`;
    await save();
    await save();
    const both = patches(api).map((p) => defined(shaped(p, isSentChange).changes.settings.values));
    const one = nth(both, 0);
    const two = nth(both, 1);
    expect(two.slice(0, 2)).toEqual(one.slice(0, 2));
    expect(nth(two, 2).key).not.toBe(nth(one, 2).key);
    expect(nth(two, 3).key).not.toBe(nth(one, 3).key);
    expect(nth(defined(nth(two, 3).inputs), 0).source).toBe(`computed:calc:${nth(two, 2).key}`);
  });

  it("changed elsewhere, but not this device: the next save goes through", async () => {
    let tries = 0;
    const { api } = await open("/geraete/berechnet/calc", {
      "PATCH /api/v1/integrations/calc": () => (tries++ === 0 ? refused(409, "stale_revision") : reply(200, SAVED)),
    });
    await part("editor-title").setValue("Neu");
    const later = mockApi(routes({
      "PATCH /api/v1/integrations/calc": () => (tries++ === 0 ? refused(409, "stale_revision") : reply(200, SAVED)),
      "GET /api/v1/integrations/calc": reply(200, { ...DETAILS, revision: 11 }),
    }));
    await save();
    expect(part("editor-failure").text()).toContain("dieses Gerät nicht");
    await save();
    expect(patches(later).map((p) => readPath(p, "base_revision"))).toEqual([7, 11]);
    expect(api).toBeDefined();
  });

  it("this device changed elsewhere: nothing is overwritten, the inputs stay", async () => {
    await open();
    await part("editor-title").setValue("Meins");
    const theirs = { ...DETAILS, revision: 11, title: "Ihres" };
    const api = mockApi(routes({
      "PATCH /api/v1/integrations/calc": refused(409, "stale_revision"),
      "GET /api/v1/integrations/calc": reply(200, theirs),
    }));
    await save();
    expect(part("editor-failure").text()).toContain("nichts überschrieben");
    expect(part("editor-title").element).toHaveProperty("value", "Meins");
    await save();
    expect(patches(api)).toHaveLength(1);
    await click("editor-reload");
    expect(part("editor-title").element).toHaveProperty("value", "Ihres");
    expect(has("editor-failure")).toBe(false);
  });

  it("a lost answer of a change is not taken for a change by someone else", async () => {
    const { editor } = await open();
    await part("editor-title").setValue("Meins");
    mockApi(routes({
      "PATCH /api/v1/integrations/calc": refused(409, "stale_revision"),
      "GET /api/v1/integrations/calc": reply(200, { ...DETAILS, revision: 11, title: "Meins" }),
    }));
    await save();
    expect(part("editor-saved").text()).toContain("Gespeichert");
    expect(editor.dirty).toBe(false);
  });

  it("says that a right is missing", async () => {
    await open("/geraete/berechnet/calc", { "PATCH /api/v1/integrations/calc": refused(403, "forbidden") });
    await part("editor-title").setValue("Neu");
    await save();
    expect(part("editor-failure").text()).toContain("Berechtigung");
  });

  it("offers the restart when the platform asks for one", async () => {
    await open("/geraete/berechnet/calc", { "PATCH /api/v1/integrations/calc": reply(200, { ...SAVED, restart_required: true }) });
    await part("editor-title").setValue("Neu");
    await save();
    expect(has("editor-restart")).toBe(true);
  });
});

describe("a save that the platform could not finish", () => {
  const failed = (rolledBack: boolean) => refused(502, "start_failed", { rolled_back: rolledBack });
  const patches = (api: ReturnType<typeof mockApi>) => calls(api, "PATCH /api/v1/integrations/calc");

  it("a new device whose start was taken back can be saved again", async () => {
    const posts: SentIntegration[] = [];
    let active = 2;
    let made = "";
    let firstKey = "";
    const server: Routes = {
      "GET /api/v1/config/master": () => reply(200, { ...masterDoc(), revision: active }),
      // the platform knows the entities of the start it took back
      "GET /api/v1/entities": () =>
        reply(200, {
          items: firstKey ? [...ENTITIES, entity(`computed:${made}:${firstKey}`, "computed:made", firstKey, "G")] : ENTITIES,
        }),
      "POST /api/v1/integrations": (init) => {
        const body = JSON.parse(String(init.body));
        posts.push(body);
        if (body.base_revision !== active) return refused(409, "stale_revision");
        active += 2; // added, and then kept or undone as another version
        return posts.length === 1 ? failed(true) : reply(201, { ...SAVED, revision: active });
      },
    };
    const { editor } = await open("/geraete/berechnet/neu", server);
    made = editor.instance;
    await fillNew();
    firstKey = defined(cards()[0]);
    mockApi(routes({ ...server, [`GET /api/v1/integrations/${made}`]: refused(404, "not_found") }));
    await save();
    await useDevices().loadAll();
    await flushPromises();
    expect(cards()[0]).not.toBe(firstKey);
    expect(editor.locked(defined(cards()[0]))).toBe(false);
    await save();
    expect(posts.map((p) => p.base_revision)).toEqual([2, 4]);
    expect(editor.isNew).toBe(false);
  });

  it("the next save after a change that was taken back is not refused as changed elsewhere", async () => {
    await open();
    await part("editor-title").setValue("Neu");
    let tries = 0;
    const api = mockApi(routes({
      "PATCH /api/v1/integrations/calc": () => (tries++ === 0 ? failed(true) : reply(200, SAVED)),
      "GET /api/v1/integrations/calc": reply(200, { ...DETAILS, revision: 9 }),
    }));
    await save();
    expect(part("editor-failure").text()).toContain("zurückgenommen");
    await save();
    expect(patches(api).map((p) => readPath(p, "base_revision"))).toEqual([7, 9]);
  });

  it("a new device that stays although its start failed is not added again", async () => {
    const { editor } = await open("/geraete/berechnet/neu");
    const made = editor.instance;
    await fillNew();
    const key = defined(cards()[0]);
    const api = mockApi(routes({
      "POST /api/v1/integrations": failed(false),
      [`GET /api/v1/integrations/${made}`]: () =>
        reply(200, { ...DETAILS, id: made, revision: 3, title: "PV Summe", entities: {}, settings: { values: editor.settings() } }),
    }));
    await save();
    expect(editor.isNew).toBe(false);
    expect(cards()).toEqual([key]);
    expect(has("editor-restart")).toBe(true);
    expect(part("editor-failure").text()).toContain("Neustart");
    expect(part("editor-failure").text()).not.toContain("zurückgenommen, aber");
    expect(has("editor-saved")).toBe(false);
    await save();
    expect(calls(api, "POST /api/v1/integrations")).toHaveLength(1);
  });

  it("a change that stays although its start failed keeps its keys", async () => {
    const { editor } = await open();
    editor.addValue();
    await flushPromises();
    const added = defined(cards()[2]);
    await fill(added, "Neu");
    const api = mockApi(routes({
      "PATCH /api/v1/integrations/calc": failed(false),
      "GET /api/v1/integrations/calc": () =>
        reply(200, { ...DETAILS, revision: 8, settings: { values: editor.settings() } }),
    }));
    await save();
    expect(cards()[2]).toBe(added);
    expect(editor.dirty).toBe(false);
    expect(has("editor-restart")).toBe(true);
    expect(part("editor-failure").text()).toContain("gespeichert");
    await save();
    expect(patches(api)).toHaveLength(1);
  });

  it("a change that was undone but not restarted offers the restart and uses new keys", async () => {
    const { editor } = await open();
    editor.addValue();
    await flushPromises();
    const added = defined(cards()[2]);
    await fill(added, "Neu");
    mockApi(routes({
      "PATCH /api/v1/integrations/calc": failed(false),
      "GET /api/v1/integrations/calc": reply(200, { ...DETAILS, revision: 9 }),
    }));
    await save();
    expect(cards()[2]).not.toBe(added);
    expect(has("editor-restart")).toBe(true);
    expect(part("editor-failure").text()).toContain("zurückgenommen");
    const later = mockApi(routes({ "PATCH /api/v1/integrations/calc": reply(200, SAVED) }));
    await save();
    expect(readPath(nth(patches(later), 0), "base_revision")).toBe(9);
  });
});

describe("what is changed while a save runs", () => {
  /** A PATCH that answers when the test says so. */
  async function saving() {
    let answer!: () => void;
    const held = new Promise<Response>((resolve) => (answer = () => resolve(reply(200, SAVED))));
    const opened = await open("/geraete/berechnet/calc", { "PATCH /api/v1/integrations/calc": () => held });
    await part("editor-title").setValue("Neu");
    await save();
    return {
      ...opened,
      async finish() {
        mockApi(routes({ "GET /api/v1/integrations/calc": reply(200, { ...DETAILS, revision: 8, title: "Neu" }) }));
        answer();
        await flushPromises();
      },
    };
  }

  it("keeps a role chosen meanwhile as a change", async () => {
    const { editor, finish } = await saving();
    editor.setRoles({ ...editor.roles, old: "pv_production" });
    await finish();
    expect(editor.roles.old).toBe("pv_production");
    expect(editor.dirty).toBe(true);
    expect(has("editor-saved")).toBe(false);
  });

  it("keeps a display choice made meanwhile as a change", async () => {
    const { editor, finish } = await saving();
    editor.selectionEdit = ["gone", "old"];
    await finish();
    expect(editor.selection).toEqual(["gone", "old"]);
    expect(editor.dirty).toBe(true);
  });

  it("does not say saved while something typed meanwhile is open", async () => {
    const { editor, finish } = await saving();
    await part("editor-title").setValue("Noch neuer");
    await finish();
    expect(editor.dirty).toBe(true);
    expect(has("editor-saved")).toBe(false);
  });

  it("says saved if nothing is open", async () => {
    const { editor, finish } = await saving();
    await finish();
    expect(editor.dirty).toBe(false);
    expect(has("editor-saved")).toBe(true);
  });
});

describe("removed values and removed rows", () => {
  const openCard = (key: string) => part(`card-${key}`).get("[data-test=card-head]").trigger("click");
  const shownAs = (source: string) =>
    reply(200, { items: [WR, { ...CALC, display: { points: ["old"], source, available: ["old", "gone"] } }] });

  it("goes back to the usual display if nothing is left of the stored choice", async () => {
    const { api } = await open("/geraete/berechnet/calc", {
      "GET /api/v1/devices": shownAs("config"),
      "GET /api/v1/integrations/calc": reply(200, { ...DETAILS, display: { calc: ["old"] } }),
      "PATCH /api/v1/integrations/calc": reply(200, SAVED),
    });
    await openCard("old");
    await inCard("old", "value-remove").trigger("click");
    await part("confirm-ok").trigger("click");
    await save();
    expect(readPath(nth(calls(api, "PATCH /api/v1/integrations/calc"), 0), "changes")).toEqual({
      settings: { values: [VALUES[1]] },
      display: { calc: null },
    });
  });

  it("leaves a display alone that nobody chose", async () => {
    const { api } = await open("/geraete/berechnet/calc", {
      "GET /api/v1/devices": shownAs("plugin"),
      "PATCH /api/v1/integrations/calc": reply(200, SAVED),
    });
    await openCard("old");
    await inCard("old", "value-remove").trigger("click");
    await part("confirm-ok").trigger("click");
    await save();
    expect(readPath(nth(calls(api, "PATCH /api/v1/integrations/calc"), 0), "changes")).toEqual({ settings: { values: [VALUES[1]] } });
  });

  it("does not move what was said about a row to the next one", async () => {
    const inputs = ["a", "b", "c"].map((name) => ({ name, source: "m:wr:p" }));
    await open("/geraete/berechnet/calc", {
      "GET /api/v1/integrations/calc": reply(200, { ...DETAILS, settings: { values: [stored("old", "Alt", { inputs })] } }),
      "POST /api/v1/setup/check": () =>
        reply(200, {
          revision: 7, uids: {}, previews: {},
          findings: [{ severity: "error", code: "x", index: 0, field: "inputs", input: 1, params: {}, message: "Zu b.", hint: "" }],
        }),
    });
    await openCard("old");
    await flushPromises();
    expect(inCard("old", "findings-input-1").text()).toContain("Zu b.");
    mockApi(routes({ "POST /api/v1/setup/check": refused(503, "not_available") }));
    await inCard("old", "input-remove-0").trigger("click");
    await click("editor-refresh");
    expect(has("findings-input-1")).toBe(false);
  });
});

describe("leaving the page", () => {
  const unload = () => {
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  };

  it("asks only with changes", async () => {
    await open();
    await router.push("/geraete");
    expect(confirm).not.toHaveBeenCalled();
    await router.push("/geraete/berechnet/calc");
    await flushPromises();
    await part("editor-title").setValue("Neu");
    await router.push("/geraete");
    expect(router.currentRoute.value.path).toBe("/geraete/berechnet/calc");
    expect(part("confirm-dialog").classes()).not.toContain("danger-question");
    await part("confirm-cancel").trigger("click");
    await router.push("/geraete");
    expect(router.currentRoute.value.path).toBe("/geraete/berechnet/calc");
    await part("confirm-ok").trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.path).toBe("/geraete");
    expect(confirm).not.toHaveBeenCalled();
  });

  it("does not ask after a successful save", async () => {
    await open("/geraete/berechnet/calc", { "PATCH /api/v1/integrations/calc": reply(200, SAVED) });
    await part("editor-title").setValue("Neu");
    mockApi(routes({
      "PATCH /api/v1/integrations/calc": reply(200, SAVED),
      "GET /api/v1/integrations/calc": reply(200, { ...DETAILS, revision: 8, title: "Neu" }),
    }));
    await save();
    await router.push("/geraete");
    expect(confirm).not.toHaveBeenCalled();
  });

  it("holds a reload of the browser only with changes, and not once the page is gone", async () => {
    await open();
    expect(unload()).toBe(false);
    await part("editor-title").setValue("Neu");
    expect(unload()).toBe(true);
    defined(wrapper).unmount();
    wrapper = null;
    expect(unload()).toBe(false);
  });

  /** The session ends: the shell goes to the login page, without a question. */
  async function expire() {
    useSession().expire();
    await router.push("/anmelden");
    defined(wrapper).unmount();
    wrapper = null;
    await flushPromises();
  }

  it("keeps the draft through an expired session", async () => {
    await open();
    await part("editor-title").setValue("Halb fertig");
    await expire();
    expect(confirm).not.toHaveBeenCalled();
    await open("/geraete/berechnet/calc", {}, true);
    expect(part("editor-title").element).toHaveProperty("value", "Halb fertig");
    expect(part("editor-restored").text()).not.toBe("");
  });

  it("keeps the draft of a new device with its id", async () => {
    const { editor } = await open("/geraete/berechnet/neu");
    const made = editor.instance;
    await part("editor-title").setValue("Entwurf");
    await expire();
    const again = await open("/geraete/berechnet/neu", {}, true);
    expect(again.editor.instance).toBe(made);
    expect(part("editor-title").element).toHaveProperty("value", "Entwurf");
  });

  it("forgets a draft that was left on purpose", async () => {
    await open();
    await part("editor-title").setValue("Verworfen");
    await router.push("/geraete");
    defined(wrapper).unmount();
    wrapper = null;
    await open("/geraete/berechnet/calc", {}, true);
    expect(part("editor-title").element).toHaveProperty("value", "Meine Werte");
  });

  it("never shows a kept draft in another device", async () => {
    await open();
    await part("editor-title").setValue("Gerät A");
    await expire();
    await open("/geraete/berechnet/neu", {}, true);
    expect(part("editor-title").element).toHaveProperty("value", "");
    defined(wrapper).unmount();
    wrapper = null;
    await open("/geraete/berechnet/calc", {}, true);
    expect(part("editor-title").element).toHaveProperty("value", "Meine Werte");
  });
});

describe("the editor uses framed groups", () => {
  it("the name and the values are fieldsets", async () => {
    await open("/geraete/berechnet/neu");
    const device = part("editor-group-device");
    expect(device.element.tagName).toBe("FIELDSET");
    expect(device.find("[data-test=editor-title]").exists()).toBe(true);
    const values = part("editor-group-values");
    expect(values.element.tagName).toBe("FIELDSET");
    expect(values.find("[data-test=editor-add]").exists()).toBe(true);
  });
});

describe("a computed device in the device list", () => {
  async function list(extra: Routes = {}) {
    const api = mockApi(routes(extra));
    pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    router = createAppRouter(createMemoryHistory());
    await router.push("/geraete");
    await router.isReady();
    wrapper = mount(DevicesView, { attachTo: document.body, global: { plugins: [pinia, router] } });
    await flushPromises();
    return api;
  }

  it("has the same buttons as every other device", async () => {
    await list();
    const all = part("all-values-computed:calc");
    const labels = [...defined(all.element.parentElement).querySelectorAll(":scope > button")].map((b) => b.textContent?.trim());
    expect(labels).toEqual(["Gerät bearbeiten", "Werte bearbeiten", "Alle Werte", "Entfernen"]);
  });

  it("\u201eWerte bearbeiten\u201c is the common table, with own names, and sends a role alone", async () => {
    const api = await list({
      "PATCH /api/v1/integrations/calc": reply(200, SAVED),
    });
    await click("values-edit-computed:calc");
    expect(part("values-table").find("[data-test='edit-name-sensor.old']").exists()).toBe(true);
    await part("edit-role-gone").setValue("pv_production");
    await click("save-edit");
    expect(calls(api, "PATCH /api/v1/integrations/calc")).toEqual([
      { base_revision: 7, changes: { entities: { ...DETAILS.entities, gone: { role: "pv_production" } } } },
    ]);
  });

  it("asks before a changed formula goes, then switches to \u201eWerte bearbeiten\u201c", async () => {
    await list();
    await click("edit-computed:calc");
    await part("editor-title").setValue("Andere Werte");
    await click("values-edit-computed:calc");
    expect(part("discard-question").text()).toContain("Ungespeicherte Änderungen verwerfen?");
    expect(has("computed-editor")).toBe(true);
    await click("discard-yes");
    expect(has("computed-editor")).toBe(false);
    expect(has("values-table")).toBe(true);
    expect(useComputedEditor().dirty).toBe(false);
  });

  it("closes the box after saving and loads the list again", async () => {
    const api = await list({ "PATCH /api/v1/integrations/calc": reply(200, SAVED) });
    await click("edit-computed:calc");
    await part("editor-title").setValue("Andere Werte");
    await click("editor-save");
    await vi.waitFor(() => expect(has("computed-editor")).toBe(false));
    expect(calls(api, "PATCH /api/v1/integrations/calc")).toHaveLength(1);
    expect(api.calls.filter((c) => c.key === "GET /api/v1/devices").length).toBeGreaterThan(1);
  });
});

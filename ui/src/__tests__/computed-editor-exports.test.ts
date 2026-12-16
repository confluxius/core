import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useComputedEditor } from "../stores/computedEditor";
import { useDevices } from "../stores/devices";
import { useSession } from "../stores/session";
import { language } from "../text";
import ComputedEditorView from "../views/ComputedEditorView.vue";
import { masterDoc, mockApi, nth, reply, START, defined, instance, readPath, type Routes } from "./helpers";

const DETAILS_PATH = "GET /api/v1/integrations/calc";
const PATCH = "PATCH /api/v1/integrations/calc";
const ADD = "POST /api/v1/integrations";
const refused = (status: number, code: string, extra: Record<string, unknown> = {}) =>
  reply(status, { error: { code, params: {}, message: code }, issues: [], rolled_back: false, ...extra });
const lost = () => {
  throw new TypeError("Failed to fetch");
};

/** What the platform holds; the tests change it as a save or another window would. */
const platform: { revision: number; title: string; choices: Record<string, string>; exportsRevision: number | null } = {
  revision: 7,
  title: "Meine Werte",
  /** The choice for the computed device, by target. */
  choices: {},
  exportsRevision: null,
};
const details = () =>
  reply(200, {
    id: "calc", revision: platform.revision, plugin: "computed", title: platform.title, address: null,
    entities: {},
    settings: { values: [{ key: "old", name: "Alt", measurement_class: "power", unit: "W", value_behavior: "measurement", formula: "a", inputs: [{ name: "a", source: "m:wr:p" }] }] },
  });
const exportsReply = () =>
  reply(200, {
    revision: platform.exportsRevision ?? platform.revision,
    items: ["keller", "ha"].map((id) => ({
      id, plugin: "mqtt_export", title: id === "keller" ? "MQTT im Keller" : "HA", editable: true,
      selection: {
        new_devices: true,
        devices: platform.choices[id] ? { "computed:calc": platform.choices[id] } : {},
      },
      file_filter: false, state: "running", counters: {}, connection: null,
    })),
  });
const done = (change: () => void = () => undefined) => () => {
  change();
  platform.revision += 1;
  return reply(200, { ok: true, state: "running", revision: platform.revision, restart_required: false });
};

const WR = { uid: "m:wr", integration: "meter", device_key: "wr", name: "WR1", manufacturer: "", model: "", instance: "wr", display: null };
const CALC = { uid: "computed:calc", integration: "computed", device_key: "calc", name: "Meine Werte", manufacturer: "", model: "", instance: "calc", display: null };
const entity = (uid: string, device_uid: string, point: string) => ({
  uid, entity_id: `sensor.${point}`, device_uid, point, name_text: point, entity_type: "sensor", unit: "W",
  measurement_class: "power", role: "none", orphaned: false,
});
const checked = (init: RequestInit) => {
  const body = JSON.parse(String(init.body));
  const previews = Object.fromEntries(
    body.settings.values.map((v: { key: string }) => [v.key, { value: "5", incomplete: false, reason: null }]),
  );
  return reply(200, { revision: 99, uids: {}, findings: [], previews });
};

let wrapper: VueWrapper | null = null;

async function open(routes: Routes = {}, path = "/geraete/berechnet/calc") {
  const api = mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/devices": reply(200, { items: [WR, CALC] }),
    "GET /api/v1/entities": reply(200, { items: [entity("m:wr:p", "m:wr", "p"), entity("computed:calc:old", "computed:calc", "old")] }),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, {
      items: [
        { id: "wr", plugin: "meter", state: "running", editable: true },
        { id: "calc", plugin: "computed", state: "running", editable: true },
      ],
    }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/setup/catalog": reply(200, {
      measurement_classes: [{ key: "power", units: ["W"], counter: false }], units: ["W"],
    }),
    "POST /api/v1/setup/check": checked,
    [DETAILS_PATH]: details,
    "GET /api/v1/exports": exportsReply,
    ...routes,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push(path);
  await router.isReady();
  wrapper = mount(ComputedEditorView, { attachTo: document.body, global: { plugins: [pinia, router] } });
  await flushPromises();
  return { api, router, editor: useComputedEditor() };
}

const part = (name: string) => defined(wrapper).get(`[data-test='${name}']`);
const has = (name: string) => defined(wrapper).find(`[data-test='${name}']`).exists();
const save = async () => {
  await part("editor-save").trigger("click");
  await flushPromises();
};
const choose = async (id: string, value: string) => {
  await part(`choice-${id}`).setValue(value);
  await flushPromises();
};
const shown = (id: string) => instance(part(`choice-${id}`).element, HTMLSelectElement).value;
const calls = (api: ReturnType<typeof mockApi>, key: string) => api.calls.filter((c) => c.key === key).map((c) => c.body);
const KELLER_NONE = { keller: { devices: { "computed:calc": "none" } } };

let confirm: ReturnType<typeof vi.fn>;
beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
  Object.assign(platform, { revision: 7, title: "Meine Werte", choices: {}, exportsRevision: null });
  confirm = vi.fn(() => true);
  vi.stubGlobal("confirm", confirm);
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  useDevices().stop();
  vi.unstubAllGlobals();
});

describe("send the data of computed values", () => {
  it("a new device has no choice before its first save, and the save sends none", async () => {
    const { api } = await open({ [ADD]: done() }, "/geraete/berechnet/neu");
    expect(has("send-later")).toBe(true);
    expect(part("send-later").text()).toContain("nach dem ersten Speichern");
    expect(has("send-to")).toBe(false);
    expect(calls(api, "GET /api/v1/exports")).toHaveLength(0);
  });

  it("a choice alone is a change and goes alone", async () => {
    const { api, editor } = await open({ [PATCH]: done(() => (platform.choices.keller = "none")) });
    expect(editor.dirty).toBe(false);
    await choose("keller", "none");
    expect(editor.dirty).toBe(true);
    await save();
    expect(calls(api, PATCH)).toEqual([{ base_revision: 7, changes: { exports: KELLER_NONE } }]);
    expect(has("editor-saved")).toBe(true);
    expect(shown("keller")).toBe("none");
    expect(editor.dirty).toBe(false);
  });

  it("values and a choice go in one call", async () => {
    const { api } = await open({ [PATCH]: done() });
    await choose("keller", "none");
    await part("editor-title").setValue("Anders");
    await save();
    const sent = nth(calls(api, PATCH), 0);
    expect(readPath(sent, "changes", "exports")).toEqual(KELLER_NONE);
    expect(readPath(sent, "changes", "title")).toBe("Anders");
    expect(readPath(sent, "changes", "settings")).toBeDefined();
  });

  it("a lost answer to a choice alone is not saved without the choice", async () => {
    const answers = [lost, done(() => (platform.choices.keller = "none"))];
    const { api, editor } = await open({ [PATCH]: () => defined(answers.shift())() });
    await choose("keller", "none");
    await save();
    expect(has("editor-saved")).toBe(false);
    expect(has("editor-failure")).toBe(true);
    expect(shown("keller")).toBe("none");
    expect(editor.dirty).toBe(true);
    await save();
    expect(calls(api, PATCH)[1]).toEqual({ base_revision: 7, changes: { exports: KELLER_NONE } });
    expect(has("editor-saved")).toBe(true);
  });

  it("a lost answer to a choice the platform has counts as saved", async () => {
    const { editor } = await open({
      [PATCH]: () => {
        platform.choices.keller = "none";
        platform.revision = 8;
        return lost();
      },
    });
    await choose("keller", "none");
    await save();
    expect(has("editor-saved")).toBe(true);
    expect(has("editor-failure")).toBe(false);
    expect(editor.dirty).toBe(false);
  });

  it("a lost answer with unreadable targets keeps the draft and says so", async () => {
    let down = false;
    const { editor } = await open({
      "GET /api/v1/exports": () => (down ? lost() : exportsReply()),
      [PATCH]: () => {
        down = true;
        return lost();
      },
    });
    await choose("keller", "none");
    await save();
    expect(has("editor-saved")).toBe(false);
    expect(has("editor-failure")).toBe(true);
    expect(editor.dirty).toBe(true);
  });

  it("after a change elsewhere shows the new state of other targets and keeps the pick", async () => {
    const answers = [
      () => {
        platform.revision = 9;
        platform.choices.ha = "none";
        return refused(409, "stale_revision");
      },
      done(),
    ];
    const { api } = await open({ [PATCH]: () => defined(answers.shift())() });
    await choose("keller", "none");
    await save();
    expect(shown("keller")).toBe("none");
    expect(shown("ha")).toBe("none");
    await save();
    expect(calls(api, PATCH)[1]).toEqual({ base_revision: 9, changes: { exports: KELLER_NONE } });
  });

  it("a change that was taken back keeps the pick", async () => {
    const { editor } = await open({
      [PATCH]: () => {
        platform.revision = 9;
        return refused(502, "start_failed", { rolled_back: true });
      },
    });
    await choose("keller", "none");
    await part("editor-title").setValue("Anders");
    await save();
    expect(shown("keller")).toBe("none");
    expect(editor.dirty).toBe(true);
    expect(has("editor-saved")).toBe(false);
  });

  it("targets of another version are not offered and never saved", async () => {
    platform.exportsRevision = 3;
    const { api } = await open({ [PATCH]: done() });
    expect(has("send-to")).toBe(false);
    expect(part("send-unavailable").text()).toContain("gerade nicht verfügbar");
    await part("editor-title").setValue("Anders");
    await save();
    expect(readPath(nth(calls(api, PATCH), 0), "changes")).not.toHaveProperty("exports");
  });

  it("an open pick is not left out silently when the targets stop matching", async () => {
    const { api, editor } = await open({
      [PATCH]: () => {
        platform.revision = 9;
        platform.exportsRevision = 3;
        return refused(409, "stale_revision");
      },
    });
    await choose("keller", "none");
    await save();
    expect(has("send-unavailable")).toBe(true);
    expect(editor.dirty).toBe(true);
    await save();
    expect(calls(api, PATCH)).toHaveLength(1);
    expect(part("editor-failure").text()).toContain("Daten senden an");
    platform.exportsRevision = null; // they match again: the next save takes the pick along
    await save();
    expect(readPath(nth(calls(api, PATCH), 1), "changes", "exports")).toEqual(KELLER_NONE);
  });

  it("says a device that is gone in readable words", async () => {
    await open({
      [PATCH]: reply(422, {
        error: { code: "invalid_parameter", params: { name: "targets.keller.devices" }, message: "x" },
        issues: [], rolled_back: false,
      }),
    });
    await choose("keller", "none");
    await save();
    expect(part("editor-failure").text()).toContain("gibt es nicht mehr");
  });

  it("leaving with only a changed choice asks, and loading again drops it", async () => {
    const { router, editor } = await open();
    await choose("keller", "none");
    await router.push("/geraete");
    expect(defined(wrapper).find("[data-test=confirm-dialog]").exists()).toBe(true);
    expect(confirm).not.toHaveBeenCalled();
    expect(router.currentRoute.value.name).toBe("computed-edit");
    await editor.reload();
    await flushPromises();
    expect(shown("keller")).toBe("all");
    expect(editor.dirty).toBe(false);
  });
});

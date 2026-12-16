import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { createMemoryHistory, RouterView, type Router } from "vue-router";
import type { ExportTarget } from "../api/types";
import { createAppRouter } from "../router";
import { useDevices } from "../stores/devices";
import { useExports } from "../stores/exports";
import { useSession } from "../stores/session";
import { language } from "../text";
import ExportTargetView from "../views/ExportTargetView.vue";
import { delivery, exportTarget, exportWorld } from "./exportHelpers";
import { control, defined, instance, mockApi, reply, type Routes } from "./helpers";

const SAVE = "PUT /api/v1/exports/selection";
const REMOVE = "DELETE /api/v1/integrations/keller";
const refused = (status: number, code: string, params: Record<string, unknown> = {}) =>
  reply(status, { error: { code, params, message: "FROM THE API" } });

/** What the platform holds; a test changes it as another window or a save would. */
const items: ExportTarget[] = [exportTarget()];
const platform = { revision: 7, items };
const stored = (extra: Partial<ExportTarget>) => {
  platform.revision += 1;
  platform.items = [exportTarget({ ...platform.items[0], ...extra })];
};

let mounted: VueWrapper | null = null;
let router: Router;

let asViewer = false;

async function open(routes: Routes = {}, id = "keller") {
  const api = mockApi({
    ...exportWorld(),
    "GET /api/v1/exports": () => reply(200, { revision: platform.revision, items: platform.items }),
    ...routes,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  if (asViewer) useSession().role = "viewer";
  router = createAppRouter(createMemoryHistory());
  await router.push(`/exporte/ziel/${id}`);
  await router.isReady();
  // only the page of the target is real: the routes around it are not what these tests are about
  const Host = defineComponent({
    render: () => h(RouterView, null, {
      default: () => (router.currentRoute.value.name === "export-target" ? h(ExportTargetView) : h("p", "anderswo")),
    }),
  });
  // attached: the focus can only be on something that is in the document
  mounted = mount(Host, { attachTo: document.body, global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper: mounted, api };
}

type Wrapper = VueWrapper;
const find = (w: Wrapper, name: string) => w.find(`[data-test='${name}']`);
const get = (w: Wrapper, name: string) => w.get(`[data-test='${name}']`);
const choose = (w: Wrapper, uid: string, value: string) => get(w, `choice-${uid}`).setValue(value);
const shown = (w: Wrapper, uid: string) => instance(get(w, `choice-${uid}`).element, HTMLSelectElement).value;
const disabled = (w: Wrapper, name: string) => control(get(w, name).element).disabled;
const sent = (api: ReturnType<typeof mockApi>, key: string) => api.calls.filter((c) => c.key === key).map((c) => c.body);
/** The pages of the routes are loaded on the way to them. */
const settle = async () => {
  await flushPromises();
  await vi.dynamicImportSettled();
  await flushPromises();
};
const click = async (w: Wrapper, name: string) => {
  await get(w, name).trigger("click");
  await settle();
};
const poll = async () => {
  await useExports().load();
  await flushPromises();
};
const saved = (change: () => void) => () => {
  change();
  return reply(200, { ok: true, revision: platform.revision, restart_required: false });
};

beforeEach(() => {
  asViewer = false;
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
  platform.revision = 7;
  platform.items = [exportTarget()];
});
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  useDevices().stop();
  useExports().stopPolling();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("the page of a target", () => {
  it("shows the state, the broker and the counters", async () => {
    stored({ title: "MQTT im Keller", counters: { sent: 4210, pending: 2 } });
    const { wrapper } = await open();
    const head = get(wrapper, "target-head").text();
    expect(head).toContain("MQTT im Keller");
    expect(head).toContain("MQTT-Export");
    expect(head).toContain("verbunden");
    expect(head).toContain("192.168.1.10");
    const counters = get(wrapper, "target-counters").text().replaceAll(/\s+/g, " ");
    expect(counters).toContain("gesendet 4.210");
    expect(counters).toContain("wartend 2");
    expect(counters).toContain("verworfen 0");
    expect(counters).toContain("Sendefehler 0");
  });

  it("a running target without its broker is not connected, and without counters has no row of them", async () => {
    stored({ connection: { peer: "192.168.1.10", connected: false } });
    const { wrapper } = await open();
    expect(get(wrapper, "target-head").text()).toContain("nicht verbunden");
    expect(find(wrapper, "target-counters").exists()).toBe(false);
  });

  const history = (extra: Partial<ExportTarget> = {}) =>
    stored({ plugin: "influxdb_export", connection: null, delivery: delivery(), ...extra });
  const text = (w: Wrapper, name: string) => get(w, name).text().replaceAll(/\s+/g, " ");

  it("shows for a history target what was sent last, how far behind it is and the three counters", async () => {
    history({
      delivery: delivery({ last_success: "2026-11-25T08:15:00+00:00", backlog_age_seconds: 10800 }),
      counters: { sent: 4210, refused: 2, send_errors: 0 },
    });
    const { wrapper } = await open();
    expect(text(wrapper, "target-head")).toContain("verbunden");
    expect(text(wrapper, "target-head")).not.toContain("nicht verbunden");
    expect(text(wrapper, "target-head")).toContain("192.168.1.20:8086");
    expect(text(wrapper, "delivery-backlog")).toContain("3 Stunden zurück");
    expect(text(wrapper, "delivery-last")).toContain("2026");
    const counters = text(wrapper, "target-counters");
    for (const part of ["gesendet 4.210", "abgelehnt 2", "Sendefehler 0"]) expect(counters).toContain(part);
    expect(wrapper.text()).toContain("Die Zähler beginnen nach jedem Neustart bei null.");
    expect(wrapper.text()).toContain("Gesendet wird nur, was die Historie speichert.");
    for (const absent of ["wartend", "verworfen", "nicht verbunden"]) expect(wrapper.text()).not.toContain(absent);
    expect(find(wrapper, "delivery-help").exists()).toBe(false);
  });

  it("says that nothing has been sent since the start while it runs without a success", async () => {
    history({ delivery: delivery({ state: "starting" }) });
    const { wrapper } = await open();
    expect(text(wrapper, "delivery-last")).toContain("seit dem letzten Start noch nichts");
    expect(find(wrapper, "delivery-backlog").exists()).toBe(false);
    expect(text(wrapper, "delivery-help")).toContain("Noch wurde nichts gesendet.");
  });

  it("a waiting history target claims nothing", async () => {
    history({ state: null, delivery: delivery({ state: null, peer: "" }) });
    const { wrapper } = await open();
    for (const name of ["delivery-last", "delivery-backlog", "delivery-help", "target-counters"]) {
      expect(find(wrapper, name).exists()).toBe(false);
    }
    expect(find(wrapper, "delivery-recorded-only").exists()).toBe(true);
    expect(wrapper.text()).not.toContain("aktuell");
    expect(wrapper.text()).not.toContain("verbunden");
    expect(get(wrapper, "target-head").get(".dot").classes()).toContain("idle");
  });

  it("names the gap and the values the history never stores", async () => {
    history({
      delivery: delivery({
        gap: ["2026-11-20T10:00:00+00:00", "2026-11-21T11:00:00+00:00"],
        never_recorded: [{ uid: "m:a:p", name: "Strom Leistung" }, { uid: "m:b:p", name: "Dach Leistung" }],
        never_recorded_total: 53,
      }),
    });
    const { wrapper } = await open();
    expect(text(wrapper, "delivery-gap")).toContain("fehlt möglicherweise etwas");
    expect(text(wrapper, "delivery-gap")).toContain("20.11.2026");
    expect(text(wrapper, "delivery-gap")).toContain("21.11.2026");
    const never = text(wrapper, "delivery-never");
    for (const part of ["Strom Leistung", "Dach Leistung", "… und 51 weitere"]) expect(never).toContain(part);
  });

  it("explains the state and shows its code", async () => {
    history({ delivery: delivery({ state: "login_refused", cause: "http_401" }) });
    const { wrapper } = await open();
    expect(text(wrapper, "delivery-help")).toContain("Version");
    expect(text(wrapper, "delivery-help")).toContain("http_401");
  });

  it("speaks of access data when those of a history target cannot be removed", async () => {
    history();
    const { wrapper } = await open({
      [REMOVE]: () => reply(503, { error: { code: "secret_store_unavailable", params: {}, message: "FROM THE API" } }),
    });
    await click(wrapper, "remove-target");
    await click(wrapper, "confirm-remove");
    expect(wrapper.text()).toContain("lassen sich die Zugangsdaten jetzt nicht entfernen");
    expect(wrapper.text()).not.toContain("das Passwort");
  });

  it("says before removing that the position is lost, where that is so", async () => {
    history();
    const { wrapper } = await open();
    await click(wrapper, "remove-target");
    expect(text(wrapper, "remove-confirm")).toContain("Wie weit schon gesendet war, geht verloren.");
    expect(text(wrapper, "remove-confirm")).toContain("Beim Empfänger bleibt, was dort gespeichert ist.");
    expect(text(wrapper, "remove-confirm")).not.toContain("das Passwort");
    for (const state of ["history_off", null]) {
      history({ delivery: delivery({ state }) });
      await poll();
      expect(text(wrapper, "remove-confirm")).not.toContain("geht verloren");
    }
  });

  it("saves only what differs, and nothing without a change", async () => {
    const { wrapper, api } = await open({
      [SAVE]: saved(() => stored({ selection: { new_devices: true, devices: { "m:a": "none" } } })),
    });
    expect(disabled(wrapper, "save-selection")).toBe(true);
    await choose(wrapper, "m:a", "none");
    await click(wrapper, "save-selection");
    expect(sent(api, SAVE)).toEqual([{ base_revision: 7, targets: { keller: { devices: { "m:a": "none" } } } }]);
    expect(find(wrapper, "target-saved").exists()).toBe(true);
    expect(disabled(wrapper, "save-selection")).toBe(true);
    // a later change of somebody else is not taken for an open input
    stored({ selection: { new_devices: true, devices: { "m:a": "all" } } });
    await poll();
    expect(shown(wrapper, "m:a")).toBe("all");
    expect(disabled(wrapper, "save-selection")).toBe(true);
  });

  it("the switch moves no device without an entry", async () => {
    const { wrapper, api } = await open({ [SAVE]: saved(() => stored({ selection: { new_devices: false } })) });
    await get(wrapper, "new-devices").setValue(false);
    expect(shown(wrapper, "m:a")).toBe("all");
    await click(wrapper, "save-selection");
    expect(sent(api, SAVE)).toEqual([{ base_revision: 7, targets: { keller: { new_devices: false } } }]);
  });

  it("reading again never overwrites an input", async () => {
    const { wrapper, api } = await open({ [SAVE]: saved(() => undefined) });
    await choose(wrapper, "m:a", "none");
    stored({ selection: { new_devices: true, devices: { "m:b": ["p"] } } });
    await poll();
    expect(shown(wrapper, "m:a")).toBe("none");
    expect(shown(wrapper, "m:b")).toBe("some");
    await click(wrapper, "save-selection");
    expect(sent(api, SAVE)).toEqual([{ base_revision: 8, targets: { keller: { devices: { "m:a": "none" } } } }]);
  });

  it("an empty list of ticks survives the reading again", async () => {
    stored({ selection: { new_devices: false } });
    const { wrapper } = await open();
    await choose(wrapper, "m:a", "some");
    await poll();
    expect(shown(wrapper, "m:a")).toBe("some");
    await get(wrapper, "point-m:a-e").setValue(true);
    expect(disabled(wrapper, "save-selection")).toBe(false);
  });

  it("after a change elsewhere keeps the inputs and asks to save again", async () => {
    const { wrapper } = await open({
      [SAVE]: () => {
        stored({ selection: { new_devices: true, devices: { "m:b": "none" } } });
        return refused(409, "stale_revision", { active: platform.revision });
      },
    });
    await choose(wrapper, "m:a", "none");
    await click(wrapper, "save-selection");
    const message = get(wrapper, "target-failure").text();
    expect(message).toContain("inzwischen woanders geändert");
    expect(message).toContain("noch einmal");
    expect(shown(wrapper, "m:a")).toBe("none");
    expect(shown(wrapper, "m:b")).toBe("none");
    expect(disabled(wrapper, "save-selection")).toBe(false);
  });

  it("a lost answer counts as saved only if the platform has the choice", async () => {
    const lost = (change: () => void) => () => {
      change();
      throw new TypeError("Failed to fetch");
    };
    const arrived = await open({
      [SAVE]: lost(() => stored({ selection: { new_devices: true, devices: { "m:a": "none" } } })),
    });
    await choose(arrived.wrapper, "m:a", "none");
    await click(arrived.wrapper, "save-selection");
    expect(find(arrived.wrapper, "target-saved").exists()).toBe(true);
    expect(find(arrived.wrapper, "target-failure").exists()).toBe(false);
    arrived.wrapper.unmount();
    platform.items = [exportTarget()];
    const gone = await open({ [SAVE]: lost(() => undefined) });
    await choose(gone.wrapper, "m:a", "none");
    await click(gone.wrapper, "save-selection");
    expect(find(gone.wrapper, "target-saved").exists()).toBe(false);
    expect(get(gone.wrapper, "target-failure").text()).toContain("nicht erreichbar");
    expect(disabled(gone.wrapper, "save-selection")).toBe(false);
  });

  it("a device that is gone meanwhile has a readable message", async () => {
    const { wrapper } = await open({
      [SAVE]: refused(422, "invalid_parameter", { name: "targets.keller.devices" }),
    });
    await choose(wrapper, "m:a", "none");
    await click(wrapper, "save-selection");
    expect(get(wrapper, "target-failure").text()).toContain("gibt es nicht mehr");
  });

  it("a target of the file is only shown", async () => {
    stored({ editable: false, selection: null, file_filter: true });
    const { wrapper } = await open();
    expect(instance(get(wrapper, "choice-m:a").element, HTMLSelectElement).disabled).toBe(true);
    expect(instance(get(wrapper, "new-devices").element, HTMLInputElement).disabled).toBe(true);
    expect(find(wrapper, "save-selection").exists()).toBe(false);
    expect(find(wrapper, "remove-target").exists()).toBe(false);
    expect(wrapper.text()).toContain("steht in der Konfigurationsdatei");
    expect(wrapper.text()).toContain("Die Konfigurationsdatei filtert zusätzlich");
  });

  it("is removed only after the question on the page", async () => {
    const asked = vi.spyOn(window, "confirm");
    const { wrapper, api } = await open({
      [REMOVE]: () => {
        platform.items = [];
        return reply(200, { ok: true, revision: 8, restart_required: false });
      },
    });
    await click(wrapper, "remove-target");
    expect(get(wrapper, "remove-confirm").text()).toContain("Beim Empfänger bleibt, was dort gespeichert ist.");
    expect(sent(api, REMOVE)).toEqual([]);
    await click(wrapper, "confirm-remove");
    expect(sent(api, REMOVE)).toEqual([{ base_revision: 7 }]);
    expect(router.currentRoute.value.path).toBe("/exporte");
    expect(asked).not.toHaveBeenCalled();
  });

  it("a removal that is refused says why and stays", async () => {
    const { wrapper } = await open({ [REMOVE]: refused(409, "stale_revision", { active: 9 }) });
    await click(wrapper, "remove-target");
    await click(wrapper, "confirm-remove");
    expect(get(wrapper, "target-failure").text()).toContain("inzwischen woanders geändert");
    expect(router.currentRoute.value.name).toBe("export-target");
  });

  it("holds the way out while a change is not saved, with a question on the page", async () => {
    const asked = vi.spyOn(window, "confirm");
    const { wrapper } = await open();
    await choose(wrapper, "m:a", "none");
    await router.push("/geraete");
    await flushPromises();
    expect(router.currentRoute.value.name).toBe("export-target");
    expect(find(wrapper, "leave-confirm").exists()).toBe(true);
    await click(wrapper, "leave-stay");
    expect(find(wrapper, "leave-confirm").exists()).toBe(false);
    expect(shown(wrapper, "m:a")).toBe("none");
    await router.push("/geraete");
    await click(wrapper, "leave-discard");
    expect(router.currentRoute.value.path).toBe("/geraete");
    expect(asked).not.toHaveBeenCalled();
  });

  it("holds nothing without a change or without a session", async () => {
    await open();
    await router.push("/geraete");
    expect(router.currentRoute.value.path).toBe("/geraete");
    defined(mounted).unmount();
    const { wrapper } = await open();
    await choose(wrapper, "m:a", "none");
    useSession().token = null;
    await router.push("/anmelden");
    expect(router.currentRoute.value.path).toBe("/anmelden");
  });

  it("holds a reload only while a change is open", async () => {
    const reload = () => {
      const event = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    const { wrapper } = await open();
    expect(reload()).toBe(false);
    await choose(wrapper, "m:a", "none");
    expect(reload()).toBe(true);
    useSession().token = null;
    expect(reload()).toBe(false);
    useSession().token = "tok";
    wrapper.unmount();
    mounted = null;
    expect(reload()).toBe(false);
  });

  it("says that an unknown target does not exist", async () => {
    const { wrapper } = await open({}, "niemand");
    expect(get(wrapper, "target-gone").text()).toContain("Dieses Ziel gibt es nicht (mehr).");
    expect(get(wrapper, "target-gone").find("a[href='/exporte']").exists()).toBe(true);
  });
});

describe("the page of a target: after saving and when asking", () => {
  const focused = () => {
  const active = document.activeElement;
  return active instanceof HTMLElement ? active.dataset.test : undefined;
};

  /** The save arrives, but the targets cannot be read until `up` is called. */
  async function savedUnread() {
    let down = false;
    const result = await open({
      "GET /api/v1/exports": () => {
        if (down) throw new TypeError("Failed to fetch");
        return reply(200, { revision: platform.revision, items: platform.items });
      },
      [SAVE]: saved(() => {
        down = true;
        stored({ selection: { new_devices: true, devices: { "m:a": "none" } } });
      }),
    });
    await choose(result.wrapper, "m:a", "none");
    await click(result.wrapper, "save-selection");
    return { ...result, up: () => (down = false) };
  }

  it("says that it saved when the new state cannot be read yet, and lets the person go", async () => {
    const { wrapper, up } = await savedUnread();
    expect(get(wrapper, "target-saved").text()).toContain("noch nicht lesen");
    expect(shown(wrapper, "m:a")).toBe("none");
    expect(disabled(wrapper, "save-selection")).toBe(true);
    up();
    await poll();
    expect(get(wrapper, "target-saved").text()).toBe("Gespeichert.");
  });

  it("does not ask when leaving after such a save", async () => {
    await savedUnread();
    await router.push("/geraete");
    await settle();
    expect(router.currentRoute.value.path).toBe("/geraete");
  });

  it("a new choice after such a save is an open change again", async () => {
    const { wrapper } = await savedUnread();
    await choose(wrapper, "m:b", "none");
    expect(find(wrapper, "target-saved").exists()).toBe(false);
    expect(disabled(wrapper, "save-selection")).toBe(false);
    await router.push("/geraete");
    await settle();
    expect(find(wrapper, "leave-confirm").exists()).toBe(true);
  });

  it("an input does not come back on a new target with the id of a removed one", async () => {
    const { wrapper } = await open();
    await choose(wrapper, "m:a", "none");
    platform.revision += 1;
    platform.items = [];
    await poll();
    expect(find(wrapper, "target-gone").exists()).toBe(true);
    platform.revision += 1;
    platform.items = [exportTarget()];
    await poll();
    expect(shown(wrapper, "m:a")).toBe("all");
    expect(disabled(wrapper, "save-selection")).toBe(true);
  });

  it("the question before removing has the focus on the safe answer, and it goes back", async () => {
    const { wrapper } = await open();
    await click(wrapper, "remove-target");
    expect(focused()).toBe("cancel-remove");
    await get(wrapper, "remove-confirm").trigger("keydown", { key: "Escape" });
    await settle();
    expect(find(wrapper, "remove-confirm").exists()).toBe(false);
    expect(focused()).toBe("remove-target");
    await click(wrapper, "remove-target");
    await click(wrapper, "cancel-remove");
    expect(focused()).toBe("remove-target");
  });

  it("the question before leaving has the focus on staying", async () => {
    const { wrapper } = await open();
    await choose(wrapper, "m:a", "none");
    await router.push("/geraete");
    await settle();
    expect(focused()).toBe("leave-stay");
    await get(wrapper, "leave-confirm").trigger("keydown", { key: "Escape" });
    await settle();
    expect(find(wrapper, "leave-confirm").exists()).toBe(false);
    expect(router.currentRoute.value.name).toBe("export-target");
    expect(focused()).toBe("save-selection");
  });

  it("the focus goes to saving after staying", async () => {
    const { wrapper } = await open();
    await choose(wrapper, "m:a", "none");
    await router.push("/geraete");
    await settle();
    await click(wrapper, "leave-stay");
    expect(focused()).toBe("save-selection");
  });
});

describe("the page of a target uses framed groups", () => {
  it("state and device selection are fieldsets", async () => {
    platform.items = [exportTarget({ counters: { sent: 3 } })];
    const { wrapper } = await open();
    const status = get(wrapper, "target-status");
    expect(status.element.tagName).toBe("FIELDSET");
    expect(status.get("legend").text()).toBe("Zustand");
    const selection = get(wrapper, "target-selection");
    expect(selection.element.tagName).toBe("FIELDSET");
    expect(selection.get("legend").text()).toBe("Auswahl der Geräte");
    expect(selection.find("[data-test=new-devices]").exists()).toBe(true);
  });
});

describe("the page of a target shows no empty frame", () => {
  it("a target without counters, history and notes has no state frame", async () => {
    platform.items = [exportTarget({ counters: {}, file_filter: false, editable: true })];
    const { wrapper } = await open();
    expect(wrapper.find("[data-test=target-status]").exists()).toBe(false);
    expect(wrapper.find("[data-test=target-selection]").exists()).toBe(true);
  });
});

describe("notes stay above the frames", () => {
  it("the YAML note of a read-only target is not inside a frame", async () => {
    platform.items = [exportTarget({ editable: false })];
    const { wrapper } = await open();
    expect(wrapper.text()).toContain("Konfigurationsdatei");
    expect(wrapper.find("fieldset .note").exists()).toBe(false);
  });
});

describe("a viewer cannot change a target", () => {
  it("sees the choice locked, no save and remove button, and says why", async () => {
    asViewer = true;
    const { wrapper } = await open();
    expect(find(wrapper, "save-selection").exists()).toBe(false);
    expect(find(wrapper, "remove-target").exists()).toBe(false);
    expect(disabled(wrapper, "new-devices")).toBe(true);
    expect(find(wrapper, "read-only-note").exists()).toBe(true);
    const choices = wrapper.findAll("[data-test^='choice-']");
    expect(choices.length).toBeGreaterThan(0);
    for (const c of choices) expect(instance(c.element, HTMLSelectElement).disabled).toBe(true);
  });

  it("an operator has the buttons and no note", async () => {
    const { wrapper } = await open();
    expect(find(wrapper, "save-selection").exists()).toBe(true);
    expect(find(wrapper, "read-only-note").exists()).toBe(false);
  });
});

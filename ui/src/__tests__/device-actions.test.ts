import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import de from "../locales/de.json";
import en from "../locales/en.json";
import RestartButton from "../components/RestartButton.vue";
import { createAppRouter } from "../router";
import { useDevices } from "../stores/devices";
import { useSession } from "../stores/session";
import { language } from "../text";
import DevicesView from "../views/DevicesView.vue";
import { masterDoc, mockApi, reply, START, defined, instance, text, type Routes } from "./helpers";

const DEVICES = {
  items: [
    { uid: "meter:a", integration: "meter", device_key: "a", name: "Iskra", manufacturer: "Iskraemeco", model: "", firmware: "", instance: "zaehler_iskra", orphaned: false },
    { uid: "meter:b", integration: "meter", device_key: "b", name: "Aus YAML", manufacturer: "", model: "", firmware: "", instance: "zaehler_yaml", orphaned: false },
    { uid: "meter:c", integration: "meter", device_key: "c", name: "Entfernt", manufacturer: "", model: "", firmware: "", instance: null, orphaned: true },
    { uid: "meter:d", integration: "meter", device_key: "d", name: "Unbekannt", manufacturer: "", model: "", firmware: "", instance: null, orphaned: false },
  ],
};
const ENTITIES = {
  items: [
    { uid: "meter:a:p1", entity_id: "sensor.a_bezug", device_uid: "meter:a", point: "p1", entity_type: "sensor", unit: "kWh", measurement_class: "energy", role: "none", orphaned: false },
    { uid: "meter:a:p2", entity_id: "sensor.a_status", device_uid: "meter:a", point: "p2", entity_type: "sensor", unit: null, measurement_class: null, role: "none", orphaned: false },
  ],
};
const INTEGRATIONS = {
  items: [
    { id: "zaehler_iskra", plugin: "meter", state: "running", editable: true },
    { id: "zaehler_yaml", plugin: "meter", state: "running", editable: false },
  ],
};
const DETAILS = { id: "zaehler_iskra", revision: 7, plugin: "meter", address: "3", entities: { p1: { role: "grid_import" } } };

function routes(extra: Routes = {}): Routes {
  return {
    "GET /api/v1/ui/start": reply(200, { ...START, restart_available: true }),
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/entities": reply(200, ENTITIES),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, INTEGRATIONS),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations/zaehler_iskra": reply(200, DETAILS),
    "GET /api/v1/exports": reply(200, { revision: 7, items: [] }),
    ...extra,
  };
}

let asViewer = false;

async function open(extra: Routes = {}) {
  const api = mockApi(routes(extra));
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  if (asViewer) useSession().role = "viewer";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete");
  await router.isReady();
  const wrapper = mount(DevicesView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper, api };
}

const count = (api: ReturnType<typeof mockApi>, key: string) => api.calls.filter((c) => c.key === key).length;

beforeEach(() => {
  asViewer = false;
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("change and remove devices", () => {
  it("offers the actions for a device in the configuration, a lock for a YAML device, and hides removed ones", async () => {
    const { wrapper } = await open();
    expect(wrapper.find("[data-test='edit-meter:a']").exists()).toBe(true);
    expect(wrapper.find("[data-test='remove-meter:a']").exists()).toBe(true);
    expect(wrapper.find("[data-test='locked-meter:b']").exists()).toBe(true);
    expect(wrapper.find("[data-test='remove-meter:b']").exists()).toBe(false);
    expect(wrapper.find("[data-device='meter:c']").exists()).toBe(false); // orphaned: hidden
  });

  it("offers only the removal for a device without a known instance (never another instance)", async () => {
    const { wrapper } = await open();
    expect(wrapper.find("[data-device='meter:d']").exists()).toBe(true);
    expect(wrapper.find("[data-test='edit-meter:d']").exists()).toBe(false);
    expect(wrapper.find("[data-test='unknown-meter:d']").exists()).toBe(true);
    expect(wrapper.find("[data-test='remove-meter:d']").exists()).toBe(true);
  });

  it("removes a device without an instance by itself, after the question", async () => {
    const { wrapper, api } = await open({ "DELETE /api/v1/devices/meter%3Ad": reply(200, { ok: true }) });
    await wrapper.get("[data-test='remove-meter:d']").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=remove-confirm]").text()).toContain(de["devices.remove.text_alone"]);
    expect(count(api, "DELETE /api/v1/devices/meter%3Ad")).toBe(0);
    await wrapper.get("[data-test=confirm-remove]").trigger("click");
    await flushPromises();
    expect(count(api, "DELETE /api/v1/devices/meter%3Ad")).toBe(1);
    expect(count(api, "GET /api/v1/devices")).toBe(2);
    expect(wrapper.find("[data-test=remove-confirm]").exists()).toBe(false);
  });

  describe("a setup whose device has never answered", () => {
    const silent = { id: "dose", plugin: "tasmota", state: "running", editable: true, title: "Teststeckdose", expects_device: true };
    const withSetups = (...more: object[]) => ({ "GET /api/v1/integrations": reply(200, { items: [...INTEGRATIONS.items, ...more] }) });

    it("has a row with its name, says so, and can be edited and removed", async () => {
      const { wrapper, api } = await open({
        ...withSetups(silent),
        "GET /api/v1/integrations/dose": reply(200, { id: "dose", revision: 9, plugin: "tasmota", address: null, entities: {} }),
        "DELETE /api/v1/integrations/dose": reply(200, { ok: true, revision: 10, restart_required: false }),
      });
      const row = wrapper.get("[data-device='setup:dose']").text();
      expect(row).toContain("Teststeckdose");
      expect(row).toContain(de["devices.state.silent"]);
      expect(wrapper.find("[data-test='edit-setup:dose']").exists()).toBe(true);
      await wrapper.get("[data-test='remove-setup:dose']").trigger("click");
      await flushPromises();
      await wrapper.get("[data-test=confirm-remove]").trigger("click");
      await flushPromises();
      expect(defined(api.calls.find((c) => c.key === "DELETE /api/v1/integrations/dose")).body).toEqual({ base_revision: 9 });
    });

    it("shows why it does not run, and its id without a name", async () => {
      const { wrapper } = await open(withSetups({ ...silent, title: "", state: "failed" }));
      const row = wrapper.get("[data-device='setup:dose']").text();
      expect(row).toContain("dose");
      expect(row).toContain(de["devices.state.failed"]);
    });

    it("has no row for an export, for a setup with a device, or from an older platform", async () => {
      const { wrapper } = await open(
        withSetups({ ...silent, expects_device: false }, { ...silent, id: "alt", expects_device: undefined }, { ...silent, id: "zaehler_iskra" }),
      );
      expect(wrapper.findAll("[data-device^='setup:']")).toHaveLength(0);
    });
  });

  it("sends a role change for a point the version does not list yet", async () => {
    const { wrapper, api } = await open({
      "GET /api/v1/integrations/zaehler_iskra": reply(200, { ...DETAILS, entities: {} }),
      "PATCH /api/v1/integrations/zaehler_iskra": reply(200, { ok: true, state: "running", revision: 8, restart_required: false }),
    });
    await wrapper.get("[data-test='values-edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=edit-role-p1]").setValue("grid_export");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    const sent = defined(api.calls.find((c) => c.key === "PATCH /api/v1/integrations/zaehler_iskra"));
    expect(sent.body).toEqual({ base_revision: 7, changes: { entities: { p1: { role: "grid_export" } } } });
  });

  it("refuses an empty address and sends nothing", async () => {
    const { wrapper, api } = await open();
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=edit-address]").setValue("");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=action-error]").text()).toContain("Adresse");
    expect(api.calls.some((c) => c.key.startsWith("PATCH"))).toBe(false);
  });

  it("sends a numeric address as a number when the version had a number", async () => {
    const { wrapper, api } = await open({
      "GET /api/v1/integrations/zaehler_iskra": reply(200, { ...DETAILS, address: 3 }),
      "PATCH /api/v1/integrations/zaehler_iskra": reply(200, { ok: true, state: "running", revision: 8, restart_required: false }),
    });
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=edit-address]").setValue("5");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    const sent = defined(api.calls.find((c) => c.key === "PATCH /api/v1/integrations/zaehler_iskra"));
    expect(sent.body).toEqual({ base_revision: 7, changes: { address: 5 } });
  });

  it("shows the title and sends a changed title", async () => {
    const { wrapper, api } = await open({
      "GET /api/v1/integrations/zaehler_iskra": reply(200, { ...DETAILS, title: "Wärmepumpe" }),
      "PATCH /api/v1/integrations/zaehler_iskra": reply(200, { ok: true, state: "running", revision: 8, restart_required: false }),
    });
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    const field = wrapper.get("[data-test=edit-title]");
    expect(instance(field.element, HTMLInputElement).value).toBe("Wärmepumpe");
    await field.setValue("  Heizung ");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    const sent = defined(api.calls.find((c) => c.key === "PATCH /api/v1/integrations/zaehler_iskra"));
    expect(sent.body).toEqual({ base_revision: 7, changes: { title: "Heizung" } });
  });

  it("sends nothing when the title stays as it was", async () => {
    const { wrapper, api } = await open({
      "GET /api/v1/integrations/zaehler_iskra": reply(200, { ...DETAILS, title: "Wärmepumpe" }),
    });
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(api.calls.some((c) => c.key.startsWith("PATCH"))).toBe(false);
  });

  it("saves only once when the form is submitted twice", async () => {
    let finish: (value: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => (finish = resolve));
    const { wrapper, api } = await open({ "PATCH /api/v1/integrations/zaehler_iskra": () => pending });
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=edit-address]").setValue("5");
    await wrapper.get("form").trigger("submit");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(api.calls.filter((c) => c.key.startsWith("PATCH"))).toHaveLength(1);
    finish(reply(200, { ok: true, state: "running", revision: 8, restart_required: false }));
    await flushPromises();
  });

  it("closes the question with Escape and names the device on its buttons", async () => {
    const { wrapper } = await open();
    expect(wrapper.get("[data-test='remove-meter:a']").attributes("aria-label")).toContain("Iskra");
    await wrapper.get("[data-test='remove-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=remove-confirm]").trigger("keydown", { key: "Escape" });
    expect(wrapper.find("[data-test=remove-confirm]").exists()).toBe(false);
  });

  it("says that a restart is needed when the platform asks for one after a change", async () => {
    const { wrapper } = await open({
      "DELETE /api/v1/integrations/zaehler_iskra": reply(200, { ok: true, revision: 8, restart_required: true }),
    });
    await wrapper.get("[data-test='remove-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=confirm-remove]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=restart-needed]").text()).toContain("Neustart");
  });

  it("does not claim an undo when the platform could not start the device again", async () => {
    const { wrapper } = await open({
      "PATCH /api/v1/integrations/zaehler_iskra": reply(502, {
        error: { code: "start_failed", params: {}, message: "x" },
        issues: [],
        rolled_back: false,
      }),
    });
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=edit-address]").setValue("9");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    const text = wrapper.get("[data-test=action-error]").text();
    expect(text).toContain("Neustart");
    expect(text).not.toContain("läuft wie vorher");
  });

  it("asks before it removes, says the data stays, and sends nothing on cancel", async () => {
    const { wrapper, api } = await open();
    await wrapper.get("[data-test='remove-meter:a']").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=remove-confirm]").text()).toContain("Daten bleiben");
    await wrapper.get("[data-test=cancel-remove]").trigger("click");
    expect(wrapper.find("[data-test=remove-confirm]").exists()).toBe(false);
    expect(api.calls.some((c) => c.key.startsWith("DELETE"))).toBe(false);
  });

  it("removes with the current revision, shows a spinner meanwhile and reloads the list", async () => {
    let finish: (value: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => (finish = resolve));
    const { wrapper, api } = await open({ "DELETE /api/v1/integrations/zaehler_iskra": () => pending });
    const before = count(api, "GET /api/v1/devices");
    await wrapper.get("[data-test='remove-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=confirm-remove]").trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-test=spinner]").exists()).toBe(true);
    const sent = defined(api.calls.find((c) => c.key === "DELETE /api/v1/integrations/zaehler_iskra"));
    expect(sent.body).toEqual({ base_revision: 7 }); // the revision the dialog was read at
    finish(reply(200, { ok: true, revision: 3, restart_required: false }));
    await flushPromises();
    expect(count(api, "GET /api/v1/devices")).toBe(before + 1);
    expect(wrapper.find("[data-test=remove-confirm]").exists()).toBe(false);
  });

  it("shows the reason when the platform refuses and keeps the question open", async () => {
    const { wrapper } = await open({
      "DELETE /api/v1/integrations/zaehler_iskra": reply(409, {
        error: { code: "stale_revision", params: { active: 5 }, message: "stale" },
        issues: [],
        rolled_back: false,
      }),
    });
    await wrapper.get("[data-test='remove-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=confirm-remove]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=action-error]").text()).toContain("geändert");
    expect(wrapper.find("[data-test=remove-confirm]").exists()).toBe(true);
  });

  it("opens the roles with \u201eWerte bearbeiten\u201c, by the names the plugin gives the values", async () => {
    const entities = {
      items: [
        { ...ENTITIES.items[0], name_text: "Energie 1" },
        { ...ENTITIES.items[1] },
      ],
    };
    const { wrapper } = await open({
      "GET /api/v1/entities": reply(200, entities),
      "GET /api/v1/integrations/zaehler_iskra": reply(200, { ...DETAILS, entities: {} }),
    });
    await wrapper.get("[data-test='values-edit-meter:a']").trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("„Iskra“: Werte bearbeiten");
    expect(wrapper.find("[data-test=panel-device]").exists()).toBe(false);
    expect(wrapper.find("[data-test=edit-address]").exists()).toBe(false);
    expect(wrapper.get("[data-test='edit-role-p1']").attributes("aria-label")).toContain("Energie 1");
  });

  it("offers two buttons, and \u201eGerät bearbeiten\u201c shows no values", async () => {
    const { wrapper } = await open();
    expect(wrapper.get("[data-test='edit-meter:a']").text()).toBe("Gerät bearbeiten");
    expect(wrapper.get("[data-test='values-edit-meter:a']").text()).toBe("Werte bearbeiten");
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("„Iskra“: Gerät bearbeiten");
    expect(wrapper.find("[data-test=edit-address]").exists()).toBe(true);
    expect(wrapper.find("[data-test=values-table]").exists()).toBe(false);
    expect(wrapper.find("[role=tab]").exists()).toBe(false);
  });

  describe("one box at a time", () => {
    const click = async (wrapper: VueWrapper, id: string) => {
      await wrapper.get(`[data-test='${id}']`).trigger("click");
      await flushPromises();
    };
    const title = (wrapper: VueWrapper) => wrapper.get("form.dialog > p").text();

    it("switches from \u201eGerät bearbeiten\u201c to \u201eWerte bearbeiten\u201c at once without changes", async () => {
      const { wrapper } = await open();
      await click(wrapper, "edit-meter:a");
      await click(wrapper, "values-edit-meter:a");
      expect(title(wrapper)).toContain("Werte bearbeiten");
      expect(wrapper.find("[data-test=discard-question]").exists()).toBe(false);
    });

    it("asks before unsaved changes go; \u201eWeiter bearbeiten\u201c keeps them", async () => {
      const { wrapper } = await open();
      await click(wrapper, "edit-meter:a");
      await wrapper.get("[data-test=edit-address]").setValue("5");
      await click(wrapper, "values-edit-meter:a");
      expect(wrapper.get("[data-test=discard-question]").text()).toContain("Ungespeicherte Änderungen verwerfen?");
      expect(title(wrapper)).toContain("Gerät bearbeiten");
      await click(wrapper, "discard-no");
      expect(wrapper.find("[data-test=discard-question]").exists()).toBe(false);
      expect(instance(wrapper.get("[data-test=edit-address]").element, HTMLInputElement).value).toBe("5");
    });

    it("\u201eVerwerfen\u201c drops the changes and opens what was clicked", async () => {
      const { wrapper } = await open();
      await click(wrapper, "edit-meter:a");
      await wrapper.get("[data-test=edit-address]").setValue("5");
      await click(wrapper, "values-edit-meter:a");
      await click(wrapper, "discard-yes");
      expect(title(wrapper)).toContain("Werte bearbeiten");
      await click(wrapper, "edit-meter:a");
      expect(instance(wrapper.get("[data-test=edit-address]").element, HTMLInputElement).value).toBe("3");
    });

    it("asks also for a changed name before \u201eAlle Werte\u201c, then shows only the list", async () => {
      const { wrapper } = await open();
      await click(wrapper, "values-edit-meter:a");
      const name = wrapper.findAll("[data-test^='edit-name-']")[0];
      await defined(name).setValue("Neu");
      await click(wrapper, "all-values-meter:a");
      expect(wrapper.find("[data-test='ids-meter:a']").exists()).toBe(false);
      await click(wrapper, "discard-yes");
      expect(wrapper.find("form.dialog").exists()).toBe(false);
      expect(wrapper.find("[data-test='ids-meter:a']").exists()).toBe(true);
    });

    it("closes \u201eAlle Werte\u201c when an edit dialog opens", async () => {
      const { wrapper } = await open();
      await click(wrapper, "all-values-meter:a");
      expect(wrapper.find("[data-test='ids-meter:a']").exists()).toBe(true);
      await click(wrapper, "edit-meter:a");
      expect(wrapper.find("[data-test='ids-meter:a']").exists()).toBe(false);
      expect(title(wrapper)).toContain("Gerät bearbeiten");
    });

    it("keeps the dialog when its own button is clicked again", async () => {
      const { wrapper } = await open();
      await click(wrapper, "edit-meter:a");
      await wrapper.get("[data-test=edit-address]").setValue("5");
      await click(wrapper, "edit-meter:a");
      expect(wrapper.find("[data-test=discard-question]").exists()).toBe(false);
      expect(instance(wrapper.get("[data-test=edit-address]").element, HTMLInputElement).value).toBe("5");
    });
  });

  it("has \u201eAlle Werte\u201c before \u201eEntfernen\u201c and opens and closes the list with it", async () => {
    const { wrapper } = await open();
    const all = wrapper.get("[data-test='all-values-meter:a']");
    const labels = defined(all.element.parentElement).querySelectorAll(":scope > button");
    expect([...labels].map((b) => b.textContent?.trim())).toEqual(["Gerät bearbeiten", "Werte bearbeiten", "Alle Werte", "Entfernen"]);
    expect(all.attributes("aria-expanded")).toBe("false");
    await all.trigger("click");
    await flushPromises();
    expect(all.attributes("aria-expanded")).toBe("true");
    expect(wrapper.find("[data-test='ids-meter:a']").exists()).toBe(true);
    await wrapper.get("[data-test='ids-close-meter:a']").trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-test='ids-meter:a']").exists()).toBe(false);
    expect(all.attributes("aria-expanded")).toBe("false");
  });

  it("offers no \u201eWerte bearbeiten\u201c for a device without values", async () => {
    const { wrapper } = await open({ "GET /api/v1/entities": reply(200, { items: [] }) });
    expect(wrapper.find("[data-test='edit-meter:a']").exists()).toBe(true);
    expect(wrapper.find("[data-test='values-edit-meter:a']").exists()).toBe(false);
  });

  it("edits the address and sends only what changed", async () => {
    const { wrapper, api } = await open({
      "PATCH /api/v1/integrations/zaehler_iskra": reply(200, { ok: true, state: "running", revision: 3, restart_required: false }),
    });
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    const address = wrapper.get("[data-test=edit-address]");
    expect(instance(address.element, HTMLInputElement).value).toBe("3");
    await address.setValue("5");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    const sent = defined(api.calls.find((c) => c.key === "PATCH /api/v1/integrations/zaehler_iskra"));
    expect(sent.body).toEqual({ base_revision: 7, changes: { address: "5" } });
    expect(wrapper.find("[data-test=edit-address]").exists()).toBe(false); // closed after success
  });

  it("edits a role, keeps the others and offers none for a value without power or energy", async () => {
    const { wrapper, api } = await open({
      "PATCH /api/v1/integrations/zaehler_iskra": reply(200, { ok: true, state: "running", revision: 3, restart_required: false }),
    });
    await wrapper.get("[data-test='values-edit-meter:a']").trigger("click");
    await flushPromises();
    expect(instance(wrapper.get("[data-test=edit-role-p1]").element, HTMLSelectElement).value).toBe("grid_import");
    expect(wrapper.find("[data-test=edit-role-p2]").exists()).toBe(false); // no energy or power value
    expect(wrapper.get("[data-test=role-none-p2]").text()).toBe("Keine Rolle möglich (nur Leistung, Energie und Ladezustand)");
    await wrapper.get("[data-test=edit-role-p1]").setValue("grid_export");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    const sent = defined(api.calls.find((c) => c.key === "PATCH /api/v1/integrations/zaehler_iskra"));
    expect(sent.body).toEqual({ base_revision: 7, changes: { entities: { p1: { role: "grid_export" } } } });
  });

  it("sends nothing when nothing changed", async () => {
    const { wrapper, api } = await open();
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(api.calls.some((c) => c.key.startsWith("PATCH"))).toBe(false);
  });

  it("names the device that uses an address already when the platform refuses it", async () => {
    const issue = {
      path: ["integrations", 0, "connection", "address"],
      code: "address_taken",
      params: { address: "9", device: "Batteriewächter" },
      message: "x",
      hint: "",
    };
    const { wrapper } = await open({
      "PATCH /api/v1/integrations/zaehler_iskra": reply(422, {
        error: { code: "invalid", params: {}, message: "x" },
        issues: [issue],
        rolled_back: false,
      }),
    });
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=edit-address]").setValue("9");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=action-error]").text()).toContain(
      "Die Adresse 9 ist an dieser Verbindung schon an das Gerät „Batteriewächter“ vergeben.",
    );
    expect(instance(wrapper.get("[data-test=edit-address]").element, HTMLInputElement).value).toBe("9");
  });

  it("keeps the input and says why when a change is refused and undone", async () => {
    const { wrapper } = await open({
      "PATCH /api/v1/integrations/zaehler_iskra": reply(502, {
        error: { code: "start_failed", params: { cause: "start_failed" }, message: "x" },
        issues: [],
        rolled_back: true,
      }),
    });
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=edit-address]").setValue("9");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=action-error]").text()).toContain("zurückgenommen");
    expect(instance(wrapper.get("[data-test=edit-address]").element, HTMLInputElement).value).toBe("9");
  });
});

describe("restart button", () => {
  async function button(restartAvailable: boolean, extra: Routes = {}) {
    const api = mockApi({
      "GET /api/v1/ui/start": reply(200, { ...START, restart_available: restartAvailable }),
      ...extra,
    });
    setActivePinia(createPinia());
    const session = useSession();
    session.token = "tok";
    await session.loadStart();
    return { wrapper: mount(RestartButton), api };
  }

  it("shows the command instead of a button when the platform does not run as a service", async () => {
    const { wrapper } = await button(false);
    expect(wrapper.find("[data-test=restart-button]").exists()).toBe(false);
    expect(wrapper.get("[data-test=restart-hint]").text()).toContain("python -m confluxius");
  });

  it("sends the restart only once when the button is clicked twice", async () => {
    const { wrapper, api } = await button(true, { "POST /api/v1/system/restart": reply(202, { restarting: true }) });
    await wrapper.get("[data-test=restart-button]").trigger("click");
    await wrapper.get("[data-test=restart-button]").trigger("click");
    await flushPromises();
    expect(api.calls.filter((c) => c.key === "POST /api/v1/system/restart")).toHaveLength(1);
  });

  it("restarts after the click and shows the waiting state", async () => {
    const { wrapper, api } = await button(true, { "POST /api/v1/system/restart": reply(202, { restarting: true }) });
    await wrapper.get("[data-test=restart-button]").trigger("click");
    await flushPromises();
    expect(api.calls.some((c) => c.key === "POST /api/v1/system/restart")).toBe(true);
    expect(wrapper.get("[data-test=restarting]").text()).toContain("startet neu");
    expect(wrapper.find("[data-test=spinner]").exists()).toBe(true);
  });
});

describe("link to the log", () => {
  it("the edit dialog links to the log of the instance, in both languages", async () => {
    const { wrapper } = await open();
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    const link = wrapper.get("[data-test=edit-logs-link]");
    expect(link.attributes("href")).toBe("/protokoll?q=zaehler_iskra");
    expect(link.text()).toBe("Protokoll zu diesem Gerät");
    expect(text(en, "devices.edit.logs")).toBe("Log of this device");
  });
});

describe("texts", () => {
  it("exist in both languages", () => {
    const keys = [...Object.keys(de), ...Object.keys(en)].filter((k) => /^(devices\.(edit|remove|locked|action)|restart\.)/.test(k));
    for (const key of keys) {
      expect(Object.keys(de), key).toContain(key);
      expect(Object.keys(en), key).toContain(key);
    }
    expect(keys.length).toBeGreaterThan(10);
  });
});

describe("choose the values shown for a device", () => {
  const withDisplay = (display: unknown) => ({
    "GET /api/v1/devices": reply(200, { items: [{ ...DEVICES.items[0], display }, ...DEVICES.items.slice(1)] }),
    "GET /api/v1/entities": reply(200, {
      items: [
        { ...ENTITIES.items[0], name_text: "Bezug" },
        { ...ENTITIES.items[1], name_text: "Status" },
      ],
    }),
    "GET /api/v1/integrations/zaehler_iskra": reply(200, { ...DETAILS, display: {}, device_keys: ["a"] }),
    "PATCH /api/v1/integrations/zaehler_iskra": reply(200, { ok: true, state: null, revision: 8, restart_required: false }),
  });
  const PLUGIN = { points: ["p1", "p2"], source: "plugin", available: ["p1", "p2", "sum:power"] };
  const patches = (api: ReturnType<typeof mockApi>) => api.calls.filter((c) => c.key.startsWith("PATCH"));
  async function edit(display: unknown, extra: Record<string, unknown> = {}) {
    const opened = await open({ ...withDisplay(display), ...extra });
    await opened.wrapper.get("[data-test='values-edit-meter:a']").trigger("click");
    await flushPromises();
    return opened;
  }

  it("lists every value by its name, the selectable ones with a checkbox", async () => {
    const { wrapper } = await edit(PLUGIN);
    const table = wrapper.get("[data-test=values-table]");
    expect(table.text()).toContain("Summe der Leistung");
    expect(instance(wrapper.get("[data-test='edit-name-sensor.a_bezug']").element, HTMLInputElement).placeholder).toBe("Bezug");
    expect(instance(wrapper.get("[data-test='display-check-p1']").element, HTMLInputElement).checked).toBe(true);
    expect(instance(wrapper.get("[data-test='display-check-sum:power']").element, HTMLInputElement).checked).toBe(false);
  });

  it("separates the shown values from the others, each row with a checkbox and a name", async () => {
    const { wrapper } = await edit(PLUGIN);
    const table = wrapper.get("[data-test=values-table]");
    expect(table.get("[data-test=display-group-shown]").text()).toBe("Angezeigt");
    expect(table.get("[data-test=display-group-more]").text()).toBe("Weitere Werte");
    const row = table.get("[data-test='value-row-sum:power']");
    expect(row.find("input[type=checkbox]").exists()).toBe(true);
    expect(row.text()).toContain("Summe der Leistung");
    expect(row.find("[data-test^=display-up]").exists()).toBe(false);
    expect(table.get("[data-test=value-row-p1]").findAll("[data-test^=display-]")).toHaveLength(3); // check, up, down
  });

  it("shows a value that cannot be shown without a checkbox, under the other values", async () => {
    const { wrapper } = await edit({ points: ["p1"], source: "plugin", available: ["p1"] });
    const table = wrapper.get("[data-test=values-table]");
    expect(table.find("[data-test=display-group-shown]").exists()).toBe(true);
    expect(table.find("[data-test=display-group-more]").exists()).toBe(true);
    expect(table.get("[data-test=value-row-p2]").find("input[type=checkbox]").exists()).toBe(false);
  });

  it("offers to go back to the default only where a selection is stored", async () => {
    expect((await edit(PLUGIN)).wrapper.find("[data-test=display-reset]").exists()).toBe(false);
    expect((await edit({ ...PLUGIN, source: "config" })).wrapper.find("[data-test=display-reset]").exists()).toBe(true);
  });

  it("sends only the display, in the chosen order, when a value is unchecked", async () => {
    const { wrapper, api } = await edit(PLUGIN);
    await wrapper.get("[data-test='display-check-p1']").setValue(false);
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(defined(patches(api)[0]).body).toEqual({ base_revision: 7, changes: { display: { a: ["p2"] } } });
  });

  it("changes the order with up", async () => {
    const { wrapper, api } = await edit(PLUGIN);
    await wrapper.get("[data-test='display-up-p2']").trigger("click");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(defined(patches(api)[0]).body).toEqual({ base_revision: 7, changes: { display: { a: ["p2", "p1"] } } });
  });

  it("adds a newly checked value at the end", async () => {
    const { wrapper, api } = await edit(PLUGIN);
    await wrapper.get("[data-test='display-check-sum:power']").setValue(true);
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(defined(patches(api)[0]).body).toEqual({ base_revision: 7, changes: { display: { a: ["p1", "p2", "sum:power"] } } });
  });

  it("shows the default at once on reset and sends null to go back to it", async () => {
    const { wrapper, api } = await edit({ ...PLUGIN, source: "config", points: ["p2"], default: ["p1"] });
    const check = (key: string) => instance(wrapper.get(`[data-test='display-check-${key}']`).element, HTMLInputElement);
    expect([check("p1").checked, check("p2").checked]).toEqual([false, true]);
    await wrapper.get("[data-test=display-reset]").trigger("click");
    expect([check("p1").checked, check("p2").checked]).toEqual([true, false]);
    expect(wrapper.get("[data-test=display-reset-note]").text()).toContain("Namen und Rollen bleiben");
    expect(wrapper.find("[data-test=display-reset]").exists()).toBe(false);
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(defined(patches(api)[0]).body).toEqual({ base_revision: 7, changes: { display: { a: null } } });
  });

  it("keeps the names on reset, and a new choice after it replaces the reset", async () => {
    const { wrapper, api } = await edit(
      { ...PLUGIN, source: "config", points: ["p2"], default: ["p1"] },
      { "PUT /api/v1/entities/sensor.a_bezug/name": reply(200, {}) },
    );
    await wrapper.get("[data-test='edit-name-sensor.a_bezug']").setValue("Netz");
    await wrapper.get("[data-test=display-reset]").trigger("click");
    expect(instance(wrapper.get("[data-test='edit-name-sensor.a_bezug']").element, HTMLInputElement).value).toBe("Netz");
    await wrapper.get("[data-test='display-check-sum:power']").setValue(true);
    expect(wrapper.find("[data-test=display-reset-note]").exists()).toBe(false);
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(api.calls.some((c) => c.key === "PUT /api/v1/entities/sensor.a_bezug/name")).toBe(true);
    expect(defined(patches(api)[0]).body).toEqual({ base_revision: 7, changes: { display: { a: ["p1", "sum:power"] } } });
  });

  it("sends nothing when the display is unchanged", async () => {
    const { wrapper, api } = await edit(PLUGIN);
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(patches(api)).toHaveLength(0);
  });

  it("sends only the display when the values are edited", async () => {
    const { wrapper, api } = await edit(PLUGIN);
    expect(wrapper.find("[data-test=edit-title]").exists()).toBe(false);
    await wrapper.get("[data-test='display-check-p2']").setValue(false);
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(patches(api)).toHaveLength(1);
    expect(defined(patches(api)[0]).body).toEqual({ base_revision: 7, changes: { display: { a: ["p1"] } } });
  });

  it("allows at most twelve values", async () => {
    const many = Array.from({ length: 14 }, (_, i) => `q${i}`);
    const { wrapper } = await edit({ points: many.slice(0, 12), source: "plugin", available: many });
    expect(instance(wrapper.get("[data-test='display-check-q12']").element, HTMLInputElement).disabled).toBe(true);
    expect(instance(wrapper.get("[data-test='display-check-q0']").element, HTMLInputElement).disabled).toBe(false);
    expect(wrapper.find("[data-test=display-max]").exists()).toBe(true);
  });

  it("refuses an empty selection", async () => {
    const { wrapper, api } = await edit({ ...PLUGIN, points: ["p1"] });
    await wrapper.get("[data-test='display-check-p1']").setValue(false);
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-test=action-error]").exists()).toBe(true);
    expect(patches(api)).toHaveLength(0);
  });

  it("shows the stale-revision message as before", async () => {
    const { wrapper } = await edit(PLUGIN, {
      "PATCH /api/v1/integrations/zaehler_iskra": reply(409, {
        error: { code: "stale_revision", params: { active: 5 }, message: "stale" },
        issues: [],
        rolled_back: false,
      }),
    });
    await wrapper.get("[data-test='display-check-p2']").setValue(false);
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=action-error]").text()).toContain("geändert");
  });
});

const NO_CHOICES: string[] = [];
const FIELD = {
  required: false,
  default: null,
  minimum: null,
  maximum: null,
  choices: NO_CHOICES,
  label: "",
  help: "",
  secret: false,
  visible_when: null,
};
const WEATHER_FORM = [
  {
    key: "main",
    title: "Wetter",
    fields: [
      { ...FIELD, name: "units", kind: "choice", choices: ["metric", "imperial"], default: "metric", label: "Einheiten" },
      { ...FIELD, name: "interval_hours", kind: "integer", default: 6, minimum: 1, label: "Abfrage alle (Stunden)" },
      { ...FIELD, name: "city", kind: "string", label: "Ort" },
      { ...FIELD, name: "note", kind: "string", label: "Notiz", visible_when: { units: "imperial" } },
    ],
  },
  { key: "access", title: "Zugang", fields: [{ ...FIELD, name: "appid", kind: "string", required: true, secret: true, label: "Zugangsschlüssel" }] },
];
const PLUGINS = {
  items: [
    { id: "weather", name: "Wetter", form: WEATHER_FORM, suggested_roles: {} },
    { id: "meter", name: "Zähler", form: [], suggested_roles: {} },
  ],
};
const WEATHER_DETAILS = {
  ...DETAILS,
  plugin: "weather",
  settings: { interval_hours: 3, city: "Berlin" },
  secrets_set: ["appid"],
};
const PATCH_OK = reply(200, { ok: true, state: "running", revision: 8, restart_required: false });
const PATCH_KEY = "PATCH /api/v1/integrations/zaehler_iskra";

async function openSettings(extra: Routes = {}, details: Record<string, unknown> = WEATHER_DETAILS) {
  const found = await open({
    "GET /api/v1/setup/plugins": reply(200, PLUGINS),
    "GET /api/v1/integrations/zaehler_iskra": reply(200, details),
    [PATCH_KEY]: PATCH_OK,
    ...extra,
  });
  await found.wrapper.get("[data-test='edit-meter:a']").trigger("click");
  await flushPromises();
  return found;
}
const sentOf = (api: ReturnType<typeof mockApi>) => api.calls.find((c) => c.key === PATCH_KEY);
async function save(wrapper: Awaited<ReturnType<typeof open>>["wrapper"]) {
  await wrapper.get("[data-test=save-edit]").trigger("click");
  await flushPromises();
}

describe("settings of the plugin in the edit dialog", () => {
  it("shows the fields of the form in step order with stored value, else the default", async () => {
    const { wrapper } = await openSettings();
    const section = wrapper.get("[data-test=settings]");
    expect(section.text()).toContain("Das Gerät startet nach dem Speichern kurz neu.");
    expect(section.findAll("label").map((l) => l.text())).toEqual([
      "Einheiten",
      "Abfrage alle (Stunden)",
      "Ort",
      "Zugangsschlüssel *",
    ]);
    expect(instance(wrapper.get("#sf-units").element, HTMLSelectElement).value).toBe("metric"); // default
    expect(instance(wrapper.get("#sf-interval_hours").element, HTMLInputElement).value).toBe("3"); // stored
    expect(instance(wrapper.get("#sf-city").element, HTMLInputElement).value).toBe("Berlin");
    expect(wrapper.find("#sf-note").exists()).toBe(false); // visible_when
  });

  it("has no section for a plugin without a form, and the dialog stays as before", async () => {
    const { wrapper } = await openSettings({}, { ...DETAILS, plugin: "meter" });
    expect(wrapper.find("[data-test=settings]").exists()).toBe(false);
    expect(wrapper.find("[data-test=edit-title]").exists()).toBe(true);
    expect(wrapper.find("[data-test=values-table]").exists()).toBe(false);
  });

  it("has no section when the plugin is not in the list or the list cannot be read", async () => {
    const unknown = await openSettings({}, { ...DETAILS, plugin: "other" });
    expect(unknown.wrapper.find("[data-test=settings]").exists()).toBe(false);
    const failed = await openSettings({ "GET /api/v1/setup/plugins": reply(500, { error: { code: "x", params: {}, message: "x" } }) });
    expect(failed.wrapper.find("[data-test=settings]").exists()).toBe(false);
    expect(failed.wrapper.find("[data-test=edit-title]").exists()).toBe(true);
  });

  it("sends no settings and no request at all when nothing changed", async () => {
    const { wrapper, api } = await openSettings();
    await save(wrapper);
    expect(sentOf(api)).toBeUndefined();
    expect(wrapper.find("form").exists()).toBe(false); // closed as before
  });

  it("sends only the changed field", async () => {
    const { wrapper, api } = await openSettings();
    await wrapper.get("#sf-interval_hours").setValue("12");
    await save(wrapper);
    expect(defined(sentOf(api)).body).toEqual({ base_revision: 7, changes: { settings: { interval_hours: 12 } } });
  });

  it("sends the default-valued field only after it was changed", async () => {
    const { wrapper, api } = await openSettings();
    await wrapper.get("#sf-units").setValue("imperial");
    await save(wrapper);
    expect(defined(sentOf(api)).body).toEqual({ base_revision: 7, changes: { settings: { units: "imperial" } } });
  });

  it("sends null for an optional field that was cleared", async () => {
    const { wrapper, api } = await openSettings();
    await wrapper.get("#sf-city").setValue("");
    await save(wrapper);
    expect(defined(sentOf(api)).body).toEqual({ base_revision: 7, changes: { settings: { city: null } } });
  });

  it("goes along with the other groups in one request", async () => {
    const { wrapper, api } = await openSettings();
    await wrapper.get("[data-test=edit-title]").setValue("Wetter Haus");
    await wrapper.get("#sf-interval_hours").setValue("12");
    await save(wrapper);
    expect(defined(sentOf(api)).body).toEqual({ base_revision: 7, changes: { title: "Wetter Haus", settings: { interval_hours: 12 } } });
  });

  it("shows a secret as set, sends it only after Ändern and a typed text", async () => {
    const { wrapper, api } = await openSettings();
    expect(wrapper.get("[data-test=secret-state-appid]").text()).toBe("gesetzt");
    expect(wrapper.find("#sf-appid").exists()).toBe(false);
    await save(wrapper); // untouched secret: nothing is sent
    expect(sentOf(api)).toBeUndefined();
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=secret-change-appid]").trigger("click");
    await save(wrapper); // opened but nothing typed: nothing is sent
    expect(sentOf(api)).toBeUndefined();
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=secret-change-appid]").trigger("click");
    await wrapper.get("#sf-appid").setValue("geheim-123");
    await save(wrapper);
    expect(defined(sentOf(api)).body).toEqual({ base_revision: 7, changes: { settings: { appid: "geheim-123" } } });
  });

  it("says not set for a secret without a value", async () => {
    const { wrapper } = await openSettings({}, { ...WEATHER_DETAILS, secrets_set: [] });
    expect(wrapper.get("[data-test=secret-state-appid]").text()).toBe("nicht gesetzt");
  });

  it("sends nothing for a secret that was typed and then discarded", async () => {
    const { wrapper, api } = await openSettings();
    await wrapper.get("[data-test=secret-change-appid]").trigger("click");
    await wrapper.get("#sf-appid").setValue("geheim-123");
    await wrapper.get("[data-test=secret-discard-appid]").trigger("click");
    await save(wrapper);
    expect(sentOf(api)).toBeUndefined();
  });

  it("does not send a field that a change hides, only what is still shown", async () => {
    const details = { ...WEATHER_DETAILS, settings: { units: "imperial", note: "alt" } };
    const { wrapper, api } = await openSettings({}, details);
    await wrapper.get("#sf-note").setValue("neu");
    await wrapper.get("#sf-units").setValue("metric"); // hides the note
    expect(wrapper.find("#sf-note").exists()).toBe(false);
    await save(wrapper);
    expect(defined(sentOf(api)).body).toEqual({ base_revision: 7, changes: { settings: { units: "metric" } } });
  });

  it("asks for a required field instead of sending it empty", async () => {
    const requiredPlugin = {
      items: [{ id: "weather", name: "W", suggested_roles: {}, form: [{ key: "m", title: "M", fields: [{ ...FIELD, name: "key", kind: "string", required: true, label: "Schlüssel" }] }] }],
    };
    const { wrapper, api } = await openSettings(
      { "GET /api/v1/setup/plugins": reply(200, requiredPlugin) },
      { ...WEATHER_DETAILS, settings: { key: "a" }, secrets_set: [] },
    );
    await wrapper.get("#sf-key").setValue("");
    await save(wrapper);
    expect(sentOf(api)).toBeUndefined();
    expect(wrapper.get("[data-test=error-key]").text()).toContain("Pflicht");
  });

  it("shows a problem with a field that is not shown in the message of the dialog", async () => {
    const { wrapper } = await openSettings({
      [PATCH_KEY]: reply(422, {
        error: { code: "invalid", params: {}, message: "x" },
        issues: [{ path: ["integrations", 0, "settings", "versteckt"], code: "not_applicable", params: {}, message: "Gilt hier nicht.", hint: "" }],
        rolled_back: false,
      }),
    });
    await wrapper.get("#sf-interval_hours").setValue("5");
    await save(wrapper);
    // a code the UI knows is shown in the language of the UI, not as the English text of the API
    expect(wrapper.text()).toContain("gilt bei der aktuellen Auswahl nicht");
    expect(wrapper.find("[data-test=save-edit]").exists()).toBe(true);
  });

  it("shows the problems of the platform at the field and keeps the dialog open", async () => {
    const { wrapper } = await openSettings({
      [PATCH_KEY]: reply(422, {
        error: { code: "invalid", params: {}, message: "x" },
        issues: [{ path: ["integrations", 0, "settings", "interval_hours"], code: "too_large", params: { maximum: 24 }, message: "Too large.", hint: "" }],
        rolled_back: false,
      }),
    });
    await wrapper.get("#sf-interval_hours").setValue("99999");
    await save(wrapper);
    expect(wrapper.get("[data-test=error-interval_hours]").text()).toContain("höchstens 24");
    expect(wrapper.find("[data-test=save-edit]").exists()).toBe(true);
  });

  it.each([
    ["secret_store_unavailable", 503, "Geheimnisdatei"],
    ["secret_name_invalid", 422, "Name"],
    ["plugin_unknown", 422, "Formular"],
    ["invalid_parameter", 422, "Angabe"],
    ["stop_failed", 502, "anhalten"],
    ["start_failed", 502, "Neustart"],
  ])("explains %s in plain words and keeps the dialog open", async (code, status, word) => {
    const { wrapper } = await openSettings({
      [PATCH_KEY]: reply(status, { error: { code, params: {}, message: "x" }, issues: [], rolled_back: false }),
    });
    await wrapper.get("#sf-interval_hours").setValue("12");
    await save(wrapper);
    const text = wrapper.get("[data-test=action-error]").text();
    expect(text).toContain(word);
    expect(text).not.toMatch(/secrets\.yaml|YAML|Preset|Entität/);
    expect(wrapper.find("[data-test=save-edit]").exists()).toBe(true);
  });

  it("keeps no secret value in the store after saving, and a new dialog starts without it", async () => {
    const { wrapper } = await openSettings();
    await wrapper.get("[data-test=secret-change-appid]").trigger("click");
    await wrapper.get("#sf-appid").setValue("geheim-123");
    await save(wrapper);
    // under load the reply and the reload need more than one round: wait until the dialog has closed
    await vi.waitFor(() => expect(wrapper.find("[data-test=save-edit]").exists()).toBe(false));
    expect(JSON.stringify(useDevices().$state)).not.toContain("geheim-123");
    expect(wrapper.html()).not.toContain("geheim-123");
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    expect(wrapper.find("#sf-appid").exists()).toBe(false); // shows "gesetzt" again
  });

  it("has de and en texts for the section", () => {
    const keys = [
      "devices.edit.settings",
      "devices.edit.settings.hint",
      "devices.edit.secret.set",
      "devices.edit.secret.unset",
      "devices.edit.secret.change",
      "devices.edit.secret.discard",
      "devices.action.error.secret_store_unavailable",
    ];
    for (const key of keys) {
      expect(text(de, key), key).toBeTruthy();
      expect(text(en, key), key).toBeTruthy();
    }
  });
});

describe("send the data of a device to", () => {
  const PATCH = "PATCH /api/v1/integrations/zaehler_iskra";
  const PUT = "PUT /api/v1/exports/selection";
  const done = () => reply(200, { ok: true, state: "running", revision: 8, restart_required: false });
  const target = (extra: Record<string, unknown> = {}) => ({
    id: "keller", plugin: "mqtt_export", title: "MQTT im Keller", editable: true, selection: { new_devices: true },
    file_filter: false, state: "running", counters: {}, connection: null, ...extra,
  });
  const targets = (revision: number, items: unknown[] = [target()]) => () => reply(200, { revision, items });
  const sent = (api: ReturnType<typeof mockApi>, key: string) => api.calls.filter((c) => c.key === key).map((c) => c.body);
  const press = async (wrapper: Awaited<ReturnType<typeof open>>["wrapper"], name: string) => {
    await wrapper.get(`[data-test='${name}']`).trigger("click");
    await flushPromises();
  };
  const choice = (wrapper: Awaited<ReturnType<typeof open>>["wrapper"]) => wrapper.get("[data-test='choice-keller']");

  it("saves a choice with the other changes in one call", async () => {
    const { wrapper, api } = await open({ "GET /api/v1/exports": targets(7), [PATCH]: done });
    await press(wrapper, "edit-meter:a");
    await choice(wrapper).setValue("none");
    await wrapper.get("[data-test=edit-title]").setValue("Heizung");
    await press(wrapper, "save-edit");
    expect(sent(api, PATCH)).toEqual([
      { base_revision: 7, changes: { title: "Heizung", exports: { keller: { devices: { "meter:a": "none" } } } } },
    ]);
  });

  it("sends no exports without a change of them", async () => {
    const { wrapper, api } = await open({ "GET /api/v1/exports": targets(7), [PATCH]: done });
    await press(wrapper, "edit-meter:a");
    await wrapper.get("[data-test=edit-title]").setValue("Heizung");
    await press(wrapper, "save-edit");
    expect(sent(api, PATCH)).toEqual([{ base_revision: 7, changes: { title: "Heizung" } }]);
  });

  it("offers no choice from another version than the device, and never saves one", async () => {
    const { wrapper, api } = await open({ "GET /api/v1/exports": targets(9), [PATCH]: done });
    await press(wrapper, "edit-meter:a");
    expect(wrapper.find("[data-test='choice-keller']").exists()).toBe(false);
    expect(wrapper.get("[data-test=send-unavailable]").text()).toContain("gerade nicht verfügbar");
    await wrapper.get("[data-test=edit-title]").setValue("Heizung");
    await press(wrapper, "save-edit");
    expect(sent(api, PATCH)).toEqual([{ base_revision: 7, changes: { title: "Heizung" } }]);
  });

  it("says a device that is gone in readable words", async () => {
    const { wrapper } = await open({
      "GET /api/v1/exports": targets(7),
      [PATCH]: reply(422, { error: { code: "invalid_parameter", params: { name: "targets.keller.devices" }, message: "x" } }),
    });
    await press(wrapper, "edit-meter:a");
    await choice(wrapper).setValue("none");
    await press(wrapper, "save-edit");
    expect(wrapper.get("[data-test=action-error]").text()).toContain("gibt es nicht mehr");
  });

  it.each(["meter:b", "meter:d"])("%s cannot be changed here but where its data goes can", async (uid) => {
    const { wrapper, api } = await open({ "GET /api/v1/exports": targets(7), [PUT]: done });
    expect(wrapper.get(`[data-test='sendto-${uid}']`).text()).toContain("Daten senden an");
    await press(wrapper, `sendto-${uid}`);
    await choice(wrapper).setValue("none");
    await press(wrapper, "save-sendto");
    expect(sent(api, PUT)).toEqual([{ base_revision: 7, targets: { keller: { devices: { [uid]: "none" } } } }]);
    expect(wrapper.find("[data-test=sendto]").exists()).toBe(false);
  });

  it("a device of the configuration has the choice in its dialog, not a button of its own", async () => {
    const { wrapper } = await open();
    expect(wrapper.find("[data-test='sendto-meter:a']").exists()).toBe(false);
  });

  it("without a target that can be changed there is nothing to save", async () => {
    const { wrapper } = await open({ "GET /api/v1/exports": targets(7, [target({ editable: false })]) });
    await press(wrapper, "sendto-meter:b");
    expect(wrapper.find("[data-test=sendto]").exists()).toBe(true);
    expect(wrapper.find("[data-test=save-sendto]").exists()).toBe(false);
  });

  it("after a change elsewhere shows the new state, keeps the pick and saves on it", async () => {
    let revision = 7;
    let other = "all";
    const answers = [
      () => {
        revision = 9;
        other = "none";
        return reply(409, { error: { code: "stale_revision", params: { active: 9 }, message: "x" } });
      },
      done,
    ];
    const { wrapper, api } = await open({
      "GET /api/v1/exports": () => reply(200, {
        revision,
        items: [target(), target({ id: "ha", title: "HA", selection: { new_devices: true, devices: { "meter:b": other } } })],
      }),
      [PUT]: () => defined(answers.shift())(),
    });
    await press(wrapper, "sendto-meter:b");
    await choice(wrapper).setValue("none");
    await press(wrapper, "save-sendto");
    expect(wrapper.get("[data-test=action-error]").text()).toContain("inzwischen woanders geändert");
    expect(instance(choice(wrapper).element, HTMLSelectElement).value).toBe("none");
    expect(instance(wrapper.get("[data-test='choice-ha']").element, HTMLSelectElement).value).toBe("none");
    await press(wrapper, "save-sendto");
    expect(sent(api, PUT).at(-1)).toEqual({ base_revision: 9, targets: { keller: { devices: { "meter:b": "none" } } } });
  });

  it("a lost answer closes the dialog only if the platform has the choice", async () => {
    let has = false;
    const { wrapper } = await open({
      "GET /api/v1/exports": () => reply(200, {
        revision: 7,
        items: [target({ selection: { new_devices: true, devices: has ? { "meter:b": "none" } : {} } })],
      }),
      [PUT]: () => {
        throw new TypeError("Failed to fetch");
      },
    });
    await press(wrapper, "sendto-meter:b");
    await choice(wrapper).setValue("none");
    await press(wrapper, "save-sendto");
    expect(wrapper.find("[data-test=sendto]").exists()).toBe(true);
    has = true;
    await press(wrapper, "save-sendto");
    expect(wrapper.find("[data-test=sendto]").exists()).toBe(false);
  });

  it("cancelling drops the pick", async () => {
    const { wrapper } = await open({ "GET /api/v1/exports": targets(7) });
    await press(wrapper, "sendto-meter:b");
    await choice(wrapper).setValue("none");
    await press(wrapper, "cancel-sendto");
    await press(wrapper, "sendto-meter:b");
    expect(instance(choice(wrapper).element, HTMLSelectElement).value).toBe("all");
  });

  it("says why the targets cannot be read", async () => {
    const { wrapper } = await open({
      "GET /api/v1/exports": reply(503, { error: { code: "config_unavailable", params: {}, message: "x" } }),
    });
    await press(wrapper, "sendto-meter:b");
    expect(wrapper.get("[data-test=action-error]").text()).toContain("Konfiguration");
    expect(wrapper.find("[data-test=save-sendto]").exists()).toBe(false);
  });
});

describe("send data to: a target that is gone", () => {
  it("keeps the dialog open and says so instead of looking saved", async () => {
    const target = {
      id: "keller", plugin: "mqtt_export", title: "MQTT im Keller", editable: true,
      selection: { new_devices: true }, file_filter: false, state: "running", counters: {}, connection: null,
    };
    let items: unknown[] = [target];
    const { wrapper } = await open({
      "GET /api/v1/exports": () => reply(200, { revision: 7, items }),
      "PUT /api/v1/exports/selection": () => {
        items = [];
        return reply(404, { error: { code: "not_found", params: {}, message: "x" } });
      },
    });
    await wrapper.get("[data-test='sendto-meter:b']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test='choice-keller']").setValue("none");
    await wrapper.get("[data-test='save-sendto']").trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-test=sendto]").exists()).toBe(true);
    expect(wrapper.get("[data-test=action-error]").text()).toBeTruthy();
    expect(wrapper.find("[data-test='choice-keller']").exists()).toBe(false);
  });

  it("names the device once, not under a second heading", async () => {
    const { wrapper } = await open();
    await wrapper.get("[data-test='sendto-meter:b']").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=send-to]").find("legend").exists()).toBe(false);
    await wrapper.get("[data-test=cancel-sendto]").trigger("click");
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=send-to]").element.tagName).toBe("FIELDSET");
    expect(wrapper.get("[data-test=send-to] legend").text()).toBe("Daten senden an");
  });
});

describe("the edit dialog uses framed groups", () => {
  it("the settings of the plugin are a fieldset with their title in the legend", async () => {
    const { wrapper } = await openSettings();
    const frame = wrapper.get("[data-test=settings]");
    expect(frame.element.tagName).toBe("FIELDSET");
    expect(frame.get("legend").text()).toBeTruthy();
    expect(frame.find(".group-title").exists()).toBe(false);
  });
});

describe("a viewer cannot change devices", () => {
  it("sees the devices, but no add, edit, remove or send-to button", async () => {
    asViewer = true;
    const { wrapper } = await open();
    expect(wrapper.find("[data-device='meter:a']").exists()).toBe(true);
    expect(wrapper.find("[data-test='add-device']").exists()).toBe(false);
    expect(wrapper.find("[data-test='edit-meter:a']").exists()).toBe(false);
    expect(wrapper.find("[data-test='remove-meter:a']").exists()).toBe(false);
    expect(wrapper.find("[data-test='sendto-meter:b']").exists()).toBe(false);
    expect(wrapper.find("[data-test='locked-meter:b']").exists()).toBe(true);
  });

  it("an operator still gets all of them", async () => {
    const { wrapper } = await open();
    expect(wrapper.find("[data-test='add-device']").exists()).toBe(true);
    expect(wrapper.find("[data-test='edit-meter:a']").exists()).toBe(true);
    expect(wrapper.find("[data-test='sendto-meter:b']").exists()).toBe(true);
  });
});

describe("names of the values", () => {
  const PUT_A = "PUT /api/v1/entities/sensor.a_bezug/name";
  const entitiesWith = (name: string | null) => ({
    items: ENTITIES.items.map((e) => (e.point === "p1" ? { ...e, name_text: "Bezug", name } : { ...e, name_text: "Status" })),
  });

  it("shows the profile name as placeholder and no reset while no name is set", async () => {
    const { wrapper } = await open({ "GET /api/v1/entities": reply(200, entitiesWith(null)) });
    await wrapper.get("[data-test='values-edit-meter:a']").trigger("click");
    await flushPromises();
    const input = instance(wrapper.get("[data-test='edit-name-sensor.a_bezug']").element, HTMLInputElement);
    expect(input.placeholder).toBe("Bezug");
    expect(input.value).toBe("");
    expect(input.maxLength).toBe(64);
    expect(wrapper.find("[data-test='reset-name-sensor.a_bezug']").exists()).toBe(false);
  });

  it("saves only a changed name, without a change of the device, and reloads", async () => {
    const { wrapper, api } = await open({
      "GET /api/v1/entities": reply(200, entitiesWith(null)),
      [PUT_A]: reply(200, {}),
    });
    await wrapper.get("[data-test='values-edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test='edit-name-sensor.a_bezug']").setValue("  Hausanschluss  ");
    const loads = count(api, "GET /api/v1/entities");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(defined(api.calls.find((c) => c.key === PUT_A)).body).toEqual({ name: "Hausanschluss" });
    expect(api.calls.some((c) => c.key.startsWith("PATCH"))).toBe(false);
    expect(api.calls.some((c) => c.key === "PUT /api/v1/entities/sensor.a_status/name")).toBe(false);
    expect(count(api, "GET /api/v1/entities")).toBeGreaterThan(loads);
    expect(wrapper.find("[data-test=values-table]").exists()).toBe(false); // closed
  });

  it("says which profile name a given name replaces and resets it", async () => {
    const { wrapper, api } = await open({
      "GET /api/v1/entities": reply(200, entitiesWith("Hausanschluss")),
      [PUT_A]: reply(200, {}),
    });
    await wrapper.get("[data-test='values-edit-meter:a']").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=value-row-p1]").text()).toContain("statt „Bezug“");
    await wrapper.get("[data-test='reset-name-sensor.a_bezug']").trigger("click");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(defined(api.calls.find((c) => c.key === PUT_A)).body).toEqual({ name: null });
  });

  it("keeps the dialog open and changes nothing else when a name is refused", async () => {
    const { wrapper, api } = await open({
      "GET /api/v1/entities": reply(200, entitiesWith(null)),
      [PUT_A]: reply(422, { error: { code: "invalid_parameter", message: "bad", params: { name: "name" } } }),
    });
    await wrapper.get("[data-test='values-edit-meter:a']").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test='edit-name-sensor.a_bezug']").setValue("Hausanschluss");
    await wrapper.get("[data-test=save-edit]").trigger("click");
    await flushPromises();
    expect(count(api, PUT_A)).toBe(1);
    expect(api.calls.some((c) => c.key.startsWith("PATCH"))).toBe(false);
    expect(wrapper.find("[data-test=action-error]").exists()).toBe(true);
    expect(wrapper.find("[data-test=values-table]").exists()).toBe(true);
  });

  it("names the role and the display of a value by its given name", async () => {
    const { wrapper } = await open({ "GET /api/v1/entities": reply(200, entitiesWith("Hausanschluss")) });
    await wrapper.get("[data-test='values-edit-meter:a']").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=edit-role-p1]").attributes("aria-label")).toContain("Hausanschluss");
  });

  it("keeps the buttons at the lower edge of the window", async () => {
    const { wrapper } = await open();
    await wrapper.get("[data-test='values-edit-meter:a']").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=save-edit]").element.parentElement?.classList.contains("buttons")).toBe(true);
  });
});

describe("leaving the page with unsaved changes", () => {
  async function editing() {
    const api = mockApi(routes({}));
    const pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    const router = createAppRouter(createMemoryHistory());
    await router.push("/geraete");
    await router.isReady();
    const wrapper = mount(DevicesView, { attachTo: document.body, global: { plugins: [pinia, router] } });
    await flushPromises();
    await wrapper.get("[data-test='edit-meter:a']").trigger("click");
    await flushPromises();
    return { api, router, wrapper };
  }

  it("leaves at once without changes", async () => {
    const { router, wrapper } = await editing();
    await router.push("/exporte");
    expect(router.currentRoute.value.path).toBe("/exporte");
    wrapper.unmount();
  });

  it("asks in the dialog first; \u201eWeiter bearbeiten\u201c stays, \u201eVerwerfen\u201c leaves", async () => {
    const { router, wrapper } = await editing();
    await wrapper.get("[data-test=edit-address]").setValue("5");
    await router.push("/exporte");
    await flushPromises();
    expect(router.currentRoute.value.path).toBe("/geraete");
    expect(wrapper.get("[data-test=discard-question]").text()).toContain("Ungespeicherte Änderungen verwerfen?");
    await wrapper.get("[data-test=discard-no]").trigger("click");
    expect(instance(wrapper.get("[data-test=edit-address]").element, HTMLInputElement).value).toBe("5");
    await router.push("/exporte");
    await flushPromises();
    await wrapper.get("[data-test=discard-yes]").trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.path).toBe("/exporte");
    wrapper.unmount();
  });

  it("holds a reload of the browser while changes are unsaved", async () => {
    // only the prevention is checked: dialogs of earlier tests of this file are still mounted
    const { wrapper } = await editing();
    await wrapper.get("[data-test=edit-address]").setValue("5");
    const after = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(after);
    expect(after.defaultPrevented).toBe(true);
    wrapper.unmount();
  });
});

describe("a battery group in the list", () => {
  const GROUP = { uid: "battery_group:bank", integration: "battery_group", device_key: "bank", name: "Speicher", manufacturer: "", model: "", firmware: "", instance: "bank", orphaned: false };
  const group: Routes = {
    "GET /api/v1/devices": reply(200, { items: [GROUP] }),
    "GET /api/v1/integrations": reply(200, { items: [{ id: "bank", plugin: "battery_group", state: "running", editable: true }] }),
    "GET /api/v1/integrations/bank": reply(200, { id: "bank", revision: 7, plugin: "battery_group", settings: { hint: 5 } }),
  };

  it("leads to its view and to its own editor, and keeps the limits out of the dialog", async () => {
    const { wrapper, api } = await open(group);
    expect(wrapper.find("[data-test='group-view-battery_group:bank']").exists()).toBe(true);
    expect(wrapper.find("[data-test='group-edit-battery_group:bank']").exists()).toBe(true);
    await wrapper.get("[data-test='edit-battery_group:bank']").trigger("click");
    await flushPromises();
    expect(api.calls.some((c) => c.key === "GET /api/v1/setup/plugins")).toBe(false);
  });

  it("leads a viewer to the view only", async () => {
    asViewer = true;
    const { wrapper } = await open(group);
    expect(wrapper.find("[data-test='group-view-battery_group:bank']").exists()).toBe(true);
    expect(wrapper.find("[data-test='group-edit-battery_group:bank']").exists()).toBe(false);
  });
});

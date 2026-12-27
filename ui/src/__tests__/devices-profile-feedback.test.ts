import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import DevicesView from "../views/DevicesView.vue";
import { mockApi, reply, START, instance, bodyOf, readPath } from "./helpers";

const DEVICES = {
  items: [
    { uid: "d1", integration: "dev", instance: "a", device_key: "k1", name: "Dach", manufacturer: "Example", model: "EX", firmware: "GH1.0" },
  ],
};
const RECORD = {
  profile: "mod_tl3x",
  variant: "rtu",
  content_hash: "ab".repeat(32),
  model: "MOD 10000TL3-X",
  firmware: "GH1.0",
  confirmed_at: "2026-12-01T12:00:00Z",
  compared: ["pv_power", "grid_voltage"],
};

let attachment: string | undefined;
let link: unknown = null;
let inUse: unknown = null;
let editable = true;
let feedback: string | null = null;

async function open(state: string, record: unknown, states: unknown[] = [], entities: unknown[] = [], extra = {}) {
  const api = mockApi({
    ...extra,
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/entities": reply(200, { items: entities }),
    "GET /api/v1/states": reply(200, { items: states }),
    "GET /api/v1/integrations": reply(200, {
      items: [{ id: "a", plugin: "growatt", state: "running", profile_check_state: state, profile_check: record, attachment, link, profile_in_use: inUse, editable, feedback }],
    }),
    "GET /api/v1/ui/start": reply(200, START),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete");
  await router.isReady();
  const wrapper = mount(DevicesView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return Object.assign(wrapper, { calls: api.calls });
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
  attachment = undefined;
  link = null;
  inUse = null;
  editable = true;
  feedback = null;
});
afterEach(() => vi.unstubAllGlobals());

describe("the feedback on a profile in the list of devices", () => {
  it("is offered for a device with a profile check and not for the others", async () => {
    expect((await open("confirmed", RECORD)).find("[data-test=profile-feedback-d1]").exists()).toBe(true);
    expect((await open("not_required", null)).find("[data-test=profile-feedback-d1]").exists()).toBe(false);
  });

  it("is offered for a verified profile too, without asking for a check", async () => {
    feedback = "profile";
    inUse = { profile: "mic_min_tl_x", variant: "modbus", content_hash: "cd".repeat(32), model: "", firmware: "" };
    const wrapper = await open("not_required", null);
    const button = wrapper.get("[data-test=profile-feedback-d1]");
    expect(button.text()).toBe("Rückmeldung zum Gerät geben");
    await button.trigger("click");
    const shown = wrapper.get("[data-test=feedback-dialog]").text();
    expect(shown).not.toContain("als geprüft zu kennzeichnen");
    expect(wrapper.find("[data-device=d1] .profile").exists()).toBe(false);
    const text = wrapper.get("[data-test=feedback-preview]").text();
    expect(text).toContain("Profil: mic_min_tl_x (Variante modbus)");
    expect(text).toContain("Firmware: GH1.0"); // from the device registry
    expect(instance(wrapper.get("[data-test=feedback-verdict-works]").element, HTMLInputElement).checked).toBe(true);
  });

  it("opens a report with the profile of the record and without the name of the device", async () => {
    const wrapper = await open("confirmed", RECORD);
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    const text = wrapper.get("[data-test=feedback-preview]").text();
    expect(text).toContain("growatt");
    expect(text).toContain("mod_tl3x");
    expect(text).toContain("pv_power");
    expect(text).not.toContain("Dach");
    expect(instance(wrapper.get("[data-test=feedback-verdict-works]").element, HTMLInputElement).checked).toBe(true);
  });

  it("names how the device is attached, as the platform reports it", async () => {
    attachment = "serial";
    link = { adapter: "modbus_rtu", baudrate: 19200, bytesize: 8, parity: "E", stopbits: 1, address: "3" };
    const serial = await open("confirmed", RECORD);
    await serial.get("[data-test=profile-feedback-d1]").trigger("click");
    expect(serial.get("[data-test=feedback-preview]").text()).toContain("Anschluss: seriell");
    expect(serial.get("[data-test=feedback-preview]").text()).toContain("19200 Baud, 8E1, Adresse 3");
    attachment = undefined;
    const unknown = await open("confirmed", RECORD);
    await unknown.get("[data-test=profile-feedback-d1]").trigger("click");
    expect(unknown.get("[data-test=feedback-preview]").text()).toContain("Anschluss: unbekannt");
  });

  it("lists the measured value of a compared point as far as the device shows it", async () => {
    const entities = [{ uid: "e1", entity_id: "dev.pv", device_uid: "d1", point: "pv_power", name_text: "PV", unit: "W", measurement_class: "power" }];
    const states = [{ entity_uid: "e1", value_type: "float", value: 4200, received_at: "2026-12-03T10:00:00Z", quality: "valid" }];
    const wrapper = await open("confirmed", RECORD, states, entities);
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    const text = wrapper.get("[data-test=feedback-preview]").text();
    expect(text).toMatch(/pv_power=4200\s*W/);
    expect(text).toContain("grid_voltage=–");
  });

  it("lists every value of the device with its code and quality, not only what the row shows", async () => {
    const entities = [
      { uid: "e1", entity_id: "dev.pv", device_uid: "d1", point: "pv_power", name_text: "PV", entity_type: "sensor", unit: "W", measurement_class: "power" },
      { uid: "e2", entity_id: "dev.mode", device_uid: "d1", point: "mode", name_text: "Betriebsart", entity_type: "sensor", unit: null, measurement_class: null, value_texts: { battery: "Batterie" } },
      { uid: "e3", entity_id: "dev.fan", device_uid: "d1", point: "warning_fan_locked", name_text: "Lüfter", entity_type: "sensor", unit: null, measurement_class: null },
      { uid: "e4", entity_id: "dev.bulk", device_uid: "d1", point: "battery_bulk_voltage", name_text: "Bulk", entity_type: "sensor", unit: "V", measurement_class: null },
      { uid: "e5", entity_id: "dev.gone", device_uid: "d1", point: "never_read", name_text: "Nie", entity_type: "sensor", unit: null, measurement_class: null },
    ];
    const at = "2026-12-03T10:00:00Z";
    const states = [
      { entity_uid: "e1", value_type: "float", value: 4200, received_at: at, quality: "valid" },
      { entity_uid: "e2", value_type: "str", value: "battery", received_at: at, quality: "valid" },
      { entity_uid: "e3", value_type: "bool", value: false, received_at: at, quality: "valid" },
      { entity_uid: "e4", value_type: "float", value: 56.4, received_at: at, quality: "invalid" },
    ];
    const wrapper = await open("unconfirmed", RECORD, states, entities);
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    const text = wrapper.get("[data-test=feedback-preview]").text();
    expect(text).toMatch(/pv_power=4200\s*W\n/);
    expect(text).toContain("grid_voltage=– (not_read)");
    expect(text).toContain("Weitere gelesene Werte:");
    expect(text).toContain("mode=battery\n");
    expect(text).toContain("warning_fan_locked=false\n");
    expect(text).toMatch(/battery_bulk_voltage=56.4\s*V \(invalid\)/);
    expect(text).toContain("never_read=– (not_read)");
  });

  it("starts at does-not-work where the profile is no longer confirmed, even without a record", async () => {
    const wrapper = await open("unconfirmed", null);
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    expect(instance(wrapper.get("[data-test=feedback-verdict-fails]").element, HTMLInputElement).checked).toBe(true);
    expect(wrapper.get("[data-test=feedback-preview]").text()).toContain("growatt");
  });
});

describe("the raw data of a device in the list", () => {
  it("is fetched from the device when the dialog opens for a device that does not work", async () => {
    const wrapper = await open("unconfirmed", RECORD, [], [], {
      "GET /api/v1/devices/d1/raw-values": reply(200, { kind: "none" }),
    });
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    await flushPromises();
    expect(wrapper.calls.map((c) => c.key)).toContain("GET /api/v1/devices/d1/raw-values");
  });
});

describe("the layout of a device row", () => {
  it("has all buttons in one bar and the profile notes outside the narrow name column", async () => {
    const wrapper = await open("confirmed", RECORD);
    const row = wrapper.get("[data-device=d1]");
    expect(row.find(".actions [data-test=profile-feedback-d1]").exists()).toBe(true);
    expect(row.find(".profile [data-test=profile-check-d1]").exists()).toBe(true);
    expect(row.find(".name [data-test=profile-check-d1]").exists()).toBe(false);
  });

  it("has no profile line for a device without a profile check", async () => {
    const wrapper = await open("not_required", null);
    expect(wrapper.find("[data-device=d1] .profile").exists()).toBe(false);
  });
});

describe("checking an unverified profile from the list of devices", () => {
  const IN_USE = { profile: "mod_tl3x", variant: "modbus", content_hash: "cd".repeat(32), model: "MOD 10000TL3-X", firmware: "GH1.0" };
  const PV = [{ uid: "e1", entity_id: "dev.pv", device_uid: "d1", point: "pv_power", name_text: "PV", entity_type: "sensor", unit: "W", measurement_class: "power" }];
  const PV_STATE = [{ entity_uid: "e1", value_type: "float", value: 4200, received_at: "2026-12-13T10:00:00Z", quality: "valid" }];
  const CHECKED = { ...RECORD, profile: "mod_tl3x", variant: "modbus", compared: ["pv_power"] };
  const SAVE = {
    "POST /api/v1/setup/profile-check": reply(200, { profile_check: CHECKED }),
    "GET /api/v1/integrations/a": reply(200, { id: "a", revision: 7, integration: {} }),
    "PATCH /api/v1/integrations/a": reply(200, { ok: true, state: "running", revision: 4, restart_required: false }),
  };

  async function unconfirmed(extra = {}) {
    return unconfirmedWith(IN_USE, extra);
  }

  async function unconfirmedWith(used: unknown, extra = {}) {
    inUse = used;
    const wrapper = await open("unconfirmed", null, PV_STATE, PV, extra);
    expect(wrapper.get("[data-test=profile-feedback-d1]").text()).toBe("Profil prüfen und Rückmeldung geben");
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    await flushPromises();
    return wrapper;
  }

  it("asks first whether the device shows the same", async () => {
    const wrapper = await unconfirmed();
    expect(wrapper.find("[data-test=question-yes]").exists()).toBe(true);
    expect(wrapper.get("[data-test=question-row-pv_power]").text()).toContain("4200 W");
    // no report before the answer: a preset verdict could go out unread
    expect(wrapper.find("[data-test=feedback-dialog]").exists()).toBe(false);
  });

  it("stores the confirmation at the device on yes, and presets works", async () => {
    const wrapper = await unconfirmed(SAVE);
    await wrapper.get("[data-test=question-yes]").trigger("click");
    await flushPromises();
    expect(wrapper.calls.find((c) => c.key === "POST /api/v1/setup/profile-check")?.body).toEqual({
      plugin: "growatt",
      profile: "mod_tl3x",
      variant: "modbus",
      compared: ["pv_power"],
      model: "MOD 10000TL3-X",
      firmware: "GH1.0",
    });
    expect(wrapper.calls.find((c) => c.key === "PATCH /api/v1/integrations/a")?.body).toEqual({
      base_revision: 7, // the server refuses a change without the active revision
      changes: { profile_check: CHECKED },
    });
    expect(wrapper.find("[data-test=check-saved]").exists()).toBe(true);
    expect(wrapper.find("[data-test=question-yes]").exists()).toBe(false);
    expect(instance(wrapper.get("[data-test=feedback-verdict-works]").element, HTMLInputElement).checked).toBe(true);
  });

  it("keeps the device unconfirmed and says so when the confirmation cannot be stored", async () => {
    const wrapper = await unconfirmed({ ...SAVE, "PATCH /api/v1/integrations/a": reply(409, { error: { code: "revision_conflict" } }) });
    await wrapper.get("[data-test=question-yes]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=check-failed]").text()).toContain("nicht gespeichert");
    expect(wrapper.find("[data-test=check-saved]").exists()).toBe(false);
    expect(wrapper.find("[data-test=feedback-dialog]").exists()).toBe(true);
  });

  it("presets does-not-work on no, and closes on later", async () => {
    const wrapper = await unconfirmed();
    await wrapper.get("[data-test=question-no]").trigger("click");
    await flushPromises();
    expect(instance(wrapper.get("[data-test=feedback-verdict-fails]").element, HTMLInputElement).checked).toBe(true);
    expect(wrapper.calls.some((c) => c.key === "POST /api/v1/setup/profile-check")).toBe(false);
    const again = await unconfirmed();
    await again.get("[data-test=question-later]").trigger("click");
    await flushPromises();
    expect(again.find("[data-test=feedback-dialog]").exists()).toBe(false);
  });

  it("asks a device from the configuration file too, but stores nothing", async () => {
    inUse = IN_USE;
    editable = false;
    const wrapper = await open("unconfirmed", null, PV_STATE, PV);
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=check-from-file]").text()).toContain("Konfigurationsdatei");
    expect(wrapper.find("[data-test=feedback-dialog]").exists()).toBe(false);
    await wrapper.get("[data-test=question-yes]").trigger("click");
    await flushPromises();
    expect(wrapper.calls.some((c) => c.key === "POST /api/v1/setup/profile-check")).toBe(false);
    expect(instance(wrapper.get("[data-test=feedback-verdict-works]").element, HTMLInputElement).checked).toBe(true);
  });

  it("asks again after a changed firmware and shows the report only after the answer", async () => {
    inUse = IN_USE;
    const wrapper = await open("firmware_changed", RECORD, PV_STATE, PV);
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-test=feedback-dialog]").exists()).toBe(false);
    await wrapper.get("[data-test=question-no]").trigger("click");
    await flushPromises();
    expect(instance(wrapper.get("[data-test=feedback-verdict-fails]").element, HTMLInputElement).checked).toBe(true);
  });

  it("takes model and firmware from the device list before the device told them to the profile", async () => {
    const wrapper = await unconfirmedWith({ ...IN_USE, model: "", firmware: "" }, SAVE);
    await wrapper.get("[data-test=question-yes]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=feedback-preview]").text()).toContain("Firmware: GH1.0");
    const body = bodyOf(wrapper, "POST /api/v1/setup/profile-check");
    expect(readPath(body, "model")).toBe("EX");
    expect(readPath(body, "firmware")).toBe("GH1.0");
  });

  it("opens only the report for a device whose profile file was changed", async () => {
    inUse = IN_USE;
    const wrapper = await open("modified", null, PV_STATE, PV);
    expect(wrapper.get("[data-test=profile-feedback-d1]").text()).toBe("Rückmeldung zum Profil geben");
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    expect(wrapper.find("[data-test=question-yes]").exists()).toBe(false);
    expect(wrapper.find("[data-test=feedback-preview]").exists()).toBe(true);
  });

  it("reports a changed profile file as the device reads it, not as the old confirmation names it", async () => {
    inUse = IN_USE;
    const stale = { ...RECORD, compared: ["apparent_power_l3"] };
    const wrapper = await open("modified", stale, PV_STATE, PV);
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    await flushPromises();
    const text = wrapper.get("[data-test=feedback-preview]").text();
    expect(text).toContain("Profil lokal geändert: ja");
    expect(text).toContain("Profil: mod_tl3x (Variante modbus)");
    expect(text).toContain(`Profil-Hash: ${"cd".repeat(32)}`);
    // the old comparison was made with another file: it says nothing about this one
    expect(text).not.toContain("apparent_power_l3");
    expect(text).not.toContain("Mit Display oder App verglichen");
    expect(text).toMatch(/Gelesene Werte:\npv_power=4200\s*W/);
  });

  it("names the profile in use in the report of an unconfirmed device", async () => {
    const wrapper = await unconfirmed();
    await wrapper.get("[data-test=question-no]").trigger("click");
    await flushPromises();
    const text = wrapper.get("[data-test=feedback-preview]").text();
    expect(text).toContain("Profil: mod_tl3x (Variante modbus)");
    expect(text).toContain(`Profil-Hash: ${"cd".repeat(32)}`);
    expect(text).toContain("Modell: MOD 10000TL3-X");
    expect(text).not.toContain("Profil: unbekannt");
    expect(text).not.toContain("Profil-Hash: unbekannt");
  });

  it("asks the statistics of the last 24 hours of each value", async () => {
    const wrapper = await unconfirmed();
    await wrapper.get("[data-test=question-no]").trigger("click");
    await flushPromises();
    expect(wrapper.calls.some((c) => c.key.startsWith("GET /api/v1/statistics/dev.pv?period=hour&from="))).toBe(true);
  });
});

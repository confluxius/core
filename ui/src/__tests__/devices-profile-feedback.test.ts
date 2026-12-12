import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import DevicesView from "../views/DevicesView.vue";
import { mockApi, reply, START } from "./helpers";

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

async function open(state: string, record: unknown, states: unknown[] = [], entities: unknown[] = [], extra = {}) {
  const api = mockApi({
    ...extra,
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/entities": reply(200, { items: entities }),
    "GET /api/v1/states": reply(200, { items: states }),
    "GET /api/v1/integrations": reply(200, {
      items: [{ id: "a", plugin: "growatt", state: "running", profile_check_state: state, profile_check: record, attachment }],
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
});
afterEach(() => vi.unstubAllGlobals());

describe("the feedback on a profile in the list of devices", () => {
  it("is offered for a device with a profile check and not for the others", async () => {
    expect((await open("confirmed", RECORD)).find("[data-test=profile-feedback-d1]").exists()).toBe(true);
    expect((await open("not_required", null)).find("[data-test=profile-feedback-d1]").exists()).toBe(false);
  });

  it("opens a report with the profile of the record and without the name of the device", async () => {
    const wrapper = await open("confirmed", RECORD);
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    const text = wrapper.get("[data-test=feedback-preview]").text();
    expect(text).toContain("growatt");
    expect(text).toContain("mod_tl3x");
    expect(text).toContain("pv_power");
    expect(text).not.toContain("Dach");
    expect((wrapper.get("[data-test=feedback-verdict-works]").element as HTMLInputElement).checked).toBe(true);
  });

  it("names how the device is attached, as the platform reports it", async () => {
    attachment = "serial";
    const serial = await open("confirmed", RECORD);
    await serial.get("[data-test=profile-feedback-d1]").trigger("click");
    expect(serial.get("[data-test=feedback-preview]").text()).toContain("Anschluss: seriell");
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
    expect((wrapper.get("[data-test=feedback-verdict-fails]").element as HTMLInputElement).checked).toBe(true);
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

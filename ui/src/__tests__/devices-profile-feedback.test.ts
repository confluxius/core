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

async function open(state: string, record: unknown, states: unknown[] = [], entities: unknown[] = []) {
  mockApi({
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/entities": reply(200, { items: entities }),
    "GET /api/v1/states": reply(200, { items: states }),
    "GET /api/v1/integrations": reply(200, {
      items: [{ id: "a", plugin: "growatt", state: "running", profile_check_state: state, profile_check: record }],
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
  return wrapper;
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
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

  it("lists the measured value of a compared point as far as the device shows it", async () => {
    const entities = [{ uid: "e1", entity_id: "dev.pv", device_uid: "d1", point: "pv_power", name_text: "PV", unit: "W", measurement_class: "power" }];
    const states = [{ entity_uid: "e1", value_type: "float", value: 4200, received_at: "2026-12-03T10:00:00Z", quality: "valid" }];
    const wrapper = await open("confirmed", RECORD, states, entities);
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    const text = wrapper.get("[data-test=feedback-preview]").text();
    expect(text).toMatch(/pv_power: 4200\s*W/);
    expect(text).toContain("grid_voltage: –");
  });

  it("starts at does-not-work where the profile is no longer confirmed, even without a record", async () => {
    const wrapper = await open("unconfirmed", null);
    await wrapper.get("[data-test=profile-feedback-d1]").trigger("click");
    expect((wrapper.get("[data-test=feedback-verdict-fails]").element as HTMLInputElement).checked).toBe(true);
    expect(wrapper.get("[data-test=feedback-preview]").text()).toContain("growatt");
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

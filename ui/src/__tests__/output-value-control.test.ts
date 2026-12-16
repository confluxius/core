import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory, createRouter } from "vue-router";
import OutputControls from "../components/OutputControls.vue";
import { useDevices } from "../stores/devices";
import { useSession } from "../stores/session";
import { language } from "../text";
import { mockApi, nth, reply, instance } from "./helpers";

const DEVICE = {
  uid: "d1", integration: "x", device_key: "WR", name: "Wechselrichter", manufacturer: "X", model: "Y",
  firmware: null, instance: "inst",
};
const limits = (extra: Record<string, unknown> = {}) => ({
  minimum: "0", maximum: "2", step: "1", values: [], unit: null, ...extra,
});
const VALUE = (id: string, lim: Record<string, unknown>) => ({
  entity_id: id, point: id, entity_type: "number", action: null, writable: true, limits: lim,
});
const ITEM = (key: string, value: unknown, extra: Record<string, unknown> = {}) => ({
  device_uid: "d1", device_key: "WR", instance: "inst", key, kind: "value", editable: true,
  attached_choices: ["other"],
  settings: { allowed: true, attached: "other", confirm: false, name: "", ...extra },
  withdrawn: false, blocked: null, values: [value],
});
const ENT = (id: string, extra: Record<string, unknown> = {}) => ({
  uid: `u:${id}`, entity_id: id, device_uid: "d1", point: id, entity_type: "number", unit: null,
  measurement_class: null, name_text: "Betriebsart", ...extra,
});
const MODES = { "0": "Netz zuerst", "1": "Akku zuerst", "2": "Eigenverbrauch" };

const settle = () => vi.advanceTimersByTimeAsync(0);
let api: ReturnType<typeof mockApi>;
let wrapper: VueWrapper | null = null;

async function open(items: unknown[], entities: unknown[], extraRoutes = {}) {
  api = mockApi({
    "GET /api/v1/devices": reply(200, { items: [DEVICE] }),
    "GET /api/v1/entities": reply(200, { items: entities }),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, { items: [{ id: "inst", plugin: "x", state: "running" }] }),
    "GET /api/v1/outputs": reply(200, { control_active: true, items }),
    "POST /api/v1/commands": reply(202, { id: 7, state: "confirmed", duplicate_of: null, reason: null, retry_after: null }),
    ...extraRoutes,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = "operator";
  const devices = useDevices();
  await devices.loadAll();
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/protokoll", component: { template: "<p/>" } }] });
  const view = nth(devices.groups.flatMap((g) => g.devices), 0);
  wrapper = mount(OutputControls, { props: { device: view }, global: { plugins: [pinia, router] } });
  await settle();
  return wrapper;
}
const posts = () => api.calls.filter((c) => c.key === "POST /api/v1/commands");

beforeEach(() => {
  vi.useFakeTimers();
  language.value = "de";
  sessionStorage.clear();
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
});

describe("value outputs", () => {
  it("a choice shows the state texts and sends the code of the chosen one", async () => {
    const w = await open(
      [ITEM("mode", VALUE("nu.mode", limits()))],
      [ENT("nu.mode", { value_texts: MODES })],
    );
    const options = w.findAll("[data-test=output-mode-value] option").map((o) => o.text());
    expect(options).toEqual(["Netz zuerst", "Akku zuerst", "Eigenverbrauch"]);
    await w.get("[data-test=output-mode-value]").setValue("1");
    await w.get("[data-test=output-mode-value-send]").trigger("click");
    await settle();
    expect(posts()).toHaveLength(1);
    expect(nth(posts(), 0).body).toEqual({ entity_id: "nu.mode", setpoint: "1" });
  });

  it("an option without a text shows its raw value", async () => {
    const w = await open(
      [ITEM("mode", VALUE("nu.mode", limits({ values: ["0", "5"] })))],
      [ENT("nu.mode", { value_texts: { "0": "Aus" } })],
    );
    const options = w.findAll("[data-test=output-mode-value] option").map((o) => o.text());
    expect(options).toEqual(["Aus", "5"]);
  });

  it("a number field refuses a value outside the limits before sending", async () => {
    const w = await open(
      [ITEM("limit", VALUE("nu.limit", limits({ minimum: "0", maximum: "100", step: null, unit: "%" })))],
      [ENT("nu.limit", { name_text: "Leistungsgrenze", unit: "%" })],
    );
    const input = w.get("[data-test=output-limit-value]");
    expect(input.element.tagName).toBe("INPUT");
    await input.setValue("150");
    await w.get("[data-test=output-limit-value-send]").trigger("click");
    await settle();
    expect(posts()).toHaveLength(0);
    expect(w.get("[data-test=output-limit-value-hint]").text()).toContain("0");
    expect(w.get("[data-test=output-limit-value-hint]").text()).toContain("100");
    await input.setValue("40");
    await w.get("[data-test=output-limit-value-send]").trigger("click");
    await settle();
    expect(nth(posts(), 0).body).toEqual({ entity_id: "nu.limit", setpoint: "40" });
  });

  it("a value off the step is refused too", async () => {
    const w = await open(
      [ITEM("limit", VALUE("nu.limit", limits({ minimum: "0", maximum: "10", step: "2" })))],
      [ENT("nu.limit")],
    );
    await w.get("[data-test=output-limit-value]").setValue("3");
    await w.get("[data-test=output-limit-value-send]").trigger("click");
    await settle();
    expect(posts()).toHaveLength(0);
    expect(w.find("[data-test=output-limit-value-hint]").exists()).toBe(true);
  });

  it("a number the device holds outside the limits shows its text and fills no field", async () => {
    const state = { entity_uid: "u:nu.limit", value_type: "decimal", value: "255", received_at: "2026-12-15T10:00:00Z", quality: "valid" };
    const w = await open(
      [ITEM("limit", VALUE("nu.limit", limits({ minimum: "0", maximum: "100", step: "1", unit: "%" })))],
      [ENT("nu.limit", { name_text: "Leistungsgrenze", unit: "%", value_texts: { "255": "nicht begrenzt" } })],
      { "GET /api/v1/states": reply(200, { items: [state] }) },
    );
    expect(w.get(".state-text").text()).toBe("nicht begrenzt");
    expect(instance(w.get("[data-test=output-limit-value]").element, HTMLInputElement).value).toBe("");
    expect(w.get("[data-test=output-limit-value-send]").attributes("disabled")).toBeDefined();
  });

  it("a number the device holds inside the limits fills the field", async () => {
    const state = { entity_uid: "u:nu.limit", value_type: "decimal", value: "60", received_at: "2026-12-15T10:00:00Z", quality: "valid" };
    const w = await open(
      [ITEM("limit", VALUE("nu.limit", limits({ minimum: "0", maximum: "100", step: "1", unit: "%" })))],
      [ENT("nu.limit", { unit: "%", value_texts: { "255": "nicht begrenzt" } })],
      { "GET /api/v1/states": reply(200, { items: [state] }) },
    );
    expect(w.get(".state-text").text()).toBe("60 %");
    expect(instance(w.get("[data-test=output-limit-value]").element, HTMLInputElement).value).toBe("60");
  });

  it("the send button of a number field stays disabled until a value is entered", async () => {
    const w = await open(
      [ITEM("limit", VALUE("nu.limit", limits({ minimum: "5", maximum: "100", step: null })))],
      [ENT("nu.limit")],
    );
    const send = w.get("[data-test=output-limit-value-send]");
    expect(send.attributes("disabled")).toBeDefined();
    expect(instance(w.get("[data-test=output-limit-value]").element, HTMLInputElement).value).toBe("");
    await w.get("[data-test=output-limit-value]").setValue("20");
    expect(send.attributes("disabled")).toBeUndefined();
    expect(posts()).toHaveLength(0);
  });

  it("the controls have labels", async () => {
    const w = await open(
      [ITEM("mode", VALUE("nu.mode", limits()))],
      [ENT("nu.mode", { value_texts: MODES })],
    );
    expect(w.get("[data-test=output-mode-value]").attributes("aria-label")).toBeTruthy();
  });
});

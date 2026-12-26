import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { exportDevices } from "../stores/exports";
import { useDevices } from "../stores/devices";
import { useSession } from "../stores/session";
import { language } from "../text";
import DevicesView from "../views/DevicesView.vue";
import { defined, masterDoc, mockApi, reply, START, ZONES } from "./helpers";

const WRITE = "PUT /api/v1/config/master";
const KINDS = ["meter", "shelly", "tasmota"];

function deviceOf(plugin: string) {
  return { uid: `d-${plugin}`, integration: plugin, device_key: plugin, name: plugin, manufacturer: "", model: "", firmware: null };
}

async function open(order: string[] = [], routes: Parameters<typeof mockApi>[0] = {}, plugins = KINDS) {
  const api = mockApi({
    "GET /api/v1/devices": reply(200, { items: plugins.map(deviceOf), group_order: order }),
    "GET /api/v1/entities": reply(200, { items: [] }),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, { items: plugins.map((id) => ({ id, plugin: id, state: "running" })) }),
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/config/timezones": reply(200, ZONES),
    [WRITE]: reply(200, { ok: true, revision: 3, restart_required: false }),
    ...routes,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete");
  await router.isReady();
  const wrapper = mount(DevicesView, { attachTo: document.body, global: { plugins: [pinia, router] } });
  await flushPromises();
  const kinds = () => wrapper.findAll("fieldset.group").map((f) => f.attributes("data-plugin"));
  const rows = () => wrapper.findAll("[data-kind]").map((r) => r.attributes("data-kind"));
  const press = async (kind: string, way: "up" | "down") => {
    await wrapper.get(`[data-kind="${kind}"] .${way}`).trigger("click");
    await flushPromises();
  };
  const click = async (name: string) => {
    await wrapper.get(`[data-test='${name}']`).trigger("click");
    await flushPromises();
  };
  const written = () => api.calls.filter((c) => c.key === WRITE).map((c) => c.body);
  return { wrapper, kinds, rows, press, click, written };
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("the order of the device groups", () => {
  it("shows the groups in the stored order, the others behind them as they arrive", async () => {
    const { wrapper, kinds } = await open(["gone", "tasmota"]);
    expect(kinds()).toEqual(["tasmota", "meter", "shelly"]);
    const chips = wrapper.findAll(".chip").map((c) => c.text());
    expect(chips.findIndex((c) => c.startsWith("Tasmota"))).toBe(1);
    expect(exportDevices().map((d) => d.plugin)).toEqual(["tasmota", "meter", "shelly"]);
  });

  it("without a stored order nothing changes, also with a platform that does not send one", async () => {
    const older = reply(200, { items: KINDS.map(deviceOf) });
    expect((await open()).kinds()).toEqual(KINDS);
    expect((await open([], { "GET /api/v1/devices": older })).kinds()).toEqual(KINDS);
  });

  it("moves a group up and down and stores the order; the list follows at once", async () => {
    const { wrapper, kinds, rows, press, click, written } = await open();
    await click("order-open");
    await press("tasmota", "up");
    await press("meter", "down");
    expect(rows()).toEqual(["tasmota", "meter", "shelly"]);
    expect(kinds()).toEqual(KINDS); // not before it is saved
    await click("order-save");
    expect(written()).toEqual([{ base_revision: 2, values: { device_order: ["tasmota", "meter", "shelly"] } }]);
    expect(kinds()).toEqual(["tasmota", "meter", "shelly"]);
    expect(wrapper.find("[data-test='group-order']").exists()).toBe(false);
    expect(document.activeElement?.getAttribute("data-test")).toBe("order-open");
  });

  it("keeps the focus on the moved group, at the end on its other button", async () => {
    const { press, click, wrapper } = await open();
    await click("order-open");
    await press("tasmota", "up");
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Tasmota nach oben");
    await press("tasmota", "up");
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Tasmota nach unten");
    expect(wrapper.get("[data-kind='tasmota'] .up").attributes("disabled")).toBeDefined();
  });

  it("resets to the order of the platform and stores that there is none", async () => {
    const { rows, kinds, click, written } = await open(["tasmota", "shelly", "meter"]);
    await click("order-open");
    expect(rows()).toEqual(["tasmota", "shelly", "meter"]);
    await click("order-reset");
    expect(rows()).toEqual(KINDS);
    await click("order-save");
    expect(written()).toEqual([{ base_revision: 2, values: { device_order: [] } }]);
    expect(kinds()).toEqual(KINDS);
  });

  it("cancel and Escape store nothing", async () => {
    const { wrapper, kinds, press, click, written } = await open();
    await click("order-open");
    await press("tasmota", "up");
    await click("order-cancel");
    expect(kinds()).toEqual(KINDS);
    await click("order-open");
    await wrapper.get("[data-test='group-order']").trigger("keydown", { key: "Escape" });
    expect(wrapper.find("[data-test='group-order']").exists()).toBe(false);
    expect(written()).toEqual([]);
  });

  it("a refused or failed save keeps the chosen order and says why", async () => {
    const error = (code: string, status: number) => reply(status, { error: { code, params: {}, message: "" } });
    const owned = masterDoc({ device_order: { value: [], source: "yaml", editable: false } });
    const cases = [
      [{ [WRITE]: error("stale_revision", 409) }, "inzwischen geändert"],
      [{ [WRITE]: error("section_owned_by_yaml", 409) }, "YAML-Datei"],
      [{ [WRITE]: error("config_unavailable", 503) }, "ließ sich nicht speichern"],
      [{ "GET /api/v1/config/master": error("internal", 500) }, "ließ sich nicht speichern"],
      [{ "GET /api/v1/config/master": reply(200, owned) }, "YAML-Datei"],
    ] as const;
    for (const [routes, text] of cases) {
      const { wrapper, rows, kinds, press, click } = await open([], routes);
      await click("order-open");
      await press("shelly", "up");
      await click("order-save");
      expect(wrapper.get("[data-test='order-problem']").text()).toContain(text);
      expect(rows()).toEqual(["shelly", "meter", "tasmota"]);
      expect(kinds()).toEqual(KINDS);
      wrapper.unmount();
    }
  });

  it("a group that appears while the box is open is listed at the end", async () => {
    const { rows, press, click } = await open();
    await click("order-open");
    await press("tasmota", "up");
    const devices = useDevices();
    devices.apply({ event: "plugin", data: { instance: "eastron", plugin: "eastron", state: "running" } });
    devices.devices = [...devices.devices, { ...defined(devices.devices[0]), uid: "d-new", integration: "eastron" }];
    await flushPromises();
    expect(rows()).toEqual(["meter", "tasmota", "shelly", "eastron"]);
  });

  it("is offered only to who may change something and with more than one group", async () => {
    const { wrapper } = await open([], {}, ["meter"]);
    expect(wrapper.find("[data-test='order-open']").exists()).toBe(false);
    const viewer = await open();
    useSession().role = "viewer";
    await flushPromises();
    expect(viewer.wrapper.find("[data-test='order-open']").exists()).toBe(false);
  });
});

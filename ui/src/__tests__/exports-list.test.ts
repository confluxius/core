import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useDevices } from "../stores/devices";
import { useExports } from "../stores/exports";
import { useSession } from "../stores/session";
import { language } from "../text";
import ExportsView from "../views/ExportsView.vue";
import { delivery, EXPORT_PLUGINS, exportTarget, exportWorld } from "./exportHelpers";
import { defined, mockApi, reply, type Routes } from "./helpers";

let asViewer = false;

async function open(routes: Routes = {}) {
  const api = mockApi({ ...exportWorld(), ...routes });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  if (asViewer) useSession().role = "viewer";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/exporte");
  await router.isReady();
  const wrapper = mount(ExportsView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper, api, router };
}

const row = (wrapper: Awaited<ReturnType<typeof open>>["wrapper"], id: string) =>
  wrapper.get(`[data-test='target-${id}']`);

beforeEach(() => {
  asViewer = false;
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  useDevices().stop();
  useExports().stopPolling();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the list of the export targets", () => {
  it("names each target, its kind, its state and how many devices it gets", async () => {
    const keller = exportTarget({
      id: "keller", title: "MQTT im Keller",
      selection: { new_devices: true, devices: { "m:b": "none" } },
    });
    const ha = exportTarget({ id: "ha", plugin: "homeassistant_mqtt", connection: { peer: "x", connected: false } });
    const { wrapper } = await open({ "GET /api/v1/exports": reply(200, { revision: 7, items: [ha, keller] }) });
    const first = row(wrapper, "keller").text();
    expect(first).toContain("MQTT im Keller");
    expect(first).toContain("MQTT-Export");
    expect(first).toContain("verbunden");
    expect(first).toContain("1 von 2 Geräten"); // the orphaned device counts nowhere
    const second = row(wrapper, "ha").text();
    expect(second).toContain("ha"); // no title: the id
    expect(second).toContain("nicht verbunden");
    expect(second).toContain("2 von 2 Geräten");
    expect(row(wrapper, "keller").find("a[href='/exporte/ziel/keller']").exists()).toBe(true);
  });

  it("calls a history target that sends connected, and never one that is not connected", async () => {
    const sending = exportTarget({ id: "influx", connection: null, delivery: delivery() });
    const waiting = exportTarget({ id: "spaeter", state: null, connection: null, delivery: delivery({ state: null }) });
    const { wrapper } = await open({ "GET /api/v1/exports": reply(200, { revision: 7, items: [sending, waiting] }) });
    expect(row(wrapper, "influx").get(".status").text()).toBe("verbunden");
    expect(row(wrapper, "spaeter").get(".status").text()).toBe("läuft nicht");
    expect(row(wrapper, "spaeter").get(".status .dot").classes()).toContain("idle");
    expect(wrapper.text()).not.toContain("nicht verbunden");
  });

  it("a target without a block gets everything, one of the file says so", async () => {
    const yaml = exportTarget({ id: "datei", editable: false, selection: null, file_filter: true });
    const { wrapper } = await open({ "GET /api/v1/exports": reply(200, { revision: 7, items: [yaml] }) });
    const text = row(wrapper, "datei").text();
    expect(text).toContain("2 von 2 Geräten");
    expect(text).toContain("steht in der Konfigurationsdatei");
    expect(text).toContain("die Datei filtert zusätzlich");
  });

  it("without a target says so and offers to add one", async () => {
    const { wrapper } = await open({ "GET /api/v1/exports": reply(200, { revision: 7, items: [] }) });
    expect(wrapper.find("[data-test=exports-empty]").exists()).toBe(true);
    expect(wrapper.get("[data-test=add-export]").attributes("href")).toBe("/exporte/neu");
  });

  it("a platform without a configuration says why", async () => {
    const { wrapper } = await open({
      "GET /api/v1/exports": reply(503, { error: { code: "config_unavailable", params: {}, message: "no" } }),
    });
    expect(wrapper.get("[data-test=exports-failure]").text()).not.toBe("");
    expect(wrapper.find("[data-test=exports-empty]").exists()).toBe(false);
  });

  it("reads again every five seconds and stops when the page is left", async () => {
    vi.useFakeTimers();
    let connected = true;
    const { wrapper, api } = await open({
      "GET /api/v1/exports": () =>
        reply(200, { revision: 7, items: [exportTarget({ id: "keller", connection: { peer: "x", connected } })] }),
    });
    connected = false;
    await vi.advanceTimersByTimeAsync(5000);
    expect(row(wrapper, "keller").text()).toContain("nicht verbunden");
    wrapper.unmount();
    const before = api.calls.filter((c) => c.key === "GET /api/v1/exports").length;
    await vi.advanceTimersByTimeAsync(15000);
    expect(api.calls.filter((c) => c.key === "GET /api/v1/exports")).toHaveLength(before);
  });

  it("an answer to an earlier request replaces nothing, a newer one with a smaller revision does", async () => {
    const gates: ((r: Response) => void)[] = [];
    mockApi({ "GET /api/v1/exports": () => new Promise<Response>((done) => gates.push(done)) });
    setActivePinia(createPinia());
    useSession().token = "tok";
    const store = useExports();
    const answer = (revision: number, id: string) => reply(200, { revision, items: [exportTarget({ id })] });
    const early = store.load();
    const late = store.load();
    defined(gates[1])(answer(9, "late"));
    await late;
    defined(gates[0])(answer(10, "early"));
    await early;
    expect([store.revision, defined(store.targets[0]).id]).toEqual([9, "late"]);
    const next = store.load();
    defined(gates[2])(answer(3, "restored"));
    await next;
    expect([store.revision, defined(store.targets[0]).id]).toEqual([3, "restored"]);
  });

  it("a read that fails keeps what was there", async () => {
    let fail = false;
    mockApi({
      "GET /api/v1/exports": () =>
        fail ? reply(502) : reply(200, { revision: 7, items: [exportTarget({ id: "keller" })] }),
    });
    setActivePinia(createPinia());
    useSession().token = "tok";
    const store = useExports();
    expect(await store.load()).toBe(true);
    fail = true;
    expect(await store.load()).toBe(false);
    expect(store.targets.map((x) => x.id)).toEqual(["keller"]);
    expect(store.failure).not.toBeNull();
    fail = false;
    await store.load();
    expect(store.failure).toBeNull();
  });

  it("falls back to the id of a plugin that cannot be set up", async () => {
    mockApi({ "GET /api/v1/setup/plugins?kind=export": reply(200, EXPORT_PLUGINS) });
    setActivePinia(createPinia());
    useSession().token = "tok";
    const store = useExports();
    await store.loadPlugins();
    expect(store.pluginName("mqtt_export")).toBe("MQTT-Export");
    expect(store.pluginName("fremd")).toBe("fremd");
  });
});

describe("the list is a framed group", () => {
  it("sits in a fieldset titled with its name and count", async () => {
    const keller = exportTarget({ id: "keller", title: "MQTT im Keller" });
    const ha = exportTarget({ id: "ha", plugin: "homeassistant_mqtt", connection: { peer: "x", connected: false } });
    const { wrapper } = await open({ "GET /api/v1/exports": reply(200, { revision: 7, items: [ha, keller] }) });
    const frame = wrapper.get("fieldset.group");
    expect(frame.get("legend").text()).toContain("Exportziele");
    expect(frame.get("legend .n").text()).toBe("2");
    expect(frame.find("ul.list").exists()).toBe(true);
  });

  it("an empty list shows the hint and no frame", async () => {
    const { wrapper } = await open({ "GET /api/v1/exports": reply(200, { revision: 7, items: [] }) });
    expect(wrapper.find("fieldset").exists()).toBe(false);
    expect(wrapper.find("[data-test=exports-empty]").exists()).toBe(true);
  });
});

describe("a viewer cannot add export targets", () => {
  it("sees the list without the button, an operator with it", async () => {
    asViewer = true;
    const viewer = await open();
    expect(viewer.wrapper.find("[data-test=add-export]").exists()).toBe(false);
    expect(viewer.wrapper.find("[data-test='target-keller']").exists()).toBe(true);
    asViewer = false;
    const operator = await open();
    expect(operator.wrapper.find("[data-test=add-export]").exists()).toBe(true);
  });
});

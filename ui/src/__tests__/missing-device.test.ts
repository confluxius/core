import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useSubmission } from "../stores/submission";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { kindOfUnit } from "../stores/submission";
import MissingDeviceView from "../views/MissingDeviceView.vue";
import { mockApi, reply, START } from "./helpers";

const CAPTURE = "POST /api/v1/setup/submission/capture";
const CHECK = "POST /api/v1/setup/submission/check";
const DELETE = "DELETE /api/v1/setup/submission/d1";
const TAKEN = reply(200, { draft: "d1", snapshots: 1, state: "unchecked", replaced: [] });
const PORTS = {
  ports: [
    { device: "COM1", path: "/dev/serial/by-id/free", vendor_id: null, product_id: null, serial: null, description: "USB", busy: null },
    { device: "COM2", path: "/dev/serial/by-id/bus", vendor_id: null, product_id: null, serial: null, description: "RS485", busy: "resource:bus" },
  ],
};

type Routes = Parameters<typeof mockApi>[0];

function routes(extra: Routes = {}): Routes {
  return {
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/system/ports": reply(200, PORTS),
    [CAPTURE]: TAKEN,
    [CHECK]: reply(200, { ok: true }),
    [DELETE]: reply(204),
    ...extra,
  };
}

async function open(extra: Routes = {}) {
  const api = mockApi(routes(extra));
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete/fehlt");
  await router.isReady();
  const wrapper = mount(MissingDeviceView, { global: { plugins: [pinia, router] }, attachTo: document.body });
  await flushPromises();
  return { wrapper, api, router, store: useSubmission() };
}

const next = (w: VueWrapper) => w.get<HTMLButtonElement>("[data-test=wizard-next]");
const captureButton = (w: VueWrapper) => w.get<HTMLButtonElement>("[data-test=capture]");

async function click(w: VueWrapper, test: string) {
  await w.get(`[data-test='${test}']`).trigger("click");
  await flushPromises();
}

async function fill(w: VueWrapper, test: string, value: string) {
  await w.get(`[data-test='${test}']`).setValue(value);
}

async function toLink(w: VueWrapper) {
  await fill(w, "manufacturer", "Acme");
  await fill(w, "model", "Meter 5");
  await click(w, "wizard-next");
}

async function toCapture(w: VueWrapper, connection = "modbus_tcp") {
  await toLink(w);
  await w.get(`[data-test=connection-${connection}]`).setValue(true);
  if (connection === "modbus_tcp") {
    await fill(w, "host", "192.168.1.20");
    await fill(w, "range-start-0", "100");
    await fill(w, "range-count-0", "20");
  }
  await click(w, "wizard-next");
}

async function reading(w: VueWrapper, name: string, value: string, unit = "") {
  await fill(w, "reading-name-0", name);
  await fill(w, "reading-value-0", value);
  await fill(w, "reading-unit-0", unit);
}

const sent = (api: ReturnType<typeof mockApi>, key = CAPTURE) => api.calls.filter((c) => c.key === key);

let mounted: VueWrapper | null = null;
beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
  document.body.innerHTML = "";
});
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

async function started(extra: Routes = {}) {
  const opened = await open(extra);
  mounted = opened.wrapper;
  return opened;
}

describe("a missing device", () => {
  it("is offered where a device is added, and opens its own page", async () => {
    mockApi({ ...routes(), "GET /api/v1/setup/plugins": reply(200, { items: [] }), "GET /api/v1/config/master": reply(404), "GET /api/v1/integrations": reply(200, { items: [] }) });
    const pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    const router = createAppRouter(createMemoryHistory());
    await router.push("/geraete/neu");
    const wrapper = mount(AddDeviceView, { global: { plugins: [pinia, router] } });
    await flushPromises();
    await click(wrapper, "kind-missing");
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("missing-device"));
    wrapper.unmount();
  });

  it("is not for a viewer", async () => {
    mockApi(routes());
    setActivePinia(createPinia());
    const session = useSession();
    session.token = "tok";
    session.role = "viewer";
    const router = createAppRouter(createMemoryHistory());
    await router.push("/geraete/fehlt");
    expect(router.currentRoute.value.name).toBe("devices");
  });

  it("needs manufacturer and model, then a kind of connection, then a capture", async () => {
    const { wrapper } = await started();
    expect(next(wrapper).element.disabled).toBe(true);
    await fill(wrapper, "manufacturer", "Acme");
    await fill(wrapper, "model", "  ");
    expect(next(wrapper).element.disabled).toBe(true);
    await fill(wrapper, "model", "Meter 5");
    await click(wrapper, "wizard-next");
    expect(next(wrapper).element.disabled).toBe(true);
    await wrapper.get("[data-test=connection-modbus_tcp]").setValue(true);
    await fill(wrapper, "host", "192.168.1.20");
    await click(wrapper, "wizard-next");
    expect(next(wrapper).element.disabled).toBe(true);
    await click(wrapper, "capture");
    expect(next(wrapper).element.disabled).toBe(false);
    await click(wrapper, "wizard-next");
    expect(wrapper.find("[data-test=capture]").exists()).toBe(true); // the second one
    expect(next(wrapper).element.disabled).toBe(false); // never required
  });

  it("sends a Modbus TCP capture with the values as typed", async () => {
    const { wrapper, api } = await started();
    await toCapture(wrapper);
    await fill(wrapper, "capture-label", "ruhig");
    await reading(wrapper, "Bezug", "230,2", "kWh");
    await click(wrapper, "capture");
    expect(sent(api)[0]?.body).toEqual({
      draft: null,
      connection: "modbus_tcp",
      label: "ruhig",
      readings: [{ name: "Bezug", value: "230,2", unit: "kWh", kind: "counter" }],
      params: { host: "192.168.1.20", port: 502, unit: 1, ranges: [{ table: "holding", start: 100, count: 20 }], sunspec: true },
    });
    // cleared for the next one, the parameters stay
    expect(wrapper.get<HTMLInputElement>("[data-test=reading-value-0]").element.value).toBe("");
    expect(wrapper.get<HTMLInputElement>("[data-test=capture-label]").element.value).toBe("");
  });

  it("sends a Modbus RTU capture only with the confirmation, on a free port", async () => {
    const { wrapper, api } = await started();
    await toLink(wrapper);
    await wrapper.get("[data-test=connection-modbus_rtu]").setValue(true);
    expect(wrapper.get<HTMLInputElement>("[data-test=port-COM2]").element.disabled).toBe(true);
    await wrapper.get("[data-test=port-COM1]").setValue(true);
    expect(next(wrapper).element.disabled).toBe(true);
    expect(wrapper.get("[data-test=link-problem]").text()).toContain("niemand");
    await wrapper.get("[data-test=sole-master]").setValue(true);
    await click(wrapper, "wizard-next");
    await click(wrapper, "capture");
    expect(sent(api)[0]?.body).toMatchObject({
      connection: "modbus_rtu",
      params: { device: "/dev/serial/by-id/free", baudrate: 9600, bytesize: 8, parity: "N", stopbits: 1, unit: 1, ranges: [], sunspec: true, sole_master: true },
    });
  });

  it("sends the addresses and the login of an HTTP device", async () => {
    const { wrapper, api, store } = await started();
    await toLink(wrapper);
    await wrapper.get("[data-test=connection-http]").setValue(true);
    await fill(wrapper, "url-0", "http://192.168.1.30/status");
    await fill(wrapper, "username", "admin");
    const password = wrapper.get<HTMLInputElement>("[data-test=password]");
    expect(password.element.type).toBe("password");
    await password.setValue("geheim");
    await click(wrapper, "wizard-next");
    await click(wrapper, "capture");
    expect(sent(api)[0]?.body).toMatchObject({ params: { urls: ["http://192.168.1.30/status"], username: "admin", password: "geheim" } });
    store.reset();
    expect(JSON.stringify(store.params)).not.toContain("geheim");
  });

  it("disables the capture for a half filled reading and drops an empty one", async () => {
    const { wrapper, api } = await started();
    await toCapture(wrapper);
    await fill(wrapper, "reading-name-0", "Leistung");
    expect(captureButton(wrapper).element.disabled).toBe(true);
    expect(wrapper.find("[data-test=capture-problem]").exists()).toBe(true);
    await fill(wrapper, "reading-name-0", "");
    expect(captureButton(wrapper).element.disabled).toBe(false);
    expect(wrapper.find("[data-test=no-readings]").exists()).toBe(true);
    await click(wrapper, "add-reading");
    await fill(wrapper, "reading-name-1", "Leistung");
    await fill(wrapper, "reading-value-1", "5");
    await fill(wrapper, "reading-unit-1", "W");
    await click(wrapper, "capture");
    expect((sent(api)[0]?.body as { readings: unknown[] }).readings).toEqual([{ name: "Leistung", value: "5", unit: "W", kind: "power" }]);
  });

  it("adds further captures to the same draft, at most three", async () => {
    let count = 0;
    const { wrapper, api } = await started({
      [CAPTURE]: () => reply(200, { draft: "d1", snapshots: ++count, state: "unchecked", replaced: [] }),
    });
    await toCapture(wrapper);
    await click(wrapper, "capture");
    await click(wrapper, "wizard-next");
    await click(wrapper, "capture");
    expect((sent(api)[1]?.body as { draft: string }).draft).toBe("d1");
    await click(wrapper, "capture");
    expect(captureButton(wrapper).element.disabled).toBe(true);
  });

  it("starts the captures again when the draft is gone, keeping what was typed", async () => {
    let calls = 0;
    const gone = reply(404, { error: { code: "unknown_draft", params: {}, message: "gone" } });
    const { wrapper, api, store } = await started({ [CAPTURE]: () => (++calls === 2 ? gone.clone() : TAKEN.clone()) });
    await toCapture(wrapper);
    await click(wrapper, "capture");
    await click(wrapper, "wizard-next");
    await reading(wrapper, "Bezug", "7", "kWh");
    await click(wrapper, "capture");
    expect(store.steps[store.step]).toBe("capture");
    expect(next(wrapper).element.disabled).toBe(true);
    expect(wrapper.get("[data-test=missing-error]").text()).not.toContain("gone");
    expect(store.facts.manufacturer).toBe("Acme");
    expect(store.params.host).toBe("192.168.1.20");
    expect(wrapper.get<HTMLInputElement>("[data-test=reading-value-0]").element.value).toBe("7");
    await click(wrapper, "capture");
    expect((sent(api)[2]?.body as { draft: null }).draft).toBeNull();
  });

  it.each(["unknown", "other"])("skips the capture for %s: it goes on to the preview with an empty capture", async (choice) => {
    const PREVIEW = "POST /api/v1/setup/submission/preview";
    const { wrapper, api, store } = await started({
      [PREVIEW]: reply(200, { filename: "a.json", text: "{}", view: "", state: "checked", replaced: [], has_readings: false, captures: [] }),
    });
    await toLink(wrapper);
    await wrapper.get(`[data-test=connection-${choice}]`).setValue(true);
    expect(wrapper.find("[data-test=plate-hints]").exists()).toBe(choice === "unknown");
    expect(store.steps).toEqual(["device", "link", "preview", "save"]);
    store.readings[0]!.name = "Leistung";
    store.readings[0]!.value = "3";
    await click(wrapper, "wizard-next");
    expect(sent(api)).toHaveLength(1);
    expect(sent(api)[0]?.body).toMatchObject({ connection: "other", params: {}, readings: [] });
    expect(store.steps[store.step]).toBe("preview");
    await click(wrapper, "wizard-back");
    await click(wrapper, "wizard-next");
    expect(sent(api)).toHaveLength(1);
  });

  it("stays on the connection step and says why when the empty capture fails", async () => {
    const { wrapper, store } = await started({ [CAPTURE]: reply(500, { error: { code: "internal", params: {}, message: "x" } }) });
    await toLink(wrapper);
    await wrapper.get("[data-test=connection-unknown]").setValue(true);
    await click(wrapper, "wizard-next");
    expect(store.steps[store.step]).toBe("link");
    expect(wrapper.find("[data-test=missing-error]").exists()).toBe(true);
  });

  it("asks before a change of the connection throws the captures away", async () => {
    const { wrapper, api, store } = await started();
    await toCapture(wrapper);
    await click(wrapper, "capture");
    await click(wrapper, "wizard-back");
    await wrapper.get("[data-test=connection-http]").setValue(true);
    expect(store.connection).toBe("modbus_tcp");
    await click(wrapper, "confirm-cancel");
    expect(wrapper.get<HTMLInputElement>("[data-test=connection-modbus_tcp]").element.checked).toBe(true);
    expect(sent(api, DELETE)).toHaveLength(0);
    await wrapper.get("[data-test=connection-http]").setValue(true);
    await click(wrapper, "confirm-ok");
    expect(store.connection).toBe("http");
    expect(store.draft).toBeNull();
    expect(sent(api, DELETE)).toHaveLength(1);
  });

  it("discards the draft on cancel", async () => {
    const { wrapper, api, router } = await started();
    await toCapture(wrapper);
    await click(wrapper, "capture");
    await click(wrapper, "wizard-cancel");
    expect(sent(api, DELETE)).toHaveLength(1);
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("devices"));
  });

  it("discards a draft that arrives after the person has left", async () => {
    let answer: (r: Response) => void = () => {};
    const { wrapper, api } = await started({ [CAPTURE]: () => new Promise<Response>((done) => (answer = done)) });
    await toCapture(wrapper);
    await captureButton(wrapper).trigger("click");
    await click(wrapper, "wizard-cancel");
    answer(TAKEN.clone());
    await flushPromises();
    expect(sent(api, DELETE)).toHaveLength(1);
  });

  it("asks for the preview with the facts that were typed", async () => {
    const PREVIEW = "POST /api/v1/setup/submission/preview";
    const { wrapper, api, store } = await started({ [PREVIEW]: reply(200, { filename: "a.json", text: "{}", view: "", state: "checked", replaced: [], has_readings: false, captures: [] }) });
    await toCapture(wrapper);
    await click(wrapper, "capture");
    await store.loadPreview();
    expect(sent(api, PREVIEW)[0]?.body).toEqual({ draft: "d1", facts: { manufacturer: "Acme", model: "Meter 5" }, edits: { words: [], captures: [] } });
    expect(store.preview?.filename).toBe("a.json");
  });
});

describe("the order on the page", () => {
  /** Whether `first` stands above `second`. */
  const above = (w: VueWrapper, first: string, second: string) =>
    Boolean(w.get(first).element.compareDocumentPosition(w.get(second).element) & Node.DOCUMENT_POSITION_FOLLOWING);

  it("asks for the values first, and has the capture button in the row with the others", async () => {
    const { wrapper } = await started();
    await toCapture(wrapper);
    expect(wrapper.find(".wizard .actions [data-test=capture]").exists()).toBe(true);
    expect(above(wrapper, "[data-test=reading-name-0]", "[data-test=capture-label]")).toBe(true);
    expect(above(wrapper, "[data-test=capture-label]", "[data-test=capture]")).toBe(true);
    expect(wrapper.get(".wizard .body").text()).toContain("1. ");
  });

  it("shows a refusal next to the buttons, below what was entered", async () => {
    const refused = reply(422, { error: { code: "address_not_allowed", params: {}, message: "x" } });
    const { wrapper } = await started({ [CAPTURE]: refused });
    await toCapture(wrapper);
    await click(wrapper, "capture");
    expect(above(wrapper, "[data-test=capture-label]", "[data-test=missing-error]")).toBe(true);
  });

  it.each([
    ["https://192.168.1.30/status", "https://"],
    ["192.168.1.30/status", "http://"],
  ])("says at the address %s already what is wrong with it", async (url, named) => {
    const { wrapper } = await started();
    await toLink(wrapper);
    await wrapper.get("[data-test=connection-http]").setValue(true);
    expect(wrapper.find("[data-test=url-problem]").exists()).toBe(false);
    await fill(wrapper, "url-0", url);
    expect(wrapper.get("[data-test=url-problem]").text()).toContain(named);
    expect(next(wrapper).element.disabled).toBe(true);
    await fill(wrapper, "url-0", "http://192.168.1.30/status");
    expect(wrapper.find("[data-test=url-problem]").exists()).toBe(false);
    expect(next(wrapper).element.disabled).toBe(false);
  });

  it("says that only devices of the own network can be captured", async () => {
    const { wrapper } = await started();
    await toLink(wrapper);
    await wrapper.get("[data-test=connection-http]").setValue(true);
    expect(wrapper.get("[data-test=url-help]").text()).toContain("Internet");
  });
});

describe("the remark", () => {
  it("is asked for in the first step and goes out with the facts", async () => {
    const { wrapper, store } = await started();
    await wrapper.get("[data-test=note]").setValue("Wasserkocher war an");
    expect(store.facts.note).toBe("Wasserkocher war an");
  });
});

describe("the check when leaving the connection step", () => {
  async function atTcp(extra: Routes = {}) {
    const opened = await started(extra);
    await toLink(opened.wrapper);
    await opened.wrapper.get("[data-test=connection-modbus_tcp]").setValue(true);
    await fill(opened.wrapper, "host", "192.168.1.20");
    return opened;
  }

  it("reads the device with the typed settings before it goes on, and only once for the same settings", async () => {
    const { wrapper, api, store } = await atTcp();
    await click(wrapper, "wizard-next");
    expect(sent(api, CHECK)).toHaveLength(1);
    expect(sent(api, CHECK)[0]?.body).toEqual({
      connection: "modbus_tcp",
      params: { host: "192.168.1.20", port: 502, unit: 1, ranges: [], sunspec: true },
    });
    expect(store.steps[store.step]).toBe("capture");
    await click(wrapper, "wizard-back");
    await click(wrapper, "wizard-next");
    expect(sent(api, CHECK)).toHaveLength(1);
    await click(wrapper, "wizard-back");
    await fill(wrapper, "host", "192.168.1.21");
    await click(wrapper, "wizard-next");
    expect(sent(api, CHECK)).toHaveLength(2);
  });

  it("says that it is checking while it waits for the device", async () => {
    let answer: (r: Response) => void = () => {};
    const { wrapper } = await atTcp({ [CHECK]: () => new Promise<Response>((done) => (answer = done)) });
    await click(wrapper, "wizard-next");
    expect(wrapper.find("[data-test=link-checking]").exists()).toBe(true);
    answer(reply(200, { ok: true }));
    await flushPromises();
    expect(wrapper.find("[data-test=link-checking]").exists()).toBe(false);
  });

  it("stays and shows why when the device cannot be read", async () => {
    const refused = reply(422, { error: { code: "no_answer", params: {}, message: "x" } });
    const { wrapper, api, store } = await atTcp({ [CHECK]: refused });
    await click(wrapper, "wizard-next");
    expect(store.steps[store.step]).toBe("link");
    expect(wrapper.get("[data-test=missing-error]").text()).toContain("nicht geantwortet");
    await click(wrapper, "wizard-next"); // a failure is not remembered: it is asked again
    expect(sent(api, CHECK)).toHaveLength(2);
  });

  it("shows a refused login of a web device before the values are typed", async () => {
    const refused = reply(422, { error: { code: "login_refused", params: {}, message: "x" } });
    const { wrapper, store } = await started({ [CHECK]: refused });
    await toLink(wrapper);
    await wrapper.get("[data-test=connection-http]").setValue(true);
    await fill(wrapper, "url-0", "http://192.168.1.30/status");
    await fill(wrapper, "username", "admin");
    await click(wrapper, "wizard-next");
    expect(store.steps[store.step]).toBe("link");
    expect(wrapper.get("[data-test=missing-error]").text()).toContain("Anmeldung abgelehnt");
  });

  it.each(["unknown", "other"])("asks nothing of %s", async (choice) => {
    const { wrapper, api } = await started();
    await toLink(wrapper);
    await wrapper.get(`[data-test=connection-${choice}]`).setValue(true);
    await click(wrapper, "wizard-next");
    expect(sent(api, CHECK)).toHaveLength(0);
  });

  it("separates what sends by itself from what answers only to requests", async () => {
    const { wrapper } = await started();
    await toLink(wrapper);
    const label = (choice: string) => wrapper.get(`[data-test=connection-${choice}]`).element.closest("label")!.textContent ?? "";
    expect(label("serial_listen")).toContain("Sendet von selbst");
    expect(label("serial_request")).toContain("Antwortet nur auf Anfragen");
    await wrapper.get("[data-test=connection-serial_listen]").setValue(true);
    expect(wrapper.get("[data-test=listen-help]").text()).toContain("sendet nichts");
    expect(wrapper.find("[data-test=request-help]").exists()).toBe(false);
    expect(wrapper.find("[data-test=baudrate]").exists()).toBe(false);
    await wrapper.get("[data-test=connection-serial_request]").setValue(true);
    const help = wrapper.get("[data-test=request-help]").text();
    expect(help).toContain("sendet nichts");
    expect(help).toContain("Ein anderes Gerät");
    expect(help).toContain("Weiß ich nicht");
    expect(wrapper.find("[data-test=listen-help]").exists()).toBe(false);
    for (const test of ["baudrate", "bytesize", "parity", "stopbits"]) expect(wrapper.find(`[data-test=${test}]`).exists()).toBe(true);
    expect(wrapper.find("[data-test=sole-master]").exists()).toBe(false);
  });

  it("listens with the settings of the device that only answers, and asks it nothing first", async () => {
    const { wrapper, api } = await started();
    await toLink(wrapper);
    await wrapper.get("[data-test=connection-serial_request]").setValue(true);
    await wrapper.get("[data-test=port-COM1]").setValue(true);
    await fill(wrapper, "baudrate", "19200");
    await wrapper.get("[data-test=parity]").setValue("E");
    await click(wrapper, "wizard-next");
    expect(sent(api, CHECK)).toHaveLength(0);
    await click(wrapper, "capture");
    expect(sent(api)[0]?.body).toMatchObject({
      connection: "serial_listen",
      params: { device: "/dev/serial/by-id/free", settings: { baudrate: 19200, bytesize: 8, parity: "E", stopbits: 1 } },
    });
  });

  it("needs the baud rate for a device that only answers, and says so", async () => {
    const { wrapper } = await started();
    await toLink(wrapper);
    await wrapper.get("[data-test=connection-serial_request]").setValue(true);
    await wrapper.get("[data-test=port-COM1]").setValue(true);
    await fill(wrapper, "baudrate", "");
    expect(next(wrapper).element.disabled).toBe(true);
    expect(wrapper.get("[data-test=link-problem]").text()).toContain("Baudrate");
    await fill(wrapper, "baudrate", "9600");
    expect(next(wrapper).element.disabled).toBe(false);
  });

  it("sends only the port for a device that sends by itself, which is listened to with the usual settings", async () => {
    const { wrapper, api } = await started();
    await toLink(wrapper);
    await wrapper.get("[data-test=connection-serial_listen]").setValue(true);
    await wrapper.get("[data-test=port-COM1]").setValue(true);
    await click(wrapper, "wizard-next");
    await click(wrapper, "capture");
    expect(sent(api)[0]?.body).toMatchObject({ connection: "serial_listen", params: { device: "/dev/serial/by-id/free" } });
    expect((sent(api)[0]?.body as { params: Record<string, unknown> }).params).not.toHaveProperty("settings");
  });

  it("asks nothing of a reading head, which is only listened to", async () => {
    const { wrapper, api, store } = await started();
    await toLink(wrapper);
    await wrapper.get("[data-test=connection-serial_listen]").setValue(true);
    await wrapper.get("[data-test=port-COM1]").setValue(true);
    await click(wrapper, "wizard-next");
    expect(sent(api, CHECK)).toHaveLength(0);
    expect(store.steps[store.step]).toBe("capture");
  });
});

describe("a capture the device refused", () => {
  it("shows the refused login as an error and stays on the capture step", async () => {
    const refused = reply(422, { error: { code: "login_refused", params: {}, message: "x" } });
    const { wrapper, store } = await started({ [CAPTURE]: refused });
    await toLink(wrapper);
    await wrapper.get("[data-test=connection-http]").setValue(true);
    await fill(wrapper, "url-0", "http://192.168.1.30/status");
    await click(wrapper, "wizard-next");
    await click(wrapper, "capture");
    expect(wrapper.get("[data-test=missing-error]").text()).toContain("Anmeldung abgelehnt");
    expect(store.taken).toBe(0);
  });
});

describe("what the page explains", () => {
  it.each([
    ["Wh", "counter"],
    ["kWh", "counter"],
    ["m³", "counter"],
    ["M3", "counter"],
    ["L", "counter"],
    ["kW", "power"],
    ["W", "power"],
    ["V", "other"],
    ["°C", "other"],
  ])("takes the unit %s for a %s", (unit, kind) => {
    expect(kindOfUnit(unit)).toBe(kind);
  });

  it("names the kinds of a reading so that they explain themselves", async () => {
    const { wrapper } = await started();
    await toCapture(wrapper);
    const options = wrapper.get("[data-test=reading-kind-0]").findAll("option").map((o) => o.text());
    expect(options).toEqual(["Zählerstand (steigt nur)", "Leistung", "Anderer Wert (Spannung, Strom, Temperatur …)"]);
  });

  it("says in a few words what the SunSpec search is, next to its box", async () => {
    const { wrapper } = await started();
    await toLink(wrapper);
    await wrapper.get("[data-test=connection-modbus_tcp]").setValue(true);
    const help = wrapper.get("[data-test=sunspec-help]").text();
    expect(help).toContain("Standard");
    expect(help).toContain("nur lesend");
    expect(help).toContain("angehakt lassen");
  });
});

describe("the connection step checks what the capture needs", () => {
  async function atLink(connection: string) {
    const opened = await started();
    await toLink(opened.wrapper);
    await opened.wrapper.get(`[data-test=connection-${connection}]`).setValue(true);
    return opened;
  }
  const problem = (w: VueWrapper) => w.find("[data-test=link-problem]");

  it("says what is missing and does not go on without the address of a Modbus TCP device", async () => {
    const { wrapper } = await atLink("modbus_tcp");
    expect(next(wrapper).element.disabled).toBe(true);
    expect(problem(wrapper).text()).toContain("Adresse");
    await fill(wrapper, "host", "192.168.1.20");
    expect(next(wrapper).element.disabled).toBe(false);
    expect(problem(wrapper).exists()).toBe(false);
  });

  it("asks for a register range or the SunSpec search, and for a range filled in completely", async () => {
    const { wrapper } = await atLink("modbus_tcp");
    await fill(wrapper, "host", "192.168.1.20");
    await wrapper.get("[data-test=sunspec]").setValue(false);
    expect(next(wrapper).element.disabled).toBe(true);
    expect(problem(wrapper).text()).toContain("Registerbereich");
    await fill(wrapper, "range-start-0", "100");
    expect(next(wrapper).element.disabled).toBe(true);
    expect(problem(wrapper).text()).toContain("Registerbereich");
    await fill(wrapper, "range-count-0", "10");
    expect(next(wrapper).element.disabled).toBe(false);
  });

  it("asks for an address of a web interface and points to the way without capturing", async () => {
    const { wrapper } = await atLink("http");
    expect(next(wrapper).element.disabled).toBe(true);
    expect(problem(wrapper).text()).toContain("Adresse");
    expect(wrapper.get("[data-test=link-skip]").text()).toContain("Weiß ich nicht");
  });

  it("has nothing to check when the connection is unknown", async () => {
    const { wrapper } = await atLink("unknown");
    expect(next(wrapper).element.disabled).toBe(false);
    expect(problem(wrapper).exists()).toBe(false);
    expect(wrapper.find("[data-test=link-skip]").exists()).toBe(false);
  });
});

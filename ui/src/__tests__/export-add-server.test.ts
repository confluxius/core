/** Adding a target at an HTTP server (InfluxDB): the same wizard, other requests and texts. */
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { createMemoryHistory, RouterView, type Router } from "vue-router";
import de from "../locales/de.json";
import en from "../locales/en.json";
import { createAppRouter } from "../router";
import { useDevices } from "../stores/devices";
import { useExports } from "../stores/exports";
import { useExportWizard } from "../stores/exportWizard";
import { useSession } from "../stores/session";
import { language } from "../text";
import AddExportView from "../views/AddExportView.vue";
import { EXPORT_PLUGINS, exportWorld, SERVER_PLUGIN } from "./exportHelpers";
import { mockApi, reply } from "./helpers";

const TEST = "POST /api/v1/setup/test";
const ADD = "POST /api/v1/integrations";
const refused = (status: number, code: string, body = {}) =>
  reply(status, { error: { code, params: {}, message: "FROM THE API" }, ...body });
const created = () => reply(201, { ok: true, state: "running", revision: 8, restart_required: false });
const finding = (field: string, code: string) => ({
  path: ["integrations", 0, "settings", field], code, params: {}, message: `M ${code}`, hint: `H ${code}`,
});
const passed = () => reply(200, { ok: true, problem: null });

let mounted: VueWrapper | null = null;
let router: Router;

async function open(routes: Record<string, unknown> = {}) {
  const api = mockApi({
    ...exportWorld([]),
    "GET /api/v1/setup/plugins?kind=export": reply(200, { items: [...EXPORT_PLUGINS.items, SERVER_PLUGIN] }),
    [TEST]: passed,
    [ADD]: created,
    ...routes,
  } as never);
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  router = createAppRouter(createMemoryHistory());
  await router.push("/exporte/neu");
  await router.isReady();
  const Host = defineComponent({
    render: () => h(RouterView, null, {
      default: () => (router.currentRoute.value.name === "export-new" ? h(AddExportView) : h("p", "anderswo")),
    }),
  });
  mounted = mount(Host, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper: mounted, api };
}

type Wrapper = VueWrapper;
const settle = async () => {
  await flushPromises();
  await vi.dynamicImportSettled();
  await flushPromises();
};
const find = (w: Wrapper, name: string) => w.find(`[data-test='${name}']`);
const get = (w: Wrapper, name: string) => w.get(`[data-test='${name}']`);
const click = async (w: Wrapper, name: string) => {
  await get(w, name).trigger("click");
  await settle();
};
const disabled = (w: Wrapper, name: string) => (get(w, name).element as HTMLButtonElement).disabled;
const type = (w: Wrapper, name: string, value: string) => get(w, name).setValue(value);
const field = async (w: Wrapper, name: string, value: string) => {
  await w.get(`#sf-${name}`).setValue(value);
  await flushPromises();
};
const has = (w: Wrapper, name: string) => w.find(`#sf-${name}`).exists();
const sent = (api: ReturnType<typeof mockApi>, key: string) => api.calls.filter((c) => c.key === key).map((c) => c.body);

const KIND = "export-kind-influxdb_export";
async function toServer(w: Wrapper) {
  await click(w, KIND);
}
/** A complete version 1 target without a login. */
async function fill(w: Wrapper) {
  await type(w, "export-name", "Influx Haus");
  await type(w, "net-host", "192.168.1.20");
  await field(w, "version", "1");
  await field(w, "database", "confluxius");
}
const RESOURCE = { kind: "http", host: "192.168.1.20", port: 8086 };

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  useDevices().stop();
  useExports().stopPolling();
  vi.unstubAllGlobals();
});

describe("adding a target at a server", () => {
  it("offers a server target and asks for no access of the connection", async () => {
    const { wrapper } = await open();
    await toServer(wrapper);
    expect(wrapper.text()).toContain("Wie erreicht confluxius den Server?");
    expect(wrapper.text()).toContain("Adresse des Servers");
    expect(wrapper.text()).not.toContain("Broker");
    expect(find(wrapper, "net-username").exists()).toBe(false);
    expect(find(wrapper, "net-password").exists()).toBe(false);
    expect(get(wrapper, "net-port").attributes("placeholder")).toBe("8086");
    // nothing of a version until one is chosen, and no empty "advanced"
    expect([has(wrapper, "version"), has(wrapper, "database"), has(wrapper, "token")]).toEqual([true, false, false]);
    expect(find(wrapper, "export-advanced").exists()).toBe(false);
  });

  it("tests and adds a version 1 target with exactly what applies", async () => {
    const { wrapper, api } = await open();
    await toServer(wrapper);
    await fill(wrapper);
    await click(wrapper, "test-broker");
    const settings = { version: 1, database: "confluxius" };
    expect(sent(api, TEST)).toStrictEqual([{ plugin: "influxdb_export", resource: RESOURCE, settings }]);
    expect(get(wrapper, "test-ok").text()).toBe(
      "Der Server hat eine leere Schreibanfrage angenommen. Dabei wurde nichts gespeichert.",
    );
    await click(wrapper, "wizard-next");
    expect(wrapper.text()).toContain("Gesendet wird nur, was die Historie speichert.");
    const store = useExportWizard();
    await click(wrapper, "create-export");
    expect(sent(api, ADD)).toStrictEqual([{
      base_revision: 7,
      integration: {
        id: "influx_haus", plugin: "influxdb_export", title: "Influx Haus",
        connection: { resource: "influx_haus_server" }, settings,
        export_selection: { new_devices: true, devices: {} },
      },
      resource: { id: "influx_haus_server", ...RESOURCE },
    }]);
    expect(router.currentRoute.value.path).toBe("/exporte/ziel/influx_haus");
    expect(store.settings).toEqual({});
  });

  it("drops what belongs to the other version", async () => {
    const { wrapper, api } = await open();
    await toServer(wrapper);
    await fill(wrapper);
    await field(wrapper, "username", "confluxius");
    await field(wrapper, "password", "geheim-123");
    await field(wrapper, "version", "2");
    expect([has(wrapper, "database"), has(wrapper, "password")]).toEqual([false, false]);
    await field(wrapper, "org", "zuhause");
    await field(wrapper, "bucket", "werte");
    await field(wrapper, "token", "abc123");
    await click(wrapper, "test-broker");
    const settings = { version: 2, org: "zuhause", bucket: "werte", token: "abc123" };
    expect((sent(api, TEST)[0] as { settings: unknown }).settings).toStrictEqual(settings);
    await click(wrapper, "wizard-next");
    await click(wrapper, "create-export");
    expect((sent(api, ADD)[0] as { integration: { settings: unknown } }).integration.settings).toStrictEqual(settings);
    expect(JSON.stringify(sent(api, ADD))).not.toContain("geheim-123");
  });

  it("waits with the test until the required fields are filled", async () => {
    const { wrapper } = await open();
    await toServer(wrapper);
    await type(wrapper, "export-name", "Influx");
    await type(wrapper, "net-host", "192.168.1.20");
    expect(disabled(wrapper, "test-broker")).toBe(true);
    await field(wrapper, "version", "1");
    expect(disabled(wrapper, "test-broker")).toBe(true);
    await field(wrapper, "database", "confluxius");
    expect(disabled(wrapper, "test-broker")).toBe(false);
    expect(disabled(wrapper, "wizard-next")).toBe(true);
  });

  it("refuses a password without a user name", async () => {
    const { wrapper } = await open();
    await toServer(wrapper);
    await fill(wrapper);
    await field(wrapper, "password", "geheim-123");
    expect(wrapper.text()).toContain("Zu einem Passwort gehört ein Benutzername.");
    expect(disabled(wrapper, "test-broker")).toBe(true);
    await field(wrapper, "username", "confluxius");
    expect(disabled(wrapper, "test-broker")).toBe(false);
  });

  it("a changed setting voids the test, and so does a late answer", async () => {
    let answer: (r: Response) => void = () => undefined;
    let hold = false;
    const { wrapper } = await open({
      [TEST]: () => (hold ? new Promise<Response>((done) => (answer = done)) : passed()),
    });
    await toServer(wrapper);
    await fill(wrapper);
    await click(wrapper, "test-broker");
    expect(find(wrapper, "test-ok").exists()).toBe(true);
    await field(wrapper, "database", "andere");
    expect(find(wrapper, "test-ok").exists()).toBe(false);
    expect(disabled(wrapper, "wizard-next")).toBe(true);
    hold = true;
    await get(wrapper, "test-broker").trigger("click");
    await field(wrapper, "database", "noch_eine");
    answer(passed());
    await settle();
    expect(find(wrapper, "test-ok").exists()).toBe(false);
    expect(disabled(wrapper, "wizard-next")).toBe(true);
  });

  const invalid = () =>
    reply(200, { ok: false, problem: "invalid_settings", issues: [finding("retention_policy", "pattern")] });

  it("puts findings of the test at their fields and offers no way around", async () => {
    const { wrapper } = await open({ [TEST]: invalid });
    await toServer(wrapper);
    await fill(wrapper);
    await click(wrapper, "test-broker");
    expect((get(wrapper, "export-advanced").element as HTMLDetailsElement).open).toBe(true);
    expect(get(wrapper, "error-retention_policy").text()).toBe("M pattern H pattern");
    for (const name of ["test-problem", "anyway", "test-ok"]) expect(find(wrapper, name).exists()).toBe(false);
    expect(disabled(wrapper, "wizard-next")).toBe(true);
  });

  it("shows a finding without a field of the page below the test", async () => {
    const { wrapper } = await open({
      [TEST]: () => reply(200, { ok: false, problem: "invalid_settings", issues: [finding("include", "unknown_key")] }),
    });
    await toServer(wrapper);
    await fill(wrapper);
    await click(wrapper, "test-broker");
    expect(get(wrapper, "create-failure").text()).toContain("Diese Einstellung ist nicht bekannt");
    expect(find(wrapper, "anyway").exists()).toBe(false);
  });

  it("leaves no finding behind when the advanced part goes", async () => {
    const { wrapper } = await open({ [TEST]: invalid });
    await toServer(wrapper);
    await fill(wrapper);
    await click(wrapper, "test-broker");
    await field(wrapper, "version", "2");
    expect(find(wrapper, "export-advanced").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("M pattern");
    expect(useExportWizard().fieldErrors).toEqual({});
  });

  it("brings the advanced part back closed", async () => {
    const { wrapper } = await open();
    await toServer(wrapper);
    await fill(wrapper);
    const details = () => get(wrapper, "export-advanced").element as HTMLDetailsElement;
    // as by a click: the event comes by itself a moment later, after the page has heard it
    const heard = new Promise((done) => details().addEventListener("toggle", done, { once: true }));
    details().open = true;
    await heard;
    await flushPromises();
    await field(wrapper, "version", "2");
    expect(find(wrapper, "export-advanced").exists()).toBe(false);
    await field(wrapper, "version", "1");
    expect(details().open).toBe(false);
  });

  it("going back and choosing again does not skip the test", async () => {
    const { wrapper } = await open({ [TEST]: invalid });
    await toServer(wrapper);
    await fill(wrapper);
    await click(wrapper, "test-broker");
    await click(wrapper, "wizard-back");
    await toServer(wrapper);
    await fill(wrapper);
    expect(disabled(wrapper, "wizard-next")).toBe(true);
  });

  const PROBLEMS = ["unreachable", "auth_required", "auth_failed", "not_allowed", "unknown_target", "not_recognized"];

  it.each(PROBLEMS)("says what the server answered: %s, and can be passed over", async (problem) => {
    const { wrapper } = await open({ [TEST]: () => reply(200, { ok: false, problem }) });
    await toServer(wrapper);
    await fill(wrapper);
    await click(wrapper, "test-broker");
    const key = `exports.test.problem.server.${problem}`;
    expect(get(wrapper, "test-problem").text()).toBe((de as Record<string, string>)[key]);
    expect((en as Record<string, string>)[key]).toBeTruthy();
    expect(wrapper.text()).not.toContain("Broker");
    expect(disabled(wrapper, "wizard-next")).toBe(true);
    await click(wrapper, "anyway");
    expect(find(wrapper, "create-export").exists()).toBe(true);
  });

  it("names the version where a login is refused", () => {
    expect((de as Record<string, string>)["exports.test.problem.server.auth_failed"]).toContain("Version");
  });

  it.each([
    [409, "resource_busy", "Unter dieser Adresse und diesem Port gibt es schon eine Verbindung"],
    [422, "own_port", "Tragen Sie den Port der InfluxDB ein."],
    [422, "address_not_allowed", "Der Server muss im Heimnetz liegen"],
  ])("puts a refusal about the address at the address: %s %s", async (status, code, text) => {
    const { wrapper } = await open({ [ADD]: () => refused(status as number, code as string) });
    await toServer(wrapper);
    await fill(wrapper);
    await click(wrapper, "test-broker");
    await click(wrapper, "wizard-next");
    await click(wrapper, "create-export");
    expect(get(wrapper, "net-host-error").text()).toContain(text);
    // what the platform refuses has not passed
    expect(find(wrapper, "test-ok").exists()).toBe(false);
    expect(disabled(wrapper, "wizard-next")).toBe(true);
    expect((get(wrapper, "net-host").element as HTMLInputElement).value).toBe("192.168.1.20");
    expect((wrapper.get("#sf-database").element as HTMLInputElement).value).toBe("confluxius");
  });

  it("ends the passed test where a setting is refused at adding", async () => {
    const { wrapper } = await open({
      [ADD]: () => refused(422, "invalid", { issues: [finding("database", "pattern")] }),
    });
    await toServer(wrapper);
    await fill(wrapper);
    await click(wrapper, "test-broker");
    await click(wrapper, "wizard-next");
    await click(wrapper, "create-export");
    expect(get(wrapper, "error-database").text()).toBe("M pattern H pattern");
    expect(find(wrapper, "test-ok").exists()).toBe(false);
    expect(disabled(wrapper, "wizard-next")).toBe(true);
  });

  it("speaks of access data, not of a password, when they cannot be stored", async () => {
    const { wrapper } = await open({ [ADD]: () => refused(503, "secret_store_unavailable") });
    await toServer(wrapper);
    await fill(wrapper);
    await click(wrapper, "test-broker");
    await click(wrapper, "wizard-next");
    await click(wrapper, "create-export");
    expect(get(wrapper, "create-failure").text()).toContain("lassen sich die Zugangsdaten jetzt nicht speichern");
  });

  it("keeps no secret outside the wizard", async () => {
    const { wrapper } = await open();
    await toServer(wrapper);
    await fill(wrapper);
    await field(wrapper, "version", "2");
    await field(wrapper, "org", "zuhause");
    await field(wrapper, "bucket", "werte");
    await field(wrapper, "token", "tok-geheim");
    await click(wrapper, "test-broker");
    expect(JSON.stringify([{ ...localStorage }, { ...sessionStorage }])).not.toContain("tok-geheim");
    expect(router.currentRoute.value.fullPath).not.toContain("tok-geheim");
    await click(wrapper, "wizard-cancel");
    expect(JSON.stringify(useExportWizard().settings)).toBe("{}");
  });
});

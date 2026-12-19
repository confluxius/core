import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { attachment, masterDoc, mockApi, nth, reply, sentBody, SETUP_METER, SETUP_SCHUECO, SETUP_SHELLY, START, defined, instance, isSentIntegration, isSentTest, shaped } from "./helpers";

const SHELLY_FORM = [
  {
    key: "main",
    title: "Abfrage",
    fields: [
      {
        name: "interval_seconds",
        kind: "number",
        required: false,
        default: 10,
        minimum: 1,
        maximum: 3600,
        choices: [],
        label: "Abfrageintervall (s)",
        help: "",
        secret: false,
        visible_when: null,
      },
    ],
  },
];
const WEATHER_PRESETS = [
  { key: "de", label: "Deutschland", host: "api.example.de", port: null, tls: true },
  { key: "ch", label: "Schweiz", host: "api.example.ch", port: 8443, tls: true },
];

function plugins(extra: unknown[] = []) {
  return {
    items: [
      { id: "meter", name: "Zähler", description: "Optischer Lesekopf", form: [], suggested_roles: {}, setup: SETUP_METER },
      { id: "schueco_inverter", name: "Schüco", form: [], suggested_roles: {}, setup: SETUP_SCHUECO, profiles: [] },
      { id: "shelly", name: "Shelly", form: SHELLY_FORM, suggested_roles: {}, setup: SETUP_SHELLY },
      { id: "ohne_wizard", name: "Unsichtbar", form: [], suggested_roles: {} },
      ...extra,
    ],
  };
}

const GOOD = { ok: true, problem: null, state: "ok", device: {}, identity: { model: "Plus 1PM" }, entities: [], items: [] };
const PORTS = { ports: [] };
const CREATED = reply(201, { ok: true, state: "running", revision: 3, restart_required: false });

function base(extra: Record<string, Response> = {}, list = plugins()): Record<string, Response> {
  return {
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, list),
    "GET /api/v1/system/ports": reply(200, PORTS),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
    ...extra,
  };
}

async function open(extra: Record<string, Response> = {}, list = plugins()) {
  const api = mockApi(base(extra, list));
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete/neu");
  await router.isReady();
  const wrapper = mount(AddDeviceView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper, api, wizard: useWizard() };
}

type W = ReturnType<typeof mount>;

async function click(wrapper: W, selector: string) {
  await wrapper.get(selector).trigger("click");
  await flushPromises();
}

async function toNetwork(wrapper: W) {
  await click(wrapper, "[data-test=kind-shelly]");
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("the wizard is built from the plugin declaration", () => {
  it("offers a card for each plugin with a declaration and none for one without", async () => {
    const { wrapper } = await open();
    for (const id of ["meter", "schueco_inverter", "shelly"]) {
      expect(wrapper.find(`[data-test=kind-${id}]`).exists()).toBe(true);
    }
    expect(wrapper.find("[data-test=kind-ohne_wizard]").exists()).toBe(false);
    expect(wrapper.get("[data-test=kind-meter]").text()).toContain("Optischer Lesekopf");
  });

  it("takes the steps from the declaration", async () => {
    const { wizard, wrapper } = await open();
    await click(wrapper, "[data-test=kind-meter]");
    expect(wizard.steps).toEqual(["kind", "connection", "detect", "name", "summary"]);
    wizard.reset();
    await click(wrapper, "[data-test=wizard-cancel]").catch(() => undefined);
    wizard.choosePlugin("schueco_inverter");
    expect(wizard.steps).toEqual(["kind", "connection", "address", "test", "name", "summary"]);
    wizard.choosePlugin("shelly");
    expect(wizard.steps).toEqual(["kind", "connection", "form:main", "test", "name", "summary"]);
  });

  it("shows the title of the plugin's own form step in the step bar", async () => {
    const { wrapper } = await open();
    await toNetwork(wrapper);
    expect(wrapper.get(".steps").text()).toContain("Abfrage");
  });

  it("asks nothing about the connection where there is nothing to choose", async () => {
    const list = plugins([
      {
        id: "wetter",
        name: "Wetter",
        form: [],
        suggested_roles: {},
        setup: { attachment: attachment("network", { presets: [WEATHER_PRESETS[0]] }), steps: ["name"] },
      },
      {
        id: "intern",
        name: "Intern",
        form: [],
        suggested_roles: {},
        setup: { attachment: attachment("none"), steps: ["connection", "name"] },
      },
    ]);
    const { wizard } = await open({}, list);
    wizard.choosePlugin("wetter");
    expect(wizard.steps).toEqual(["kind", "name", "summary"]);
    expect(wizard.preset).toBe("de");
    wizard.choosePlugin("intern");
    expect(wizard.steps).toEqual(["kind", "name", "summary"]);
  });
});

describe("a network device", () => {
  it("asks for address, port (default 80) and access", async () => {
    const { wrapper } = await open();
    await toNetwork(wrapper);
    expect(instance(wrapper.get("[data-test=net-port]").element, HTMLInputElement).placeholder).toBe("80");
    expect(wrapper.find("[data-test=net-username]").exists()).toBe(true);
    expect(instance(wrapper.get("[data-test=net-password]").element, HTMLInputElement).type).toBe("password");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    await wrapper.get("[data-test=net-host]").setValue("192.168.1.30");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
    await wrapper.get("[data-test=net-port]").setValue("99999");
    expect(wrapper.find("[data-test=net-port-bad]").exists()).toBe(true);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
  });

  it("asks for no access data when the plugin does not need it", async () => {
    const list = plugins([
      {
        id: "offen",
        name: "Offen",
        form: [],
        suggested_roles: {},
        setup: { attachment: attachment("network", { default_port: 8080 }), steps: ["connection", "name"] },
      },
    ]);
    const { wrapper } = await open({}, list);
    await click(wrapper, "[data-test=kind-offen]");
    expect(wrapper.find("[data-test=net-username]").exists()).toBe(false);
    expect(wrapper.find("[data-test=net-password]").exists()).toBe(false);
  });

  it("sends the test as an http resource, the password only to the test and to create", async () => {
    const { wrapper, api, wizard } = await open({
      "POST /api/v1/setup/test": reply(200, GOOD),
      "GET /api/v1/setup/resources?kind=http": reply(200, { items: [] }),
      "POST /api/v1/integrations": CREATED,
    });
    await toNetwork(wrapper);
    await wrapper.get("[data-test=net-host]").setValue("192.168.1.30");
    await wrapper.get("[data-test=net-username]").setValue("admin");
    await wrapper.get("[data-test=net-password]").setValue("geheim");
    await click(wrapper, "[data-test=wizard-next]"); // form:main
    expect(wrapper.text()).toContain("Abfrageintervall");
    await click(wrapper, "[data-test=wizard-next]"); // test
    const test = defined(api.calls.find((c) => c.key === "POST /api/v1/setup/test"));
    expect(test.body).toEqual({
      plugin: "shelly",
      settings: {},
      resource: { kind: "http", host: "192.168.1.30", port: 80, username: "admin", password: "geheim" },
    });
    await click(wrapper, "[data-test=wizard-next]"); // name
    await click(wrapper, "[data-test=wizard-next]"); // summary
    expect(wrapper.get("[data-test=summary]").text()).not.toContain("geheim");
    await click(wrapper, "[data-test=create]");
    const created = sentBody(api, "POST /api/v1/integrations", isSentIntegration);
    expect(created.resource).toMatchObject({ kind: "http", adapter: "http", host: "192.168.1.30", password: "geheim" });
    expect(created.integration.connection).toEqual({ resource: created.resource?.id });
    // reset after success; it follows the change of page, which loads the page first
    await vi.waitFor(() => expect(wizard.step).toBe(0));
    const everything = JSON.stringify([...Object.entries(localStorage), ...Object.entries(sessionStorage)]);
    expect(everything).not.toContain("geheim");
  });

  it("explains a refused address in plain words and keeps the wizard open", async () => {
    const refused = reply(422, {
      error: { code: "address_not_allowed", params: {}, message: "Diese Adresse liegt nicht im Heimnetz." },
    });
    const { wrapper } = await open({ "POST /api/v1/setup/test": refused });
    await toNetwork(wrapper);
    await wrapper.get("[data-test=net-host]").setValue("8.8.8.8");
    await click(wrapper, "[data-test=wizard-next]");
    await click(wrapper, "[data-test=wizard-next]");
    expect(wrapper.get("[data-test=wizard-error]").text()).toContain("Heimnetz");
    expect(wrapper.find("[data-test=create-anyway]").exists()).toBe(false);
  });

  it("names the problem of a failed test and offers no create-anyway", async () => {
    const failed = reply(200, { ...GOOD, ok: false, problem: "auth_required", entities: [] });
    const { wrapper } = await open({ "POST /api/v1/setup/test": failed });
    await toNetwork(wrapper);
    await wrapper.get("[data-test=net-host]").setValue("192.168.1.30");
    await click(wrapper, "[data-test=wizard-next]");
    await click(wrapper, "[data-test=wizard-next]");
    expect(wrapper.get("[data-test=test-problem]").text()).toContain("Passwort");
    expect(wrapper.find("[data-test=create-anyway]").exists()).toBe(false);
    expect(wrapper.find("[data-test=retry-test]").exists()).toBe(true);
  });

  it("tests again after the address or the password changed", async () => {
    const { wrapper, api } = await open({ "POST /api/v1/setup/test": reply(200, GOOD) });
    await toNetwork(wrapper);
    await wrapper.get("[data-test=net-host]").setValue("192.168.1.30");
    await click(wrapper, "[data-test=wizard-next]");
    await click(wrapper, "[data-test=wizard-next]");
    const tests = () => api.calls.filter((c) => c.key === "POST /api/v1/setup/test");
    expect(tests()).toHaveLength(1);
    await click(wrapper, "[data-test=wizard-back]");
    await click(wrapper, "[data-test=wizard-back]");
    await wrapper.get("[data-test=net-host]").setValue("192.168.1.99");
    await click(wrapper, "[data-test=wizard-next]");
    await click(wrapper, "[data-test=wizard-next]");
    expect(tests()).toHaveLength(2);
    expect(shaped(nth(tests(), 1).body, isSentTest).resource.host).toBe("192.168.1.99");
    await click(wrapper, "[data-test=wizard-back]");
    await click(wrapper, "[data-test=wizard-back]");
    await wrapper.get("[data-test=net-password]").setValue("neu");
    await click(wrapper, "[data-test=wizard-next]");
    await click(wrapper, "[data-test=wizard-next]");
    expect(tests()).toHaveLength(3);
  });

  it("sends the default port too, so that the test and the running device use the same one", async () => {
    const { wrapper, api } = await open({ "POST /api/v1/setup/test": reply(200, GOOD) });
    await toNetwork(wrapper);
    await wrapper.get("[data-test=net-host]").setValue("192.168.1.30");
    await click(wrapper, "[data-test=wizard-next]");
    await click(wrapper, "[data-test=wizard-next]");
    const body = sentBody(api, "POST /api/v1/setup/test", isSentTest);
    expect(body.resource.port).toBe(80);
  });

  it("shows a spinner while the test runs", async () => {
    let release: (value: Response) => void = () => undefined;
    const pending = new Promise<Response>((resolve) => (release = resolve));
    const { wrapper } = await open({});
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init: RequestInit = {}) => {
        const key = `${init.method ?? "GET"} ${url}`;
        if (key === "POST /api/v1/setup/test") return pending;
        const found = base()[key];
        if (!found) throw new Error(`unexpected ${key}`);
        return found.clone();
      }),
    );
    await toNetwork(wrapper);
    await wrapper.get("[data-test=net-host]").setValue("192.168.1.30");
    await click(wrapper, "[data-test=wizard-next]");
    await click(wrapper, "[data-test=wizard-next]");
    expect(wrapper.find("[data-test=testing]").exists()).toBe(true);
    release(reply(200, GOOD));
    await flushPromises();
    expect(wrapper.find("[data-test=testing]").exists()).toBe(false);
  });

  it("starts empty for the next device: password, address and settings are gone", async () => {
    const { wizard } = await open();
    wizard.choosePlugin("shelly");
    wizard.host = "192.168.1.30";
    wizard.password = "geheim";
    wizard.settings = { interval_seconds: 5 };
    wizard.choosePlugin("meter");
    expect([wizard.host, wizard.password, wizard.settings]).toEqual(["", "", {}]);
    wizard.choosePlugin("shelly");
    wizard.password = "noch-eins";
    wizard.reset();
    expect(wizard.password).toBe("");
    expect(wizard.host).toBe("");
  });
});

describe("a plugin with several ways to connect", () => {
  const several = plugins([
    {
      id: "mehrfach",
      name: "Mehrfach",
      form: [],
      suggested_roles: {},
      setup: { attachment: attachment("serial", { kinds: ["serial", "network"], adapter: "http" }), steps: ["connection", "name"] },
    },
  ]);

  it("asks the way first and then shows the matching input", async () => {
    const { wrapper } = await open({}, several);
    await click(wrapper, "[data-test=kind-mehrfach]");
    expect(wrapper.find("[data-test=net-host]").exists()).toBe(false);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    await wrapper.get("[data-test=attachment-network]").setValue(true);
    expect(wrapper.find("[data-test=net-host]").exists()).toBe(true);
  });
});

describe("a service with presets", () => {
  const weather = (presets: typeof WEATHER_PRESETS) =>
    plugins([
      {
        id: "wetter",
        name: "Wetter",
        kind: "service",
        form: [],
        suggested_roles: {},
        setup: { attachment: attachment("network", { adapter: "http", presets }), steps: ["connection", "test", "name"] },
      },
    ]);

  it("lets the person choose between two presets by their names and sends the choice", async () => {
    const { wrapper, api } = await open({ "POST /api/v1/setup/test": reply(200, GOOD) }, weather(WEATHER_PRESETS));
    await click(wrapper, "[data-test=kind-wetter]");
    expect(wrapper.text()).toContain("Schweiz");
    expect(wrapper.find("[data-test=net-host]").exists()).toBe(false);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    await wrapper.get("[data-test=preset-ch]").setValue(true);
    await click(wrapper, "[data-test=wizard-next]");
    const test = defined(api.calls.find((c) => c.key === "POST /api/v1/setup/test"));
    expect(test.body).toEqual({ plugin: "wetter", settings: {}, preset: "ch" });
  });

  it("says that the service answered, not a device", async () => {
    const one = weather([nth(WEATHER_PRESETS, 0)]);
    const { wrapper } = await open({ "POST /api/v1/setup/test": reply(200, GOOD) }, one);
    await click(wrapper, "[data-test=kind-wetter]");
    await flushPromises();
    expect(wrapper.text()).toContain("Der Dienst hat geantwortet.");
    expect(wrapper.text()).not.toContain("Das Gerät hat geantwortet.");
  });

  it("does not ask when there is exactly one preset", async () => {
    const one = weather([nth(WEATHER_PRESETS, 0)]);
    const { wrapper, api, wizard } = await open({ "POST /api/v1/setup/test": reply(200, GOOD) }, one);
    await click(wrapper, "[data-test=kind-wetter]");
    expect(wizard.steps).toEqual(["kind", "test", "name", "summary"]);
    expect(defined(api.calls.find((c) => c.key === "POST /api/v1/setup/test")).body).toEqual({
      plugin: "wetter",
      settings: {},
      preset: "de",
    });
  });
});

describe("the form step of a plugin", () => {
  it("shows the fields, and a required field without default blocks the next step", async () => {
    const needy = {
      id: "streng",
      name: "Streng",
      form: [
        {
          key: "main",
          title: "Angaben",
          fields: [
            { ...nth(SHELLY_FORM, 0).fields[0], name: "standort", kind: "string", required: true, default: null, label: "Standort" },
            { ...nth(SHELLY_FORM, 0).fields[0], name: "geheim", kind: "string", secret: true, label: "Schlüssel" },
            { ...nth(SHELLY_FORM, 0).fields[0], name: "nur_wenn", kind: "string", label: "Zusatz", visible_when: { standort: "x" } },
          ],
        },
      ],
      suggested_roles: {},
      setup: { attachment: attachment("none"), steps: ["form:main", "name"] },
    };
    const { wrapper } = await open({}, plugins([needy]));
    await click(wrapper, "[data-test=kind-streng]");
    expect(wrapper.text()).toContain("Standort");
    expect(wrapper.find("#sf-nur_wenn").exists()).toBe(false);
    expect(instance(wrapper.get("#sf-geheim").element, HTMLInputElement).type).toBe("password");
    expect(instance(wrapper.get("#sf-geheim").element, HTMLInputElement).value).toBe("");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    await wrapper.get("#sf-standort").setValue("x");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
    expect(wrapper.find("#sf-nur_wenn").exists()).toBe(true);
  });

  it("a required field that is hidden does not block the next step", async () => {
    const planes = {
      id: "flaechen",
      name: "Flächen",
      form: [
        {
          key: "main",
          title: "Flächen",
          fields: [
            { ...nth(SHELLY_FORM, 0).fields[0], name: "kwp1", kind: "number", required: true, default: null, label: "Fläche 1" },
            { ...nth(SHELLY_FORM, 0).fields[0], name: "zwei", kind: "boolean", default: false, label: "Weitere Fläche" },
            { ...nth(SHELLY_FORM, 0).fields[0], name: "kwp2", kind: "number", required: true, default: null, label: "Fläche 2", visible_when: { zwei: true } },
          ],
        },
      ],
      suggested_roles: {},
      setup: { attachment: attachment("none"), steps: ["form:main", "name"] },
    };
    const { wrapper } = await open({}, plugins([planes]));
    await click(wrapper, "[data-test=kind-flaechen]");
    await wrapper.get("#sf-kwp1").setValue("4");
    expect(wrapper.find("#sf-kwp2").exists()).toBe(false);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
    await wrapper.get("#sf-zwei").setValue(true);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeDefined();
    await wrapper.get("#sf-kwp2").setValue("3");
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
  });

  it("the values of hidden fields are not sent to the test", async () => {
    const planes = {
      id: "flaechen",
      name: "Flächen",
      form: [
        {
          key: "main",
          title: "Flächen",
          fields: [
            { ...nth(SHELLY_FORM, 0).fields[0], name: "kwp1", kind: "number", required: true, default: null, label: "Fläche 1" },
            { ...nth(SHELLY_FORM, 0).fields[0], name: "zwei", kind: "boolean", default: false, label: "Weitere Fläche" },
            { ...nth(SHELLY_FORM, 0).fields[0], name: "kwp2", kind: "number", required: true, default: null, label: "Fläche 2", visible_when: { zwei: true } },
          ],
        },
      ],
      suggested_roles: {},
      setup: { attachment: attachment("none"), steps: ["form:main", "test", "name"] },
    };
    const { wrapper, api } = await open({ "POST /api/v1/setup/test": reply(200, GOOD) }, plugins([planes]));
    await click(wrapper, "[data-test=kind-flaechen]");
    await wrapper.get("#sf-kwp1").setValue("4");
    await wrapper.get("#sf-zwei").setValue(true);
    await wrapper.get("#sf-kwp2").setValue("3");
    await wrapper.get("#sf-zwei").setValue(false);
    await click(wrapper, "[data-test=wizard-next]");

    const sent = defined(api.calls.find((c) => c.key === "POST /api/v1/setup/test")).body;
    expect(sent).toEqual({ plugin: "flaechen", settings: { kwp1: 4, zwei: false }, resource: null });
  });
});

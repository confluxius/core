import { flushPromises } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import { attachment, masterDoc, mockApi, reply, START } from "./helpers";

// A second meter of one data logger: the same address, so the same http resource, with the number
// of the meter as its address. Only a plugin that allows it (`shared`) uses a connection twice.
const meter = (number: number) => ({
  key: `zaehler_${number}`,
  manufacturer: "EMLOG",
  model: `Emlog meter ${number}`,
  variants: [{ name: "http", defaults: { address: number } }],
});

function plugin(id: string, shared: boolean) {
  return {
    id,
    name: id,
    form: [],
    suggested_roles: {},
    setup: {
      attachment: attachment("network", { adapter: "http", default_port: 80, auth: true, shared }),
      steps: ["profile", "connection", "test", "name"],
    },
    profiles: [meter(1), meter(2)],
  };
}
const CREATED = reply(201, { ok: true, state: "running", revision: 3, restart_required: false });
let created: { integration: Record<string, any>; resource?: Record<string, any> } | null = null;

function routes(httpItems: unknown[], extra: Record<string, Response> = {}) {
  created = null;
  return mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, { items: [plugin("emlog", true), plugin("shelly", false)] }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
    "GET /api/v1/setup/resources?kind=http": reply(200, { items: httpItems }),
    "POST /api/v1/integrations": (init: RequestInit) => {
      created = JSON.parse(String(init.body));
      return CREATED.clone();
    },
    ...extra,
  });
}

async function wizardFor(id: string, host: string, port: number | null = null, profile = "zaehler_2") {
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const wizard = useWizard();
  await wizard.loadPlugins();
  wizard.choosePlugin(id);
  wizard.chooseProfile(profile);
  wizard.host = host;
  if (port !== null) wizard.port = String(port);
  wizard.name = "Zähler 2";
  await flushPromises();
  return wizard;
}

const AT = { id: "emlog_net", host: "192.168.1.9", port: 80, adapter: "http", tls: false };

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("a second meter at the address of a data logger", () => {
  it("takes the number of the meter from the profile as its address", async () => {
    routes([]);
    const wizard = await wizardFor("emlog", "192.168.1.9");
    expect(wizard.address).toBe(2);
  });

  it("recognises the connection that is there, before the test", async () => {
    routes([AT]);
    const wizard = await wizardFor("emlog", "192.168.1.9");
    await wizard.matchHttpResource();
    expect(wizard.httpShared).toBe("emlog_net");
    expect(wizard.existingResource).toBe(""); // the test still has to run
  });

  it("uses that connection with the address of the meter and creates none", async () => {
    routes([AT]);
    const wizard = await wizardFor("emlog", "192.168.1.9");
    await wizard.matchHttpResource();
    expect((await wizard.create()).ok).toBe(true);
    expect(created?.integration.connection).toEqual({ resource: "emlog_net", address: 2 });
    expect(created?.resource).toBeUndefined();
  });

  it("compares the host without case and with the port the person typed", async () => {
    routes([{ id: "logger", host: "Emlog.local", port: 8080, adapter: "http", tls: false }]);
    const wizard = await wizardFor("emlog", "emlog.LOCAL", 8080);
    await wizard.matchHttpResource();
    await wizard.create();
    expect(created?.integration.connection).toEqual({ resource: "logger", address: 2 });
    expect(created?.resource).toBeUndefined();
  });

  it("forgets the connection when the host changes", async () => {
    routes([AT]);
    const wizard = await wizardFor("emlog", "192.168.1.9");
    await wizard.matchHttpResource();
    wizard.host = "192.168.1.10";
    await flushPromises();
    expect(wizard.httpShared).toBe("");
  });

  it("makes a connection of its own at another address, another port or another adapter", async () => {
    for (const other of [{ host: "192.168.1.10" }, { port: 8080 }, { adapter: "influx" }]) {
      routes([{ ...AT, ...other }]);
      const wizard = await wizardFor("emlog", "192.168.1.9");
      await wizard.matchHttpResource();
      await wizard.create();
      expect(created?.resource?.host).toBe("192.168.1.9");
      expect(created?.integration.connection.resource).toBe("zaehler_2_net");
    }
  });
});

describe("a plugin that does not allow a shared connection", () => {
  it("never asks for the connections and creates its own, whatever is there", async () => {
    // an unexpected request would fail: the list of http connections is not asked
    mockApi({
      "GET /api/v1/ui/start": reply(200, START),
      "GET /api/v1/setup/plugins": reply(200, { items: [plugin("shelly", false)] }),
      "GET /api/v1/config/master": reply(200, masterDoc()),
      "GET /api/v1/integrations": reply(200, { items: [] }),
      "POST /api/v1/integrations": (init: RequestInit) => {
        created = JSON.parse(String(init.body));
        return CREATED.clone();
      },
    });
    const wizard = await wizardFor("shelly", "192.168.1.9");
    await wizard.matchHttpResource();
    expect(wizard.httpShared).toBe("");
    await wizard.create();
    expect(created?.resource?.host).toBe("192.168.1.9");
  });
});

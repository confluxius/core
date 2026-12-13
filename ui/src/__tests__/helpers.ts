import { vi } from "vitest";

export function reply(status: number, body?: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** The entry at the index; a missing one fails the test here with a clear message, not later with a TypeError. */
export function nth<T>(list: readonly T[], index: number): T {
  const found = list[index];
  if (found === undefined) throw new Error(`no entry at index ${index}, the list has ${list.length}`);
  return found;
}

/** One value in a sent body; the tests look at these fields only. */
export interface SentValue {
  key: string;
  name: string;
  topic?: string;
  path?: string;
  type?: string;
  unit?: string;
  inputs: { source: string }[];
}
/** A request that creates a device, as the tests read it back. */
export interface SentIntegration {
  base_revision?: number | null;
  integration: {
    id: string;
    connection: { resource: string; address?: number };
    settings: { values: SentValue[] };
    [field: string]: unknown;
  };
  resource?: { id: string; host?: string; port?: number; [field: string]: unknown };
}
/** A request that changes a device, as the tests read it back. */
export interface SentChange {
  base_revision: number | null;
  changes: { title?: string; exports?: unknown; settings: { values: SentValue[] }; [field: string]: unknown };
}
/** A connection test, as the tests read it back. */
export interface SentTest {
  address?: number;
  resource: { host?: string; port?: number; [field: string]: unknown };
  [field: string]: unknown;
}

/** The body of the first request with this key, read as the given shape; a missing request fails the test. */
export function sentBody<T>(api: { calls: { key: string; body: unknown }[] }, key: string): T {
  const found = api.calls.find((c) => c.key === key);
  if (found === undefined) throw new Error(`no request ${key}`);
  return found.body as T;
}

type Handler = (init: RequestInit) => Response | Promise<Response>;

/** A fetch that answers by "METHOD /path"; an unknown request fails the test loudly. */
export function mockApi(routes: Record<string, Handler | Response>) {
  const calls: { key: string; body: unknown }[] = [];
  const fetchMock = vi.fn(async (url: string, init: RequestInit = {}) => {
    const key = `${init.method ?? "GET"} ${url}`;
    calls.push({ key, body: init.body ? JSON.parse(String(init.body)) : undefined });
    const found = routes[key];
    if (found === undefined) throw new Error(`unexpected request ${key}`);
    return typeof found === "function" ? found(init) : found.clone();
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, calls };
}

export const START = { language: "de", setup_pending: false, setup_local: true, version: "1" };
export const ZONES = { items: ["Europe/Berlin", "Europe/Vienna", "UTC"] };

export function masterDoc(overrides: Record<string, unknown> = {}) {
  return {
    revision: 2,
    restart_required: false,
    sections: {
      name: { value: "Mein Haus", source: "version", editable: true },
      language: { value: "de", source: "version", editable: true },
      location: {
        value: { latitude: 51.2, longitude: 6.8, elevation: 40, timezone: "Europe/Berlin" },
        source: "version",
        editable: true,
      },
      ...overrides,
    },
  };
}

/** What `GET /setup/plugins` says about how the built-in plugins are set up. */
const NO_PRESETS: never[] = [];
export function attachment(kind: string, extra: Record<string, unknown> = {}) {
  return {
    kinds: [kind],
    adapter: "",
    defaults: {},
    shared: false,
    default_port: null,
    tls: "off",
    auth: false,
    presets: NO_PRESETS,
    ...extra,
  };
}

export const SETUP_METER = {
  attachment: attachment("serial_stream"),
  steps: ["connection", "detect", "name"],
};
export const SETUP_SCHUECO = {
  attachment: attachment("serial", { adapter: "schueco", shared: true }),
  steps: ["connection", "address", "test", "name"],
};
export const SETUP_SHELLY = {
  attachment: attachment("network", { adapter: "http", default_port: 80, tls: "optional", auth: true }),
  steps: ["connection", "form:main", "test", "name"],
};

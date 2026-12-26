import { vi } from "vitest";
import type { OutputItem } from "../api/types";
import { isRecord } from "../guards";
import type { DeviceRecord, EntityRecord } from "../stores/devices";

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

/** The value itself; a missing one fails the test here with a clear message. */
export function defined<T>(value: T, what = "value"): NonNullable<T> {
  if (value === null || value === undefined) throw new Error(`${what} is missing`);
  return value;
}

/** The value as an instance of the class; anything else fails the test here. */
export function instance<T>(value: unknown, type: abstract new (...args: never[]) => T): T {
  if (!(value instanceof type)) throw new Error(`not a ${type.name}: ${String(value)}`);
  return value;
}

/** A form control: what has a value and can be disabled. */
export type Control = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement | HTMLButtonElement;

/** The value as a form control; anything else fails the test here. */
export function control(value: unknown): Control {
  const fits =
    value instanceof HTMLInputElement ||
    value instanceof HTMLSelectElement ||
    value instanceof HTMLTextAreaElement ||
    value instanceof HTMLButtonElement;
  if (!fits) throw new Error(`not a form control: ${String(value)}`);
  return value;
}

/** The text of a key in a catalog of texts; undefined when the catalog does not have it. */
export function text(catalog: Record<string, string>, key: string): string | undefined {
  return catalog[key];
}

/** Catalogs of texts, to be looked up by any key. */
export function catalogs(...list: Record<string, string>[]): Record<string, string>[] {
  return list;
}

/** A value as the platform lists it, with empty defaults for what a test does not name. */
export function entityRecord(extra: Partial<EntityRecord> & Pick<EntityRecord, "entity_id">): EntityRecord {
  return { uid: extra.entity_id, device_uid: "d", unit: null, measurement_class: null, ...extra };
}

/** A device as the platform lists it, with empty defaults for what a test does not name. */
export function deviceRecord(extra: Partial<DeviceRecord> & Pick<DeviceRecord, "uid">): DeviceRecord {
  return { integration: "i", device_key: extra.uid, name: null, manufacturer: null, model: null, ...extra };
}

/** An output as the platform lists it: a released switch unless the test says otherwise. */
export function outputItem(extra: Partial<OutputItem> = {}): OutputItem {
  return {
    device_uid: "dev", device_key: "dk", instance: "i", key: "switch_0", kind: "switch", editable: true,
    attached_choices: ["other"], settings: { allowed: true, attached: "other", confirm: false, name: "" },
    withdrawn: false, blocked: null, values: [],
    ...extra,
  };
}

/** One value in a sent body; the tests look at these fields only. */
export interface SentValue {
  key: string;
  name: string;
  topic?: string;
  path?: string;
  type?: string;
  unit?: string;
  /** Only a computed value has inputs. */
  inputs?: { source: string }[];
}
/** A request that creates a device, as the tests read it back. */
export interface SentIntegration {
  base_revision?: number | null;
  integration: {
    id: string;
    connection: { resource: string; address?: number };
    /** Only a device with values of its own (MQTT, computed) sends them. */
    settings: { values?: SentValue[]; [field: string]: unknown };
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

const optional = (value: unknown, type: "string" | "number"): boolean => value === undefined || typeof value === type;

export function isSentValue(value: unknown): value is SentValue {
  if (!isRecord(value) || typeof value.key !== "string" || typeof value.name !== "string") return false;
  const inputs = value.inputs;
  const inputsFit =
    inputs === undefined || (Array.isArray(inputs) && inputs.every((i) => isRecord(i) && typeof i.source === "string"));
  return inputsFit && ["topic", "path", "type", "unit"].every((k) => optional(value[k], "string"));
}

function isSettings(value: unknown): value is { values: SentValue[] } {
  return isRecord(value) && Array.isArray(value.values) && value.values.every(isSentValue);
}

function isResource(value: unknown): value is { host?: string; port?: number } {
  return isRecord(value) && optional(value.host, "string") && optional(value.port, "number");
}

export function isSentIntegration(value: unknown): value is SentIntegration {
  if (!isRecord(value) || !isRecord(value.integration)) return false;
  const { id, connection, settings } = value.integration;
  const connectionFits =
    isRecord(connection) && typeof connection.resource === "string" && optional(connection.address, "number");
  const revisionFits = value.base_revision === null || optional(value.base_revision, "number");
  const resource = value.resource;
  const resourceFits = resource === undefined || (isRecord(resource) && typeof resource.id === "string" && isResource(resource));
  const settingsFit = isRecord(settings) && (settings.values === undefined || isSettings(settings));
  return typeof id === "string" && connectionFits && settingsFit && revisionFits && resourceFits;
}

export function isSentChange(value: unknown): value is SentChange {
  if (!isRecord(value) || !isRecord(value.changes)) return false;
  const revisionFits = value.base_revision === null || typeof value.base_revision === "number";
  return revisionFits && optional(value.changes.title, "string") && isSettings(value.changes.settings);
}

export function isSentTest(value: unknown): value is SentTest {
  return isRecord(value) && optional(value.address, "number") && isResource(value.resource);
}

/** The value in the shape the check stands for; another shape fails the test here. */
export function shaped<T>(value: unknown, fits: (value: unknown) => value is T): T {
  if (!fits(value)) throw new Error(`unexpected shape: ${JSON.stringify(value)}`);
  return value;
}

/** The body of the first request with this key in the given shape; a missing request fails the test. */
export function sentBody<T>(api: { calls: { key: string; body: unknown }[] }, key: string, fits: (value: unknown) => value is T): T {
  const found = api.calls.find((c) => c.key === key);
  if (found === undefined) throw new Error(`no request ${key}`);
  return shaped(found.body, fits);
}

/** The body of the first request with this key, as it was sent. */
export function bodyOf(api: { calls: { key: string; body: unknown }[] }, key: string): unknown {
  const found = api.calls.find((c) => c.key === key);
  if (found === undefined) throw new Error(`no request ${key}`);
  return found.body;
}

/** The value at the path inside a value; a missing step fails the test here. */
export function readPath(value: unknown, ...path: (string | number)[]): unknown {
  let at = value;
  for (const step of path) {
    if (typeof step === "number" && Array.isArray(at) && step < at.length) at = at[step];
    else if (typeof step === "string" && isRecord(at) && step in at) at = at[step];
    else throw new Error(`no ${String(step)} in ${JSON.stringify(at)}`);
  }
  return at;
}

type Handler = (init: RequestInit) => Response | Promise<Response>;
/** The answers of a mocked platform by "METHOD /path". */
export type Routes = Record<string, Handler | Response>;

/** A fetch that answers by "METHOD /path"; an unknown request fails the test loudly. */
export function mockApi(routes: Routes) {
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
      device_order: { value: [], source: "default", editable: true },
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

import { isRecord, issuesOf } from "../guards";
import { asText } from "../asText";
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { ApiError } from "../api/client";
import type { MasterDoc } from "../api/types";
import { t, translateError, translateIssue } from "../text";
import { useSession } from "./session";
import { freeIdOf, slug } from "./wizard";

/** One value as the plugin stores it. */
export interface MqttValue {
  key: string;
  name: string;
  topic: string;
  path: string;
  type: "number" | "text";
  unit: string;
  timeout_minutes: number;
}
export interface HeardTopic {
  topic: string;
  retained: boolean;
  text: string | null;
  type: "number" | "text" | null;
  fields: { path: string; value: string; type: "number" | "text" }[];
}
interface Heard {
  ok: boolean;
  problem: string | null;
  topics: HeardTopic[];
  truncated: boolean;
}
interface Details {
  revision: number;
  plugin: string;
  title?: string;
  settings?: Record<string, unknown>;
}
interface SaveReply {
  revision: number;
  state?: string;
  restart_required?: boolean;
}
export type Status = "loading" | "ready" | "foreign" | "error";

export const MAX_VALUES = 100;
const PLUGIN = "mqtt_device";
const DEFAULT_PORT = 1883;

/** A key that is never used again: a rule that named a removed value must not find a new one. */
function newKey(): string {
  return `v_${Math.random().toString(36).slice(2, 10)}`;
}

export function valueGap(value: MqttValue): boolean {
  return value.name.trim() === "" || value.topic === "" || /[+#]/.test(value.topic);
}

function readValue(raw: Record<string, unknown>): MqttValue {
  return {
    key: asText(raw.key),
    name: asText(raw.name),
    topic: asText(raw.topic),
    path: asText(raw.path),
    type: raw.type === "text" ? "text" : "number",
    unit: asText(raw.unit),
    timeout_minutes: Number(raw.timeout_minutes ?? 0),
  };
}

export const useMqttDevice = defineStore("mqttDevice", () => {
  const session = useSession();

  const status = ref<Status>("loading");
  const instance = ref<string | null>(null);
  const revision = ref<number | null>(null);
  const title = ref("");
  const host = ref("");
  const port = ref("");
  const username = ref("");
  const password = ref("");
  const values = ref<MqttValue[]>([]);
  const stored = ref("[]");
  const units = ref<string[]>([]);
  const filter = ref("#");
  const heard = ref<Heard | null>(null);
  const tested = ref<{ ok: boolean; problem: string | null } | null>(null);
  const failure = ref<string[]>([]);
  /** The button the failure belongs to: it is shown next to it. */
  const failedAt = ref<"test" | "listen" | "save">("save");
  const busy = ref<"" | "test" | "listen" | "save">("");
  const showGaps = ref(false);
  const saved = ref(false);
  const restartNeeded = ref(false);
  const changedElsewhere = ref(false);
  /** Counts the drafts: an answer that belongs to an earlier one is dropped. */
  let generation = 0;
  /** The id of an add whose answer was lost: it is tried again under the same one. */
  let attempted = "";

  const isNew = computed(() => instance.value === null);
  const dirty = computed(
    () =>
      status.value === "ready" &&
      (JSON.stringify(values.value) !== stored.value ||
        (isNew.value && [title.value, host.value, username.value, password.value].some((text) => text !== ""))),
  );

  function portNumber(): number | null {
    const typed = port.value.trim();
    if (typed === "") return DEFAULT_PORT;
    const parsed = Number(typed);
    return Number.isInteger(parsed) && parsed >= 1 && parsed <= 65535 ? parsed : null;
  }
  const brokerTyped = computed(() => host.value.trim() !== "" && portNumber() !== null);

  function resource(): Record<string, unknown> {
    return {
      kind: "mqtt",
      host: host.value.trim(),
      port: portNumber(),
      ...(username.value ? { username: username.value } : {}),
      ...(password.value ? { password: password.value } : {}),
    };
  }

  function clear(): void {
    generation += 1;
    status.value = "loading";
    instance.value = null;
    revision.value = null;
    title.value = host.value = port.value = username.value = password.value = "";
    values.value = [];
    stored.value = "[]";
    filter.value = "#";
    heard.value = null;
    tested.value = null;
    failure.value = [];
    busy.value = "";
    showGaps.value = saved.value = restartNeeded.value = changedElsewhere.value = false;
    attempted = "";
  }

  const explain = (error: ApiError) =>
    translateError({ code: error.code, params: error.params, message: error.message });

  async function load(id: string | null): Promise<void> {
    clear();
    instance.value = id;
    const mine = generation;
    try {
      const catalog = await session.api.get<{ units: string[] }>("/api/v1/setup/catalog");
      if (id === null) {
        const master = await session.api.get<MasterDoc>("/api/v1/config/master");
        if (mine !== generation) return;
        revision.value = master.revision;
      } else {
        const found = await session.api.get<Details>(`/api/v1/integrations/${encodeURIComponent(id)}`);
        if (mine !== generation) return;
        const list = found.settings?.values;
        if (found.plugin !== PLUGIN || !Array.isArray(list)) {
          status.value = "foreign";
          return;
        }
        revision.value = found.revision;
        title.value = found.title ?? "";
        values.value = list.map((raw) => readValue(isRecord(raw) ? raw : {}));
        stored.value = JSON.stringify(values.value);
      }
      units.value = catalog.units;
      status.value = "ready";
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (mine !== generation) return;
      failure.value = [explain(error)];
      status.value = "error";
    }
  }

  /** One request of the page at a time; its answer is dropped if the draft is gone. */
  async function ask<T>(kind: "test" | "listen", path: string, body: unknown): Promise<T | null> {
    if (busy.value) return null;
    const mine = generation;
    busy.value = kind;
    failure.value = [];
    try {
      const reply = await session.api.send<T>("POST", path, body);
      return mine === generation ? reply : null;
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (mine === generation) {
        failedAt.value = kind;
        failure.value = [explain(error)];
      }
      return null;
    } finally {
      if (mine === generation) busy.value = "";
    }
  }

  async function test(): Promise<void> {
    tested.value = null;
    tested.value = await ask("test", "/api/v1/setup/broker/test", { resource: resource() });
  }

  async function listen(): Promise<void> {
    heard.value = null;
    const where = isNew.value ? { resource: resource() } : { id: instance.value };
    heard.value = await ask("listen", "/api/v1/setup/broker/listen", { filter: filter.value, ...where });
  }

  /** The values as saved: `stored` holds them as written by `readValue`, which reads them back alike. */
  const savedValues = (): MqttValue[] => {
    const parsed: unknown = JSON.parse(stored.value);
    return Array.isArray(parsed) ? parsed.map((raw) => readValue(isRecord(raw) ? raw : {})) : [];
  };
  /** Type and unit of a saved value stay: history and rules were made for them. */
  const locked = (key: string) => !isNew.value && savedValues().some((v) => v.key === key);

  /** A saved value that is ticked again keeps its key, and with it its rules. */
  function restore(topic: string, path: string): boolean {
    if (isNew.value) return false;
    const before = savedValues();
    const at = before.findIndex((v) => v.topic === topic && v.path === path);
    // its row may still be there, with another topic: a key is never given twice
    const old = before[at];
    if (!old || values.value.some((v) => v.key === old.key)) return false;
    saved.value = false;
    values.value.splice(at, 0, old);
    return true;
  }

  const find = (topic: string, path: string) => values.value.find((v) => v.topic === topic && v.path === path);
  const has = (topic: string, path: string) => values.value.some((v) => v.topic === topic && v.path === path);

  function pick(topic: string, path: string, type: "number" | "text", on: boolean): void {
    const found = find(topic, path);
    if (!on) {
      if (found) remove(found.key);
      return;
    }
    if (found || values.value.length >= MAX_VALUES || restore(topic, path)) return;
    const parts = (path ? path.split(".") : topic.split("/")).filter(Boolean);
    add({ topic, path, type, name: (parts.at(-1) ?? topic).slice(0, 80) });
  }

  function add(given: Partial<MqttValue> = {}): void {
    if (values.value.length >= MAX_VALUES) return;
    saved.value = false;
    values.value.push({
      key: newKey(), name: "", topic: "", path: "", type: "number", unit: "", timeout_minutes: 0, ...given,
    });
  }

  function update(value: MqttValue): void {
    saved.value = false;
    const unit = value.type === "number" ? value.unit : "";
    values.value = values.value.map((v) => (v.key === value.key ? { ...value, unit } : v));
  }

  function remove(key: string): void {
    saved.value = false;
    values.value = values.value.filter((v) => v.key !== key);
  }

  function incomplete(): boolean {
    let said = "";
    if (values.value.length === 0) said = "mqtt.editor.no_values";
    else if (values.value.some(valueGap) || (isNew.value && (title.value.trim() === "" || !brokerTyped.value)))
      said = "mqtt.editor.gaps";
    if (!said) return false;
    failure.value = [t(said)];
    showGaps.value = true;
    return true;
  }

  async function freeId(): Promise<string> {
    if (attempted) return attempted;
    const reply = await session.api.get<{ items: { id: string }[] }>("/api/v1/integrations");
    const taken = new Set(reply.items.map((item) => item.id));
    return freeIdOf(slug(title.value) || "mqtt", taken);
  }

  const settings = () => ({ values: values.value.map((v) => ({ ...v, name: v.name.trim() })) });

  async function sendNew(): Promise<{ id: string; state: string }> {
    const id = await freeId();
    attempted = id;
    const broker = `${id}_broker`;
    const reply = await session.api.send<SaveReply>("POST", "/api/v1/integrations", {
      base_revision: revision.value,
      integration: {
        id, plugin: PLUGIN, title: title.value.trim(), settings: settings(), connection: { resource: broker },
      },
      resource: { id: broker, ...resource() },
    });
    return { id, state: reply.state ?? "" };
  }

  async function sendChange(): Promise<void> {
    const id = instance.value;
    // only a saved device is changed; a new one is created instead
    if (id === null) return;
    const mine = generation;
    const body = { base_revision: revision.value, changes: { settings: settings() } };
    const reply = await session.api.send<SaveReply>(
      "PATCH", `/api/v1/integrations/${encodeURIComponent(id)}`, body,
    );
    if (mine !== generation) return;
    revision.value = reply.revision;
    stored.value = JSON.stringify(values.value);
    restartNeeded.value = reply.restart_required === true;
    saved.value = true;
  }

  function refused(error: ApiError): void {
    if (error.code !== "network") attempted = "";
    if (error.code === "stale_revision") {
      // a new device is only added on top: the next try takes the new version
      if (isNew.value) {
        const active = error.params.active;
        revision.value = typeof active === "number" ? active : revision.value;
      } else changedElsewhere.value = true;
    }
    const issues = issuesOf(error.body);
    failure.value = issues.length ? issues.map((issue) => translateIssue(issue).message) : [explain(error)];
  }

  /** Saves; for a new device it answers with its id, for the way to the list. */
  async function save(): Promise<{ id: string; state: string } | null> {
    if (busy.value || status.value !== "ready" || changedElsewhere.value) return null;
    failure.value = [];
    failedAt.value = "save";
    saved.value = false;
    if (!isNew.value && !dirty.value) return null;
    if (incomplete()) return null;
    const mine = generation;
    busy.value = "save";
    try {
      if (!isNew.value) {
        await sendChange();
        return null;
      }
      const added = await sendNew();
      if (mine !== generation) return null;
      stored.value = JSON.stringify(values.value);
      title.value = host.value = username.value = password.value = "";
      return added;
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (mine !== generation) return null;
      // the answer to an add was lost, and the platform has the device
      if (attempted && error.code === "id_taken") {
        const id = attempted;
        title.value = host.value = username.value = password.value = "";
        stored.value = JSON.stringify(values.value);
        return { id, state: "" };
      }
      refused(error);
      return null;
    } finally {
      if (mine === generation) busy.value = "";
    }
  }

  return {
    status, instance, isNew, title, host, port, username, password, values, units, filter, heard, tested,
    failure, failedAt, busy, showGaps, saved, restartNeeded, changedElsewhere, dirty, brokerTyped,
    load, discard: clear, test, listen, find, has, locked, pick, add, update, remove, save,
  };
});

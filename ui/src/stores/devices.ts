import { isRecord } from "../guards";
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import type { LinkFacts, OutputItem, OutputsReply, ProfileCheckEntry, ProfileInUse, SetupField, SetupPlugin } from "../api/types";
import { openEventStream, type StreamEvent } from "../api/stream";
import { useSession } from "./session";
import { buildValues, isButton, type DisplayValue } from "./display";
import { instanceFields, lastSeenOf, mainValueOf, statusOf } from "./deviceView";
import { t } from "../text";

export interface DeviceRecord {
  uid: string;
  integration: string;
  device_key: string;
  name: string | null;
  manufacturer: string | null;
  model: string | null;
  firmware?: string | null;
  instance?: string | null;
  orphaned?: boolean;
  /** `default`: what applies without a stored choice (older servers do not send it). */
  display?: { points: string[]; source: "plugin" | "config"; available: string[]; default?: string[] } | null;
}
export interface EntityRecord {
  uid: string;
  entity_id: string;
  device_uid: string;
  point?: string;
  name_key?: string;
  entity_type?: string;
  /** The name in the language of the platform, from the plugin ("Leistung 1"). */
  name_text?: string;
  /** The name a person gave the value; before `name_text`. */
  name?: string | null;
  value_behavior?: string;
  enabled?: boolean | null;
  role?: string | null;
  /** The point has vanished from the device; its record stays but is not shown. */
  orphaned?: boolean;
  unit: string | null;
  measurement_class: string | null;
  /** Texts of the codes this value can have, in the language of the platform; the value stays the code. */
  value_texts?: Record<string, string>;
}
export interface StateRecord {
  entity_uid: string;
  value_type: string;
  value: unknown;
  received_at: string;
  quality: string;
  flags?: string[];
}
/** Whether data from the event stream has the shape of a state; anything else is left out. */
export function isStateRecord(data: unknown): data is StateRecord {
  if (!isRecord(data)) return false;
  const record = data;
  const flags = record.flags;
  const flagsFit = flags === undefined || (Array.isArray(flags) && flags.every((flag) => typeof flag === "string"));
  return flagsFit && ["entity_uid", "value_type", "received_at", "quality"].every((key) => typeof record[key] === "string");
}
/** Why a value of a computed device has no result; the message is in the platform language. */
export interface ValueProblem {
  point: string;
  code: string;
  message: string;
}
export interface IntegrationRecord {
  id: string;
  plugin: string;
  state: string;
  editable?: boolean;
  value_problems?: ValueProblem[];
  /** not_required, confirmed, firmware_changed, unconfirmed or modified (the file of the device
   * was changed): the check of an unverified profile. */
  profile_check_state?: string;
  /** The profile file of the device below the configuration directory; empty: it has none. */
  profile_file?: string;
  /** The plugin's profile has changed since the file was made. */
  profile_newer?: boolean;
  /** Why the instance does not run; the message is in the platform language. */
  problem?: { code: string; message: string } | null;
  /** The confirmation stored with the instance; null where there is none. */
  profile_check?: ProfileCheckEntry | null;
  /** The profile the instance reads with, confirmed or not; null without a chosen profile. */
  profile_in_use?: ProfileInUse | null;
  /** What a feedback report is about: "profile", "message" or null. */
  feedback?: string | null;
  /** How the device is attached: serial, network, bluetooth or unknown (absent from older platforms). */
  attachment?: "serial" | "network" | "bluetooth" | "unknown";
  /** Protocol, line settings or port, and bus address; null without a connection. */
  link?: LinkFacts | null;
  /** The name the person gave the device; empty: none. */
  title?: string;
  /** A device or service: it is listed also before its device has answered (absent from older platforms). */
  expects_device?: boolean;
}

export interface DeviceView {
  uid: string;
  name: string;
  detail: string;
  /** Model and firmware as the device registry knows them; empty when unknown. */
  model: string;
  firmware: string;
  connection: string;
  /** The values the row shows, in the order of the display of the device. */
  values: DisplayValue[];
  mainValue: { value: string; unit: string; reading?: boolean } | null;
  status: "ok" | "problem" | "unknown";
  stateKey: string;
  integration: string;
  lastSeen: string | null;
  /** The configured instance behind the device (null while unknown). */
  instance: string | null;
  /** The instance stands in the configuration and may be changed or removed here. */
  editable: boolean;
  /** The state of the check of an unverified profile at this device; `not_required` for most. */
  profileCheck: string;
  /** "message": the plugin reports what it received itself (an electricity meter). */
  feedback: string | null;
  attachment: "serial" | "network" | "bluetooth" | "unknown";
  link: LinkFacts | null;
  /** The stored confirmation of that check, for the feedback report. */
  profileRecord: ProfileCheckEntry | null;
  /** The profile the device reads with, for a report without a confirmation. */
  profileInUse: ProfileInUse | null;
  profileFile: string;
  profileNewer: boolean;
  /** What is wrong with the profile file; empty: nothing. */
  profileProblem: string;
  /** Values of a computed device without a result, with the reason. */
  problems: { point: string; name: string; message: string }[];
  /** The key of the device inside its instance, and the display it has (values chosen or default). */
  device_key: string;
  display: DeviceRecord["display"];
}

export interface DeviceGroup {
  plugin: string;
  devices: DeviceView[];
}

const MIN_RELOAD_MS = 2000;
const COMPUTED_PREFIX = "computed:";
// the reasons are read once the changes of one computation are over
const REASONS_AFTER_MS = 1000;
// After an instance changed its state its devices register a moment later (a restart after a
// change): the lists are read again twice, then it is quiet.
const AFTER_STATE_MS = [2000, 10000];

/** The heading of the devices of one plugin. */
export function groupTitle(plugin: string): string {
  const text = t(`devices.group.${plugin}`);
  return text === `devices.group.${plugin}` ? plugin || t("devices.group.other") : text;
}

export const useDevices = defineStore("devices", () => {
  const session = useSession();
  const devices = ref<DeviceRecord[]>([]);
  const entities = ref<EntityRecord[]>([]);
  const states = ref<Record<string, StateRecord>>({});
  const integrations = ref<Record<string, IntegrationRecord>>({});
  /** The outputs of the devices and whether control is on; empty when they could not be read. */
  const outputs = ref<OutputItem[]>([]);
  const controlActive = ref(false);
  /** The kinds of devices (plugins) in the order the user gave them; the others follow. */
  const groupOrder = ref<string[]>([]);
  const loaded = ref(false);
  const connected = ref(true);
  let abort: AbortController | null = null;
  let lastReload = 0;
  let timers: ReturnType<typeof setTimeout>[] = [];
  let reasonsTimer: ReturnType<typeof setTimeout> | undefined;

  /** The list of integrations says why computed values have no result; it can change without
   * any event of a plugin, but not without a value changing its quality or flags. */
  function readReasonsSoon(): void {
    clearTimeout(reasonsTimer);
    reasonsTimer = setTimeout(() => void readIntegrations().catch(() => undefined), REASONS_AFTER_MS);
  }

  async function readIntegrations(): Promise<void> {
    const reply = await session.api.get<{ items: IntegrationRecord[] }>("/api/v1/integrations");
    integrations.value = Object.fromEntries(reply.items.map((x) => [x.id, x]));
  }

  function judgedAlike(a: StateRecord, b: StateRecord): boolean {
    return a.quality === b.quality && String(a.flags ?? []) === String(b.flags ?? []);
  }

  function reloadSoonAfterStateChange(): void {
    timers.forEach(clearTimeout);
    timers = AFTER_STATE_MS.map((ms) => setTimeout(() => void loadAll().catch(() => undefined), ms));
  }

  function instanceState(id: string): string | null {
    return integrations.value[id]?.state ?? null;
  }

  /** The instance behind a device. The device names its plugin, not the instance the user named;
   * with several instances of one plugin the running one counts (the record has no instance). */
  function instanceOf(device: DeviceRecord): IntegrationRecord | undefined {
    if (device.instance && integrations.value[device.instance]) return integrations.value[device.instance];
    const direct = integrations.value[device.integration];
    if (direct) return direct;
    const same = Object.values(integrations.value).filter((i) => i.plugin === device.integration);
    return same.find((i) => i.state === "running") ?? same[0];
  }

  /** States received through the stream while a load is under way; they are newer than it. */
  let fresh: Record<string, StateRecord> | null = null;

  async function loadAll(): Promise<void> {
    fresh = {};
    try {
      await load();
    } finally {
      fresh = null;
    }
  }

  function outputsOf(deviceUid: string): OutputItem[] {
    return outputs.value.filter((o) => o.device_uid === deviceUid);
  }

  async function load(): Promise<void> {
    // a failing read of the outputs leaves the device list alone and offers nothing to operate
    const outputsRead = session.api.get<OutputsReply>("/api/v1/outputs").catch(() => null);
    const [d, e, s, i] = await Promise.all([
      session.api.get<{ items: DeviceRecord[]; group_order?: string[] }>("/api/v1/devices"),
      session.api.get<{ items: EntityRecord[] }>("/api/v1/entities"),
      session.api.get<{ items: StateRecord[] }>("/api/v1/states"),
      session.api.get<{ items: IntegrationRecord[] }>("/api/v1/integrations"),
    ]);
    devices.value = d.items;
    groupOrder.value = d.group_order ?? [];
    entities.value = e.items;
    states.value = { ...Object.fromEntries(s.items.map((x) => [x.entity_uid, x])), ...fresh };
    integrations.value = Object.fromEntries(i.items.map((x) => [x.id, x]));
    const o = await outputsRead;
    outputs.value = o?.items ?? [];
    controlActive.value = o?.control_active ?? false;
    loaded.value = true;
  }

  /** The fields of the setup form of a plugin, all steps in their order. Read at each call (the
   * texts follow the language of the platform); not kept, so nothing stale is shown. */
  async function formOf(plugin: string): Promise<SetupField[]> {
    const reply = await session.api.get<{ items: SetupPlugin[] }>("/api/v1/setup/plugins");
    const found = reply.items.find((p) => p.id === plugin);
    return (found?.form ?? []).flatMap((step) => step.fields);
  }

  function entitiesOf(deviceUid: string): EntityRecord[] {
    return entities.value.filter((e) => e.device_uid === deviceUid);
  }

  function applySnapshot(data: Record<string, unknown>): void {
    // a record of another shape is left out, as in a single state event
    const items = Array.isArray(data.items) ? data.items.filter(isStateRecord) : [];
    states.value = Object.fromEntries(items.map((x) => [x.entity_uid, x]));
    if (fresh) Object.assign(fresh, states.value);
  }

  function applyState(record: StateRecord): void {
    const known = states.value[record.entity_uid];
    if (record.entity_uid.startsWith(COMPUTED_PREFIX) && (!known || !judgedAlike(known, record))) {
      readReasonsSoon();
    }
    states.value = { ...states.value, [record.entity_uid]: record };
    if (fresh) fresh[record.entity_uid] = record;
    // a value of an entity that is not listed yet (a device appeared, learned from its data) or
    // that is listed as orphaned (a removed device was set up again): the lists are out of date
    const now = Date.now();
    const listed = entities.value.find((e) => e.uid === record.entity_uid);
    if (loaded.value && (!listed || listed.orphaned) && now - lastReload > MIN_RELOAD_MS) {
      lastReload = now;
      void loadAll().catch(() => undefined);
    }
  }

  /** A changed state of an instance; an event without the instance and its state as text is left out. */
  function applyPlugin(data: Record<string, unknown>): void {
    const { instance: id, state } = data;
    if (typeof id !== "string" || typeof state !== "string") return;
    const known = integrations.value[id];
    const plugin = typeof data.plugin === "string" ? data.plugin : (known?.plugin ?? "");
    integrations.value = { ...integrations.value, [id]: { ...known, id, plugin, state } };
    reloadSoonAfterStateChange();
  }

  function apply(event: StreamEvent): void {
    const data = isRecord(event.data) ? event.data : {};
    if (event.event === "snapshot") applySnapshot(data);
    else if (event.event === "state" && isStateRecord(data)) applyState(data);
    else if (event.event === "plugin") applyPlugin(data);
  }

  function view(device: DeviceRecord): DeviceView {
    const own = entities.value.filter((e) => e.device_uid === device.uid && !isButton(e));
    const integration = instanceOf(device);
    const modelText = [device.manufacturer, device.model].filter(Boolean).join(" ");
    // only what the API says: the fallback of `instanceOf` may name another instance of the
    // plugin, and an action must never hit that
    const record = device.instance ? integrations.value[device.instance] : undefined;
    return {
      uid: device.uid,
      device_key: device.device_key,
      display: device.display ?? null,
      name: device.name ?? device.device_key,
      detail: modelText,
      model: device.model ?? "",
      firmware: device.firmware ?? "",
      connection: [...new Set([device.integration, integration?.plugin].filter(Boolean))].join(" · "),
      values: buildValues(device, entities.value, states.value, t),
      mainValue: mainValueOf(own, states.value),
      ...statusOf(own, states.value, integration?.state ?? "unknown", integration?.attachment),
      integration: device.integration,
      lastSeen: lastSeenOf(own, states.value),
      instance: device.instance ?? null,
      ...instanceFields(record, own),
    };
  }

  /** A setup whose device has never answered: a row of its own, so that it can be changed and removed. */
  function silentView(record: IntegrationRecord): DeviceView {
    const name = record.title || record.id;
    const row = view({
      uid: `setup:${record.id}`, integration: record.plugin, device_key: "", name,
      manufacturer: "", model: "", firmware: "", instance: record.id,
    });
    return record.state === "running" ? { ...row, status: "unknown", stateKey: "devices.state.silent" } : row;
  }

  const silent = computed(() => {
    const answered = new Set(devices.value.filter((d) => !d.orphaned).map((d) => d.instance));
    return Object.values(integrations.value).filter((i) => i.expects_device === true && !answered.has(i.id));
  });

  /** The groups as the devices arrive, without the order of the user. */
  const unorderedGroups = computed<DeviceGroup[]>(() => {
    const byPlugin = new Map<string, DeviceView[]>();
    for (const device of devices.value) {
      if (device.orphaned) continue; // removed device: its data stays, the list does not show it
      const plugin = instanceOf(device)?.plugin ?? "";
      const list = byPlugin.get(plugin) ?? [];
      list.push(view(device));
      byPlugin.set(plugin, list);
    }
    for (const record of silent.value) {
      byPlugin.set(record.plugin, [...(byPlugin.get(record.plugin) ?? []), silentView(record)]);
    }
    return [...byPlugin].map(([plugin, list]) => ({ plugin, devices: list }));
  });

  const groups = computed<DeviceGroup[]>(() => {
    const place = new Map(groupOrder.value.map((plugin, at) => [plugin, at]));
    const last = place.size; // a kind without a place comes after the others, as it arrived
    return [...unorderedGroups.value].sort((a, b) => (place.get(a.plugin) ?? last) - (place.get(b.plugin) ?? last));
  });

  const problemCount = computed(
    () => groups.value.flatMap((g) => g.devices).filter((d) => d.status === "problem").length,
  );

  /** Loads everything, then follows the event stream; after a lost connection it loads again. */
  function start(): void {
    if (abort) return;
    abort = new AbortController();
    void loadAll().catch(() => (connected.value = false));
    void openEventStream({
      token: () => session.token,
      signal: abort.signal,
      onEvent: apply,
      onUnauthorized: () => session.expire(),
      onState: (state) => {
        const wasLost = !connected.value;
        connected.value = state === "connected";
        if (state === "connected" && wasLost) void loadAll().catch(() => undefined);
      },
    });
  }

  function stop(): void {
    timers.forEach(clearTimeout);
    timers = [];
    clearTimeout(reasonsTimer);
    abort?.abort();
    abort = null;
  }

  return {
    devices, entities, states, outputs, controlActive, groups, unorderedGroups, groupOrder, instanceState, problemCount, entitiesOf, outputsOf,
    formOf, loaded, connected, loadAll, apply, start, stop,
  };
});

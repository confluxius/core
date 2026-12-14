import { defineStore } from "pinia";
import { computed, ref } from "vue";
import type { OutputItem, OutputsReply, ProfileCheckEntry, ProfileInUse, SetupField, SetupPlugin } from "../api/types";
import { openEventStream, type StreamEvent } from "../api/stream";
import { useSession } from "./session";
import { buildValues, isButton, reading, type DisplayValue } from "./display";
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
  display?: { points: string[]; source: "plugin" | "config"; available: string[] } | null;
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
  if (typeof data !== "object" || data === null) return false;
  const record = data as Record<string, unknown>;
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
  /** How the device is attached: serial, network or unknown (absent from older platforms). */
  attachment?: "serial" | "network" | "unknown";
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
  attachment: "serial" | "network" | "unknown";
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

const POWER_UNITS = ["W", "kW"];
const ENERGY_UNITS = ["Wh", "kWh", "MWh"];
const MIN_RELOAD_MS = 2000;
const COMPUTED_PREFIX = "computed:";
// the reasons are read once the changes of one computation are over
const REASONS_AFTER_MS = 1000;
// After an instance changed its state its devices register a moment later (a restart after a
// change): the lists are read again twice, then it is quiet.
const AFTER_STATE_MS = [2000, 10000];

const PROBLEM_STATES = ["failed", "rejected", "config_invalid", "retrying"];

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
      session.api.get<{ items: DeviceRecord[] }>("/api/v1/devices"),
      session.api.get<{ items: EntityRecord[] }>("/api/v1/entities"),
      session.api.get<{ items: StateRecord[] }>("/api/v1/states"),
      session.api.get<{ items: IntegrationRecord[] }>("/api/v1/integrations"),
    ]);
    devices.value = d.items;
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

  function apply(event: StreamEvent): void {
    const data = event.data as Record<string, unknown>;
    if (event.event === "snapshot") {
      const items = (data.items ?? []) as StateRecord[];
      states.value = Object.fromEntries(items.map((x) => [x.entity_uid, x]));
      if (fresh) Object.assign(fresh, states.value);
    } else if (event.event === "state" && isStateRecord(data)) {
      const record = data;
      const known = states.value[record.entity_uid];
      if (record.entity_uid.startsWith(COMPUTED_PREFIX) && (!known || !judgedAlike(known, record))) {
        readReasonsSoon();
      }
      states.value = { ...states.value, [record.entity_uid]: record };
      if (fresh) fresh[record.entity_uid] = record;
      // a value of an entity that is not listed yet: a device appeared (learned from its data)
      const now = Date.now();
      if (
        loaded.value &&
        !entities.value.some((e) => e.uid === record.entity_uid) &&
        now - lastReload > MIN_RELOAD_MS
      ) {
        lastReload = now;
        void loadAll().catch(() => undefined);
      }
    } else if (event.event === "plugin") {
      const id = String(data.instance);
      const known = integrations.value[id];
      integrations.value = {
        ...integrations.value,
        [id]: { ...known, id, plugin: String(data.plugin ?? known?.plugin ?? ""), state: String(data.state) },
      };
      reloadSoonAfterStateChange();
    }
  }

  function profileProblemOf(instance: string | null | undefined): string {
    const problem = instance ? integrations.value[instance]?.problem : null;
    return problem?.code.startsWith("device_profile_") ? problem.message : "";
  }

  function view(device: DeviceRecord): DeviceView {
    const own = entities.value.filter((e) => e.device_uid === device.uid && !isButton(e));
    const power = own.find((e) => POWER_UNITS.includes(e.unit ?? "") && states.value[e.uid]);
    const powerState = power ? states.value[power.uid] : undefined;
    const seen = own
      .map((e) => states.value[e.uid]?.received_at)
      .filter((x): x is string => typeof x === "string")
      .sort()
      .pop();
    const integration = instanceOf(device);
    const instanceState = integration?.state ?? "unknown";

    let status: DeviceView["status"] = "unknown";
    let stateKey = `devices.state.${instanceState}`;
    if (PROBLEM_STATES.includes(instanceState)) {
      status = "problem";
    } else if (instanceState === "running") {
      const stale = own.some((e) => {
        const s = states.value[e.uid];
        return s !== undefined && s.quality !== "valid";
      });
      if (stale && powerState && powerState.quality !== "valid") {
        stateKey = "devices.state.quality";
      } else if (own.length > 0 && !own.some((e) => states.value[e.uid])) {
        stateKey = "devices.state.waiting";
      } else {
        status = "ok";
        stateKey = "devices.state.running";
      }
    }
    const energy = own.find((e) => ENERGY_UNITS.includes(e.unit ?? "") && states.value[e.uid]);
    const energyState = energy ? states.value[energy.uid] : undefined;
    const modelText = [device.manufacturer, device.model].filter(Boolean).join(" ");
    return {
      uid: device.uid,
      device_key: device.device_key,
      display: device.display ?? null,
      problems: ((device.instance && integrations.value[device.instance]?.value_problems) || []).map((p) => {
        const found = own.find((e) => e.point === p.point);
        return { point: p.point, name: found?.name || found?.name_text || p.point, message: p.message };
      }),
      name: device.name ?? device.device_key,
      detail: modelText,
      model: device.model ?? "",
      firmware: device.firmware ?? "",
      connection: [...new Set([device.integration, integration?.plugin].filter(Boolean))].join(" · "),
      values: buildValues(device, entities.value, states.value, t),
      mainValue:
        power && powerState && powerState.value !== null
          ? { value: String(powerState.value), unit: power.unit ?? "" }
          : energy && energyState && energyState.value !== null
            ? { ...reading(String(energyState.value), energy.unit ?? ""), reading: true }
            : null,
      status,
      stateKey,
      integration: device.integration,
      lastSeen: seen ?? null,
      // only what the API says: the fallback of `instanceOf` may name another instance of the
      // plugin, and an action must never hit that
      instance: device.instance ?? null,
      editable: device.instance ? integrations.value[device.instance]?.editable === true : false,
      profileCheck: (device.instance && integrations.value[device.instance]?.profile_check_state) || "not_required",
      feedback: (device.instance && integrations.value[device.instance]?.feedback) || null,
      attachment: (device.instance && integrations.value[device.instance]?.attachment) || "unknown",
      profileRecord: (device.instance && integrations.value[device.instance]?.profile_check) || null,
      profileInUse: (device.instance && integrations.value[device.instance]?.profile_in_use) || null,
      profileFile: (device.instance && integrations.value[device.instance]?.profile_file) || "",
      profileNewer: (device.instance && integrations.value[device.instance]?.profile_newer) === true,
      profileProblem: profileProblemOf(device.instance),
    };
  }

  const groups = computed<DeviceGroup[]>(() => {
    const byPlugin = new Map<string, DeviceView[]>();
    for (const device of devices.value) {
      if (device.orphaned) continue; // removed device: its data stays, the list does not show it
      const plugin = instanceOf(device)?.plugin ?? "";
      const list = byPlugin.get(plugin) ?? [];
      list.push(view(device));
      byPlugin.set(plugin, list);
    }
    return [...byPlugin].map(([plugin, list]) => ({ plugin, devices: list }));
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
    devices, entities, states, outputs, controlActive, groups, instanceState, problemCount, entitiesOf, outputsOf,
    formOf, loaded, connected, loadAll, apply, start, stop,
  };
});

import { issuesOf, textsOf } from "../guards";
import { asText } from "../asText";
import { defineStore } from "pinia";
import { computed, ref, watch } from "vue";
import { ApiError } from "../api/client";
import type {
  BluetoothResourceInfo,
  BluetoothSearchResult,
  Issue,
  ListenResult,
  MasterDoc,
  ProfileCheckEntry,
  ProfileCheckPoint,
  ResourceDraft,
  SerialPortInfo,
  SetupProfile,
  TcpModeInfo,
  HttpResourceInfo,
  MulticastListenResult,
  MulticastResourceInfo,
  TcpResourceInfo,
  TakenAddress,
  SetupAttachment,
  SetupDeclaration,
  SetupPlugin,
  TestResult,
} from "../api/types";
import type { ProfileReportInput } from "../profileReport";
import { entityRoles } from "../components/roles";
import { nameTail } from "../components/bluetoothText";
import { visibleFields } from "../components/fieldVisibility";
import { pickCompared, type CompareRow } from "../compareChoice";
import { t } from "../text";
import { textOf } from "./display";
import { useSession } from "./session";
import { trimUnderscores } from "../idText";

/** How a plugin is connected: what the person chooses in the connection step. */
export type AttachmentKind = SetupAttachment["kinds"][number];

export type CreateOutcome =
  | { ok: true; state: string; id: string }
  | { ok: false; kind: "stale"; active: number | null }
  | { ok: false; kind: "invalid"; issues: Issue[] }
  | { ok: false; kind: "failed"; code: string; rolledBack: boolean }
  | { ok: false; kind: "other"; error: ApiError };

/** How the feedback report names the way a device is attached. */
function reportedAttachment(kind: string): "serial" | "network" | "bluetooth" | "unknown" {
  if (kind === "") return "unknown";
  if (kind === "bluetooth") return "bluetooth";
  return kind === "serial" ? "serial" : "network";
}

const LINE_NUMBERS = ["baudrate", "bytesize", "stopbits"] as const;
const LINE_TEXTS = ["kind", "adapter", "parity"] as const;

/** The settings of a serial line among defaults: only what the platform keeps for a serial
 * resource, each of its type. The address of a device on the bus is no setting of the line. */
export function lineOf(defaults: Record<string, unknown>): Partial<ResourceDraft> {
  const line: Partial<ResourceDraft> = {};
  for (const key of LINE_NUMBERS) {
    const value = defaults[key];
    if (typeof value === "number") line[key] = value;
  }
  for (const key of LINE_TEXTS) {
    const value = defaults[key];
    if (typeof value === "string") line[key] = value;
  }
  return line;
}

/** `wanted` itself when it is free, else with the first number from 2 on that makes it free. */
export function freeIdOf(wanted: string, taken: ReadonlySet<string>): string {
  let id = wanted;
  let n = 2;
  while (taken.has(id)) {
    id = `${wanted}_${n}`;
    n += 1;
  }
  return id;
}

/** `Netzübergabe` becomes `netzuebergabe`: the id of a configuration entry. */
export function slug(text: string): string {
  const joined = text
    .toLowerCase()
    .replaceAll("ä", "ae")
    .replaceAll("ö", "oe")
    .replaceAll("ü", "ue")
    .replaceAll("ß", "ss")
    .normalize("NFKD")
    .replaceAll(/[^a-z0-9]+/g, "_");
  return trimUnderscores(joined);
}

/** `1-0:1.8.0*255` is the point `obis_1_0_1_8_0_255`, as the meter plugin names it. */
export function pointName(code: string): string {
  const match = /^(?:(\d+)-)?(?:(\d+):)?(\d+)\.(\d+)\.(\d+)(?:\*(\d+))?$/.exec(code);
  if (!match) return "obis_" + trimUnderscores(code.replaceAll(/\W+/g, "_"));
  const [, a, b, c, d, e, f] = match;
  return `obis_${[a ?? "1", b ?? "0", c, d, e, f ?? "255"].join("_")}`;
}

/** The variant of a profile for a way of connecting: the one named like it, else the only one,
 * else the first; "" for a profile without variants. */
export function variantName(profile: SetupProfile, kind: string): string {
  const named = profile.variants.find((v) => v.name === kind);
  return (named ?? profile.variants[0])?.name ?? "";
}

/** A read value as shown to compare with the display: codes named, yes/no in words, no unit. */
function shownValue(point: ProfileCheckPoint): string {
  if (point.value === null) return "–";
  if (typeof point.value === "boolean") return t(point.value ? "devices.value.yes" : "devices.value.no");
  return textOf(point.value_texts, point.value);
}

export const useWizard = defineStore("wizard", () => {
  const session = useSession();
  const plugins = ref<SetupPlugin[]>([]);
  const ports = ref<SerialPortInfo[]>([]);
  const step = ref(0);
  /** The search of the first step: kept here, so that going back finds it again. */
  const kindQuery = ref("");
  const pluginId = ref("");
  const attachmentKind = ref<AttachmentKind | "">("");
  const preset = ref("");
  /** The way of reaching a tcp device (the key of one of the modes of the plugin), and the id of a
   * resource at the same host and port that works another way. */
  const tcpMode = ref("");
  const tcpConflict = ref("");
  // the http connection that is at this address already, for a plugin that shares it
  const httpShared = ref("");
  const host = ref("");
  const port = ref("");
  const username = ref("");
  const password = ref("");
  const resource = ref<ResourceDraft | null>(null);
  const existingResource = ref("");
  const settings = ref<Record<string, unknown>>({});
  const address = ref<AddressValue>(null);
  const profile = ref("");
  const variant = ref("");
  const listenResult = ref<ListenResult | null>(null);
  const testResult = ref<TestResult | null>(null);
  /** The senders heard on the multicast group of the plugin (the step detect of kind multicast). */
  const multicastResult = ref<MulticastListenResult | null>(null);
  /** The batteries in reach of the Bluetooth radio (the step detect of kind bluetooth). */
  const bluetoothResult = ref<BluetoothSearchResult | null>(null);
  /** The points the person compared with the display, and the record the server issued for them. */
  const compared = ref<string[]>([]);
  const profileCheckRecord = ref<ProfileCheckEntry | null>(null);
  const roles = ref<Record<string, string>>({});
  const name = ref("");
  const busy = ref(false);
  const error = ref<ApiError | null>(null);

  const plugin = computed(() => plugins.value.find((p) => p.id === pluginId.value) ?? null);
  const setup = computed<SetupDeclaration | null>(() => plugin.value?.setup ?? null);
  const attachment = computed<SetupAttachment | null>(() => setup.value?.attachment ?? null);

  /** The kind of device is chosen first; then the steps the plugin declares, then the summary. The
   * connection step is not asked where there is nothing to choose: a device without a connection
   * or a service with exactly one preset. */
  const steps = computed(() => {
    const declared = setup.value;
    if (!declared) return ["kind"];
    const given = declared.attachment;
    const nothingToAsk = given.kinds.every((k) => k === "none") || given.presets.length === 1;
    // the profile is chosen only where there is something to choose from
    const several = (plugin.value?.profiles?.length ?? 0) >= 2;
    const asked = declared.steps.filter(
      (s) => !(nothingToAsk && s === "connection") && !(s === "profile" && !several),
    );
    // an unverified profile is checked at the device after the test; a result without the block
    // (a verified profile, or no test yet) leaves the step out
    const check = testResult.value?.profile_check?.required === true;
    return ["kind", ...asked.flatMap((s) => (s === "test" && check ? [s, "check"] : [s])), "summary"];
  });

  /** The form step `form:<key>` of the plugin, if `key` names one. */
  function formStep(key: string) {
    return plugin.value?.form.find((s) => `form:${s.key}` === key) ?? null;
  }

  /** The chosen preset of a service, if there is one. */
  const chosenPreset = computed(() => attachment.value?.presets.find((p) => p.key === preset.value) ?? null);

  /** The port as a number: the typed one, else the default of the plugin; null if unusable. */
  const portNumber = computed<number | null>(() => {
    const typed = port.value.trim();
    if (typed === "") return attachment.value?.default_port ?? null;
    const parsed = Number(typed);
    return Number.isInteger(parsed) && parsed >= 1 && parsed <= 65535 ? parsed : null;
  });

  const tcpModes = computed<TcpModeInfo[]>(() => attachment.value?.tcp_modes ?? []);
  const chosenTcpMode = computed(() => tcpModes.value.find((m) => m.key === tcpMode.value) ?? null);

  /** What the chosen variant of the chosen profile says about the connection. */
  const variantDefaults = computed<Record<string, unknown>>(
    () =>
      plugin.value?.profiles
        ?.find((p) => p.key === profile.value)
        ?.variants.find((v) => v.name === variant.value)?.defaults ?? {},
  );

  /** The port offered for a tcp device: the one of the profile, else the usual one of the mode
   * (502 without). */
  const suggestedPort = computed<number>(() => {
    const named = variantDefaults.value.port;
    return typeof named === "number" ? named : (chosenTcpMode.value?.default_port ?? 502);
  });

  /** The port of a tcp device: the typed one, else the suggested one; null if what was typed is no
   * port. */
  const tcpPort = computed<number | null>(() => {
    const typed = port.value.trim();
    if (typed === "") return suggestedPort.value;
    const parsed = Number(typed);
    return Number.isInteger(parsed) && parsed >= 1 && parsed <= 65535 ? parsed : null;
  });
  const tcpReady = computed(
    () => host.value.trim() !== "" && chosenTcpMode.value !== null && tcpPort.value !== null,
  );

  /** The unit id the profile suggested last; null: the address is the person's own or empty. */
  const suggestedAddress = ref<number | string | null>(null);

  // A device on a bus (serial or tcp) has an address that its profile may know (the factory one).
  // It is offered, and follows the profile
  // and the way of connecting only as long as the person has not typed another one.
  // The suggestion is a source itself: starting over clears it, which offers it again.
  watch([attachmentKind, profile, variant, suggestedAddress], () => {
    const untouched = address.value === null || address.value === "" || address.value === suggestedAddress.value;
    if (!untouched) return;
    const found = variantDefaults.value.address;
    // a device on a bus has its address (unit id); a network device that shares its connection has
    // the number of its meter (the address of a data logger with several meters)
    const onBus = attachmentKind.value === "serial" || attachmentKind.value === "tcp";
    const addressed = onBus || (attachmentKind.value === "network" && attachment.value?.shared === true);
    const wanted = addressed && (typeof found === "number" || typeof found === "string") ? found : null;
    if (wanted === null && suggestedAddress.value === null) return;
    address.value = wanted;
    suggestedAddress.value = wanted;
  });

  // A resource found for another host, port or mode is no longer the one meant.
  watch([host, port], () => {
    httpShared.value = "";
  });

  watch([host, tcpPort, tcpMode], () => {
    if (attachmentKind.value === "tcp") {
      existingResource.value = "";
      tcpConflict.value = "";
    }
  });

  // A test result belongs to the connection it was made with: a changed address, login or preset
  // makes it void, and the test step runs again.
  watch([host, port, username, password, preset, address, profile, variant, tcpMode], () => {
    testResult.value = null;
    forgetCheck();
  });

  /** A confirmation belongs to the test it was made on. */
  function forgetCheck(): void {
    compared.value = [];
    profileCheckRecord.value = null;
  }

  /** Choosing a kind of device starts over: nothing typed for another device stays behind. */
  function choosePlugin(id: string): void {
    pluginId.value = id;
    resource.value = null;
    existingResource.value = "";
    settings.value = {};
    address.value = null;
    suggestedAddress.value = null;
    profile.value = "";
    variant.value = "";
    listenResult.value = null;
    multicastResult.value = null;
    bluetoothResult.value = null;
    testResult.value = null;
    forgetCheck();
    roles.value = {};
    name.value = "";
    host.value = "";
    port.value = "";
    username.value = "";
    password.value = "";
    error.value = null;
    const given = plugins.value.find((p) => p.id === id)?.setup?.attachment;
    const onlyKind = given?.kinds.length === 1 ? given.kinds[0] : undefined;
    const onlyPreset = given?.presets.length === 1 ? given.presets[0] : undefined;
    attachmentKind.value = onlyKind ?? "";
    preset.value = onlyPreset?.key ?? "";
    tcpMode.value = "";
    tcpConflict.value = "";
    if (attachmentKind.value === "tcp") selectDefaultMode();
    step.value = 1;
    // a single profile needs no choice, with or without a profile step: every way of connecting
    // needs it, and only the serial port would fill it in later
    const found = plugins.value.find((p) => p.id === id);
    const onlyProfile = found?.profiles?.length === 1 ? found.profiles[0] : undefined;
    if (onlyProfile) chooseProfile(onlyProfile.key);
  }

  /** The profile (device class) the person chose. Another one starts the connection over: its line
   * settings and its checks differ. */
  function chooseProfile(key: string): void {
    const chosen = plugin.value?.profiles?.find((p) => p.key === key);
    if (!chosen) return;
    if (profile.value !== key) {
      resource.value = null;
      existingResource.value = "";
      listenResult.value = null;
      testResult.value = null;
      forgetCheck();
    }
    profile.value = key;
    variant.value = variantName(chosen, attachmentKind.value);
  }

  async function guard<T>(work: () => Promise<T>): Promise<T | undefined> {
    busy.value = true;
    error.value = null;
    try {
      return await work();
    } catch (error_) {
      if (!(error_ instanceof ApiError)) throw error_;
      error.value = error_;
      return undefined;
    } finally {
      busy.value = false;
    }
  }

  async function loadPlugins(): Promise<void> {
    const reply = await guard(() => session.api.get<{ items: SetupPlugin[] }>("/api/v1/setup/plugins"));
    if (reply) plugins.value = reply.items;
  }

  async function loadPorts(): Promise<void> {
    const reply = await guard(() => session.api.get<{ ports: SerialPortInfo[] }>("/api/v1/system/ports"));
    if (reply) ports.value = reply.ports;
  }

  async function listen(device: string): Promise<void> {
    listenResult.value = null;
    const reply = await guard(() => session.api.send<ListenResult>("POST", "/api/v1/system/listen", { device }));
    if (reply) listenResult.value = reply;
  }

  /** The connection of a network device as the test and the create call send it. */
  function networkResource(): Record<string, unknown> {
    const typed: Record<string, unknown> = { kind: "http", host: host.value.trim() };
    // always the port: what was tested is what runs, whatever default the platform would take
    if (portNumber.value !== null) typed.port = portNumber.value;
    if (username.value !== "") typed.username = username.value;
    if (password.value !== "") typed.password = password.value;
    return typed;
  }

  /** The connection of a tcp device as the test sends it; the creation adds the adapter. */
  function tcpResource(): Record<string, unknown> {
    return { kind: "tcp", host: host.value.trim(), port: tcpPort.value, mode: tcpMode.value };
  }

  /** A plugin with a single mode needs no choice. */
  function selectDefaultMode(): void {
    const [only] = tcpModes.value;
    if (tcpModes.value.length === 1 && only) tcpMode.value = only.key;
  }

  /** Is there a resource at this host and port already? The same way: use it (a second device at
   * the same adapter); another way: say so, because two resources must not share an endpoint. */
  async function matchTcpResource(): Promise<void> {
    existingResource.value = "";
    tcpConflict.value = "";
    const mode = chosenTcpMode.value;
    const wanted = tcpPort.value;
    if (!mode || wanted === null) return;
    const reply = await guard(() => session.api.get<{ items: TcpResourceInfo[] }>("/api/v1/setup/resources"));
    if (!reply) return;
    // the engine's identity of an endpoint is the lower-case host and the port; a trailing dot of a
    // fully qualified name is the same name
    const bare = (text: string) => text.trim().toLowerCase().replace(/\.$/, "");
    const name = bare(host.value);
    const same = reply.items.find((item) => bare(item.host) === name && item.port === wanted);
    if (!same) return;
    if (same.adapter === mode.adapter && same.serial_bus === mode.serial_bus) existingResource.value = same.id;
    else tcpConflict.value = same.id;
  }

  /** Is the http connection of this address there already? Only a plugin that shares its connection
   * (a second meter of one data logger) uses it, because two connections must not share an
   * endpoint; the login of the first device stays, it is the same logger. Another plugin gets
   * a connection of its own, as before. */
  async function matchHttpResource(): Promise<void> {
    httpShared.value = "";
    const wanted = portNumber.value;
    if (attachmentKind.value !== "network" || attachment.value?.shared !== true || chosenPreset.value) return;
    if (wanted === null || host.value.trim() === "") return;
    const reply = await guard(() => session.api.get<{ items: HttpResourceInfo[] }>("/api/v1/setup/resources?kind=http"));
    if (!reply) return;
    const bare = (text: string) => text.trim().toLowerCase().replace(/\.$/, "");
    const name = bare(host.value);
    const adapter = attachment.value?.adapter || "http";
    const same = reply.items.find((item) => bare(item.host) === name && item.port === wanted && item.adapter === adapter);
    if (same) httpShared.value = same.id;
  }

  /** Listen on the multicast group of the plugin: who sends there. */
  async function listenMulticast(): Promise<void> {
    multicastResult.value = null;
    const reply = await guard(() =>
      session.api.send<MulticastListenResult>("POST", "/api/v1/setup/multicast/listen", { plugin: pluginId.value }),
    );
    if (reply) multicastResult.value = reply;
  }

  /** The connection of a multicast device: group and port are the plugin's, the server fills them in. */
  function multicastDraft(): Record<string, unknown> {
    return { kind: "multicast" };
  }

  /** The multicast resource a new device uses: one on the same group and port if there is one, else
   * `multicast_<port>` with the group and port of the plugin. Returns the id and, if new, the resource. */
  async function multicastResourceFor(): Promise<{ id: string; created?: Record<string, unknown> }> {
    const given = attachment.value?.multicast;
    if (!given) return { id: "" };
    const reply = await session.api.get<{ items: MulticastResourceInfo[] }>("/api/v1/setup/resources?kind=multicast");
    const same = reply.items.find((item) => item.group === given.group && item.port === given.port);
    if (same) return { id: same.id };
    const id = `multicast_${given.port}`;
    return { id, created: { id, kind: "multicast", group: given.group, port: given.port } };
  }

  /** The batteries in reach. A radio that a running device uses already is used by this one too:
   * the test then borrows it. */
  async function searchBluetooth(): Promise<void> {
    bluetoothResult.value = null;
    existingResource.value = "";
    const reply = await guard(async () => {
      existingResource.value = (await bluetoothResourceFor()).known;
      return session.api.send<BluetoothSearchResult>("POST", "/api/v1/setup/bluetooth/search", {
        plugin: pluginId.value,
      });
    });
    if (reply) bluetoothResult.value = reply;
  }

  /** The radio of the configuration, if there is one, else a new resource for the default radio. */
  async function bluetoothResourceFor(): Promise<{ known: string; id: string; created?: Record<string, unknown> }> {
    const reply = await session.api.get<{ items: BluetoothResourceInfo[] }>("/api/v1/setup/resources?kind=bluetooth");
    const known = reply.items[0]?.id ?? "";
    if (known !== "") return { known, id: known };
    return { known, id: "bluetooth", created: { id: "bluetooth", kind: "bluetooth" } };
  }

  /** The battery the person chose or typed; its profile comes with it, "" while none is chosen. */
  function chooseBattery(chosen: AddressValue, profileKey: string): void {
    const found = plugin.value?.profiles?.find((p) => p.key === profileKey);
    address.value = chosen;
    profile.value = found?.key ?? "";
    variant.value = found ? variantName(found, "bluetooth") : "";
  }

  const chosenBattery = computed(() => bluetoothResult.value?.items.find((b) => b.address === address.value));
  /** The device that reads the battery at the address already; "": it is free. */
  const batteryHolder = computed(() => chosenBattery.value?.taken_by ?? "");
  const batteryReady = computed(
    () => address.value !== null && address.value !== "" && profile.value !== "" && batteryHolder.value === "",
  );
  /** The name suggested for a battery: never its address, because the name gets into the id, the
   * log and the messages that leave the house. */
  const batteryName = computed(() => {
    const battery = chosenBattery.value;
    if (battery) return `${battery.label} ${nameTail(battery.name)}`;
    const found = plugin.value?.profiles?.find((p) => p.key === profile.value);
    return found ? `${found.manufacturer} ${found.model}` : "";
  });

  /** The settings without the values of fields that do not show (the server refuses them as
   *  not applicable, and they would not be used). */
  function appliedSettings(): Record<string, unknown> {
    const fields = (plugin.value?.form ?? []).flatMap((step) => step.fields);
    const shown = new Set(visibleFields(fields, settings.value).map((f) => f.name));
    const known = new Set(fields.map((f) => f.name));
    return Object.fromEntries(Object.entries(settings.value).filter(([key]) => !known.has(key) || shown.has(key)));
  }

  function testBody(): Record<string, unknown> {
    const body: Record<string, unknown> = { plugin: pluginId.value, settings: appliedSettings() };
    // a connection a running device uses already: the test borrows it instead of opening another
    if (existingResource.value) body.resource = { id: existingResource.value };
    else if (preset.value) body.preset = preset.value;
    else if (attachmentKind.value === "tcp") body.resource = tcpResource();
    else if (attachmentKind.value === "multicast") body.resource = multicastDraft();
    else if (attachmentKind.value === "bluetooth") body.resource = { kind: "bluetooth" };
    else body.resource = attachmentKind.value === "network" ? networkResource() : resource.value;
    if (address.value !== null && address.value !== "") body.address = address.value;
    if (profile.value) body.profile = profile.value;
    if (variant.value) body.variant = variant.value;
    return body;
  }

  async function runTest(): Promise<void> {
    testResult.value = null;
    forgetCheck();
    const reply = await guard(() => session.api.send<TestResult>("POST", "/api/v1/setup/test", testBody()));
    if (reply) testResult.value = reply;
  }

  /** Ask the device again: back to the test step, which runs the test when it has no result. The
   * step list loses the check while there is no result, so the person must not stand on it. */
  function retest(): void {
    const at = steps.value.indexOf("test");
    testResult.value = null;
    forgetCheck();
    if (at >= 0) step.value = at;
  }

  /** The read values of the check, as a person compares them with the device. */
  const checkRows = computed<CompareRow[]>(() =>
    (testResult.value?.profile_check?.points ?? []).map((p) => ({
      point: p.point,
      label: p.name_text ?? p.point,
      value: shownValue(p),
      unit: p.unit,
      comparable: p.comparable,
    })),
  );

  /** What the feedback report knows of this device and test; null before there is a check block.
   * Of the connection only what the platform hands out for it: no host, no device path. */
  const feedbackInput = computed<Omit<ProfileReportInput, "verdict" | "note"> | null>(() => {
    const block = testResult.value?.profile_check;
    if (!block) return null;
    const identity = testResult.value?.identity ?? {};
    const attachment = attachmentKind.value;
    return {
      plugin: pluginId.value,
      profile: block.profile,
      variant: block.variant,
      contentHash: block.content_hash,
      programVersion: session.start?.version ?? "",
      pluginVersion: null,
      model: asText(identity.model),
      firmware: asText(identity.firmware),
      attachment: reportedAttachment(attachment),
      link: testResult.value?.link ?? null,
      points: block.points.map((p) => ({
        point: p.point,
        value: p.value === null ? null : String(p.value),
        unit: p.unit,
        verdict: p.verdict,
        compared: compared.value.includes(p.point),
      })),
      warnings: textsOf(identity.checks),
      known: [
        host.value,
        name.value,
        username.value,
        asText(identity.serial),
        ...(attachment === "bluetooth" ? [asText(address.value), chosenBattery.value?.name ?? ""] : []),
      ],
      raws: testResult.value?.raw_values ?? null,
      date: new Date().toISOString().slice(0, 10),
    };
  });

  /** The answer to "does the device show the same?": yes asks the server for the record that
   * confirms the profile at this device, with the shown values as compared; no and later leave
   * the device unconfirmed (it reads all the same). */
  async function answerCheck(answer: "yes" | "no" | "later"): Promise<void> {
    const block = testResult.value?.profile_check;
    if (answer !== "yes" || !block) return;
    compared.value = pickCompared(checkRows.value).map((row) => row.point);
    if (compared.value.length === 0) return;
    const identity = testResult.value?.identity ?? {};
    const reply = await guard(() =>
      session.api.send<{ profile_check: ProfileCheckEntry }>("POST", "/api/v1/setup/profile-check", {
        plugin: pluginId.value,
        profile: block.profile,
        variant: block.variant,
        compared: compared.value,
        model: identity.model ?? "",
        firmware: identity.firmware ?? "",
      }),
    );
    if (reply) profileCheckRecord.value = reply.profile_check;
  }

  /** The id of the new instance: from its name, with a number when that is taken. */
  async function freeId(): Promise<string> {
    const reply = await session.api.get<{ items: { id: string }[] }>("/api/v1/integrations");
    const taken = new Set(reply.items.map((i) => i.id));
    return freeIdOf(slug(name.value) || pluginId.value, taken);
  }

  function sharedResource(): string {
    return existingResource.value === "" ? httpShared.value : "";
  }

  /** The addresses the devices at the connection this one shares use already: a second device at
   * one of them would read the same device twice. */
  const takenAddresses = ref<TakenAddress[]>([]);
  async function loadTakenAddresses(): Promise<void> {
    takenAddresses.value = [];
    const known = existingResource.value || sharedResource();
    if (!known) return;
    const url = `/api/v1/setup/resources?taken=${encodeURIComponent(known)}`;
    const reply = await guard(() => session.api.get<{ items: TakenAddress[] }>(url));
    if (reply) takenAddresses.value = reply.items;
  }
  /** The device that uses the address in the field already; null: it is free. */
  const addressHolder = computed<TakenAddress | null>(() => {
    const key = addressKey(address.value);
    return key === "" ? null : (takenAddresses.value.find((taken) => taken.address === key) ?? null);
  });

  function isNetwork(): boolean {
    return attachmentKind.value === "network" || preset.value !== "";
  }

  /** The resource the instance uses: one that exists, one it shares, or a new one named after it. */
  function resourceIdFor(id: string): string {
    const known = existingResource.value || sharedResource();
    if (known) return known;
    if (attachmentKind.value === "tcp") return `${id}_tcp`;
    return isNetwork() ? `${id}_net` : `${id}_port`;
  }

  function integrationOf(id: string, resourceId: string): Record<string, unknown> {
    const integration: Record<string, unknown> = {
      id,
      plugin: pluginId.value,
      settings: appliedSettings(),
    };
    if (name.value.trim() !== "") integration.title = name.value.trim();
    if (attachmentKind.value !== "none") {
      const connection: Record<string, unknown> = { resource: resourceId };
      if (address.value !== null && address.value !== "") connection.address = address.value;
      integration.connection = connection;
    }
    const entities = entityRoles(roles.value, testResult.value?.entities ?? []);
    if (Object.keys(entities).length > 0) integration.entities = entities;
    if (profile.value) integration.profile = profile.value;
    if (variant.value) integration.variant = variant.value;
    if (profileCheckRecord.value) integration.profile_check = profileCheckRecord.value;
    return integration;
  }

  function newTcpResource(resourceId: string): Record<string, unknown> | undefined {
    const mode = chosenTcpMode.value;
    if (!mode) return undefined;
    return {
      id: resourceId,
      kind: "tcp",
      adapter: mode.adapter,
      host: host.value.trim(),
      port: tcpPort.value,
      ...(mode.serial_bus ? { serial_bus: true } : {}),
    };
  }

  /** The resource to create with the instance; undefined: it uses one that exists, or none. */
  function newResource(resourceId: string): Record<string, unknown> | undefined {
    if (attachmentKind.value === "none" || existingResource.value || sharedResource()) return undefined;
    const adapter = attachment.value?.adapter || "http";
    const given = chosenPreset.value;
    if (given) {
      return {
        id: resourceId,
        kind: "http",
        adapter,
        host: given.host,
        ...(given.port !== null ? { port: given.port } : {}),
        tls: given.tls,
      };
    }
    if (attachmentKind.value === "tcp") return newTcpResource(resourceId);
    if (isNetwork()) return { id: resourceId, adapter, ...networkResource() };
    return resource.value ? { id: resourceId, ...resource.value } : undefined;
  }

  function refusal(caught: ApiError): CreateOutcome {
    if (caught.code === "stale_revision") {
      const active = caught.params.active;
      return { ok: false, kind: "stale", active: typeof active === "number" ? active : null };
    }
    if (caught.code === "invalid") {
      const issues = issuesOf(caught.body);
      return { ok: false, kind: "invalid", issues };
    }
    if (caught.code === "start_failed" || caught.code === "resource_unavailable") {
      return { ok: false, kind: "failed", code: caught.code, rolledBack: caught.body.rolled_back === true };
    }
    return { ok: false, kind: "other", error: caught };
  }

  /** The resource of a device the wizard searched for; null: any other way of connecting. */
  async function searchedResource(): Promise<{ id: string; created?: Record<string, unknown> } | null> {
    if (attachmentKind.value === "multicast") return multicastResourceFor();
    return attachmentKind.value === "bluetooth" ? bluetoothResourceFor() : null;
  }

  async function create(): Promise<CreateOutcome> {
    busy.value = true;
    error.value = null;
    try {
      const master = await session.api.get<MasterDoc>("/api/v1/config/master");
      const id = await freeId();
      const shared = await searchedResource();
      const resourceId = shared ? shared.id : resourceIdFor(id);
      const body: Record<string, unknown> = { base_revision: master.revision, integration: integrationOf(id, resourceId) };
      const created = shared ? shared.created : newResource(resourceId);
      if (created) body.resource = created;
      const reply = await session.api.send<{ state: string }>("POST", "/api/v1/integrations", body);
      return { ok: true, state: reply.state, id };
    } catch (error_) {
      if (!(error_ instanceof ApiError)) throw error_;
      error.value = error_;
      return refusal(error_);
    } finally {
      busy.value = false;
    }
  }

  /** The profile of the profile step, else the first (a plugin with one profile has no step);
   * it becomes the profile and serial variant of the device. */
  function chooseSerialProfile(): SetupProfile | undefined {
    const profiles = plugin.value?.profiles;
    const chosen = profiles?.find((p) => p.key === profile.value) ?? profiles?.[0];
    profile.value = chosen?.key ?? "";
    variant.value = chosen ? variantName(chosen, "serial") : "";
    return chosen;
  }

  /** The line of a serial device: the resource of the port with the settings of its profile. */
  function chooseSerialPort(choice: SerialPortInfo): void {
    const chosen = chooseSerialProfile();
    // the address is the device's on the bus, not a setting of the line
    const defaults = chosen?.variants.find((v) => v.name === variant.value)?.defaults ?? {};
    resource.value = {
      kind: "serial",
      adapter: attachment.value?.adapter ?? "",
      device: choice.device,
      ...lineOf(attachment.value?.defaults ?? {}),
      ...lineOf(defaults),
    };
    if (choice.busy?.startsWith("resource:")) existingResource.value = choice.busy.slice("resource:".length);
  }

  /** The line of a Modbus device is set at the device, so the person can enter it here. A line that
   * is in use already keeps its settings, and other protocols fix theirs. */
  const lineAdjustable = computed(
    () => attachmentKind.value === "serial" && resource.value?.adapter === "modbus_rtu" && existingResource.value === "",
  );

  /** Another setting of the line: what was tested before was tested with the old one. */
  function setLine(change: Pick<ResourceDraft, "baudrate" | "parity" | "stopbits">): void {
    if (!resource.value) return;
    resource.value = { ...resource.value, ...change };
    testResult.value = null;
    forgetCheck();
  }

  /** The resource of the chosen port, with the line settings of the kind of device. */
  function choosePort(choice: SerialPortInfo): void {
    listenResult.value = null;
    testResult.value = null;
    forgetCheck();
    existingResource.value = "";
    if (attachmentKind.value === "serial") chooseSerialPort(choice);
    else resource.value = { kind: "serial_stream", device: choice.device };
  }

  function next(): void {
    if (step.value < steps.value.length - 1) step.value += 1;
  }

  /** Create the device although its test failed: on to the step after the test and its check
   * (there is nothing to compare). */
  function createAnyway(): void {
    const at = steps.value.indexOf("check");
    if (at >= 0) step.value = at + 1;
    else next();
  }

  function back(): void {
    if (step.value > 0) step.value -= 1;
  }

  function reset(): void {
    step.value = 0;
    kindQuery.value = "";
    pluginId.value = "";
    attachmentKind.value = "";
    preset.value = "";
    tcpMode.value = "";
    tcpConflict.value = "";
    httpShared.value = "";
    host.value = "";
    port.value = "";
    username.value = "";
    password.value = "";
    resource.value = null;
    existingResource.value = "";
    settings.value = {};
    address.value = null;
    suggestedAddress.value = null;
    profile.value = "";
    variant.value = "";
    listenResult.value = null;
    multicastResult.value = null;
    bluetoothResult.value = null;
    testResult.value = null;
    forgetCheck();
    roles.value = {};
    name.value = "";
    busy.value = false;
    error.value = null;
  }

  return {
    plugins,
    ports,
    step,
    kindQuery,
    steps,
    pluginId,
    plugin,
    setup,
    attachment,
    attachmentKind,
    preset,
    tcpMode,
    tcpModes,
    chosenTcpMode,
    tcpPort,
    suggestedPort,
    suggestedAddress,
    tcpReady,
    tcpConflict,
    httpShared,
    matchHttpResource,
    tcpResource,
    selectDefaultMode,
    matchTcpResource,
    chosenPreset,
    host,
    port,
    portNumber,
    username,
    password,
    formStep,
    choosePlugin,
    chooseProfile,
    resource,
    existingResource,
    lineAdjustable,
    setLine,
    takenAddresses,
    loadTakenAddresses,
    addressHolder,
    settings,
    address,
    profile,
    variant,
    listenResult,
    multicastResult,
    listenMulticast,
    bluetoothResult,
    searchBluetooth,
    chooseBattery,
    batteryHolder,
    batteryReady,
    batteryName,
    testResult,
    compared,
    profileCheckRecord,
    feedbackInput,
    checkRows,
    answerCheck,
    retest,
    roles,
    name,
    busy,
    error,
    loadPlugins,
    loadPorts,
    listen,
    runTest,
    create,
    choosePort,
    next,
    createAnyway,
    back,
    reset,
  };
});

/** An address as typed: a number (unit id), a text, or none. */
export type AddressValue = string | number | null;

/** An address as the server compares it: 225, "225" and " 0225 " are one device. Empty: none. */
export function addressKey(address: AddressValue): string {
  if (address === null) return "";
  const text = String(address).trim();
  return /^[+-]?\d+$/.test(text) ? String(Number.parseInt(text, 10)) : text;
}

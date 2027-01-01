export interface UiStart {
  language: "de" | "en";
  /** False while nobody chose the language of the platform: the page may follow the browser. */
  language_explicit?: boolean;
  setup_pending: boolean;
  setup_local: boolean;
  version: string;
  /** The platform runs as a service and starts again after a stop. */
  restart_available: boolean;
  /** How the platform was installed: the way to update differs (missing from older platforms). */
  install_kind?: "service" | "container" | "other";
  /** Only while the setup is pending and the page is opened on the device itself. */
  restore?: { confirmed: boolean; failed: string | null; applied?: boolean };
}

/** What a checked backup holds. */
export interface RestoreInfo {
  created: string;
  version: string;
  databases: string[];
  missing: string[];
  configuration: boolean;
  secrets: boolean;
  operators: string[];
}

export interface RestoreStatus {
  state: "idle" | "uploading" | "uploaded" | "checking" | "checked" | "confirmed";
  problem: string | null;
  info: RestoreInfo | null;
  restart_available?: boolean;
}

export const ROLES = ["viewer", "operator"] as const;
export type Role = (typeof ROLES)[number];

export interface LoginReply {
  token: string;
  role: Role;
  expires_at: string;
}

/** A user as `GET /api/v1/auth/users` lists it. */
export interface UserItem {
  name: string;
  role: Role;
  disabled: boolean;
  created_at: string;
}

/** An access token as `GET /api/v1/auth/tokens` lists it. */
export interface TokenItem {
  id: number;
  user: string | null;
  role: Role;
  label: string;
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
}

/** What `GET /api/v1/auth/me` says about the caller. */
export interface Me {
  name: string | null;
  role: Role;
  token_id: string | null;
}

export type OutputKind = "switch" | "light" | "roller" | "value";
export const ATTACHED = ["light", "socket", "door", "cover", "other"] as const;
export type Attached = (typeof ATTACHED)[number];
export type OutputAction = "state" | "level" | "position" | "up" | "down" | "stop" | "pulse";

export interface OutputSettings {
  allowed: boolean;
  attached: Attached | null;
  confirm: boolean;
  name: string;
}

export interface OutputLimits {
  minimum: string;
  maximum: string;
  step: string | null;
  /** The values a device accepts when it knows only a list; empty otherwise. */
  values: string[];
  unit: string | null;
}

export interface OutputValue {
  entity_id: string;
  point: string;
  entity_type: string;
  action: OutputAction | null;
  writable: boolean;
  /** What may be written to the value; numbers as text. */
  limits?: OutputLimits;
}

export interface OutputItem {
  device_uid: string | null;
  device_key: string;
  instance: string;
  key: string;
  kind: OutputKind | null;
  editable: boolean;
  attached_choices: Attached[];
  settings: OutputSettings;
  withdrawn: boolean;
  blocked: "control_off" | "output_not_released" | "device_unavailable" | null;
  values: OutputValue[];
}

export interface OutputsReply {
  control_active: boolean;
  items: OutputItem[];
}

export interface ControlDoc {
  active: boolean;
  source: "yaml" | "version" | "default";
  editable: boolean;
  revision: number | null;
  unsaved_off: boolean;
}

export type CommandStateName =
  | "requested"
  | "validated"
  | "queued"
  | "sent"
  | "pending_confirmation"
  | "confirmed"
  | "unconfirmed"
  | "failed"
  | "rejected"
  | "unknown";

export interface CommandSubmission {
  id: number;
  state: CommandStateName;
  duplicate_of: number | null;
  reason: string | null;
  retry_after: number | null;
}

export interface CommandRecord {
  id: number;
  key: string | null;
  entity_id: string;
  setpoint: string;
  origin: "user" | "automation" | "optimization";
  actor: string | null;
  state: CommandStateName;
  reason: string | null;
  readback: string | null;
  duplicates: number;
  created_at: string;
}

export interface CommandStep {
  at: string;
  state: CommandStateName;
  reason: string | null;
}

export interface Location {
  latitude: number | null;
  longitude: number | null;
  elevation: number;
  timezone: string | null;
}

export interface Section<T> {
  value: T;
  source: "yaml" | "version" | "default";
  editable: boolean;
}

export interface MasterDoc {
  revision: number | null;
  restart_required: boolean;
  sections: {
    name: Section<string>;
    language: Section<"de" | "en">;
    location: Section<Location>;
    device_order: Section<string[]>;
  };
}

export interface MasterValues {
  name: string;
  language: "de" | "en";
  location: Location;
  /** The kinds of devices (plugins) in the order of the device list; the others follow. */
  device_order: string[];
}

export interface Issue {
  path: (string | number)[];
  code: string;
  params: Record<string, unknown>;
  message: string;
  hint: string;
}

export interface Health {
  status: "ok" | "degraded" | "diagnose" | "starting";
  mode: string | null;
  version: string;
  config_version?: { restart_required: boolean } | null;
}

/** What `GET /api/v1/system` reads; a value that cannot be read is null, never 0. */
export interface SystemReading {
  cpu_percent: number | null;
  memory_total: number | null;
  memory_used: number | null;
  /** 0 total: the system has no swap. */
  swap_total: number | null;
  swap_used: number | null;
  cpu_freq_mhz: number | null;
  /** Bytes in use of the database, and its limit (0: none); null: there is nothing to measure. */
  database_used: number | null;
  database_limit: number | null;
  disk_total: number | null;
  disk_used: number | null;
  /** Sunrise and sunset of today at the place of the plant, as local time with offset
   * ("2026-12-06T08:03+01:00"); null without a place and in polar day or night. */
  sunrise: string | null;
  sunset: string | null;
}

/** What `GET /api/v1/system/update` reads: the running version and whether a newer release is out. */
export interface UpdateStatus {
  current: string;
  /** null: not checked yet or the check failed. */
  latest: string | null;
  newer: boolean;
  checked_at: string | null;
  url: string | null;
  enabled: boolean;
}

export interface SetupField {
  name: string;
  kind: string;
  required: boolean;
  default: unknown;
  minimum: number | null;
  maximum: number | null;
  choices: string[];
  /** The text of an entry of a list, by the entry as text; without one the entry itself shows. */
  choice_labels?: Record<string, string>;
  label: string;
  help: string;
  secret: boolean;
  visible_when: Record<string, unknown> | null;
  fields?: SetupField[];
  item?: SetupField;
}

export interface SetupStep {
  key: string;
  title: string;
  fields: SetupField[];
}

export interface SetupProfile {
  key: string;
  manufacturer: string;
  model: string;
  /** The name, hint and group the plugin gives the profile for the profile step (empty: none). */
  title?: string;
  hint?: string;
  group?: string;
  /** verified_document, field_tested or unverified: an unverified profile is checked at the device. */
  verification?: string;
  /** The profile has a point with the role pv_production: such a device may be silent at night. */
  produces_pv?: boolean;
  variants: { name: string; defaults: Record<string, unknown> }[];
}

export interface SetupPreset {
  key: string;
  label: string;
  host: string;
  port: number | null;
  tls: boolean;
}

/** A way of reaching a device over the network (attachment kind tcp): the adapter of the resource,
 * whether it is a serial bus behind a network adapter, its name and its usual port. */
export interface TcpModeInfo {
  key: string;
  adapter: string;
  serial_bus: boolean;
  label: string;
  default_port: number | null;
}

/** A tcp resource of the configuration, as far as the wizard compares it. */
export interface TcpResourceInfo {
  id: string;
  host: string;
  port: number;
  adapter: string;
  serial_bus: boolean;
}

/** An address a device at a connection uses already, with the id and the title of that device. */
export interface TakenAddress {
  address: string;
  id: string;
  title: string;
}

/** A multicast resource of the configuration, as far as the wizard compares it. */
export interface MulticastResourceInfo {
  id: string;
  group: string;
  port: number;
  interface: string;
}

/** A sender heard on a multicast group; label, summary and taken_by come from the network or the
 * configuration and are shown as text only. */
export interface MulticastSender {
  address: string;
  label: string;
  summary: string;
  taken_by: string;
}

export interface MulticastListenResult {
  items: MulticastSender[];
  heard: number;
  truncated: boolean;
}

/** A Bluetooth radio of the configuration; `device` is empty for the default one. */
export interface BluetoothResourceInfo {
  id: string;
  device: string;
}

/** A battery in reach that the plugin recognizes; `name` comes from the radio and is shown as text only. */
export interface FoundBattery {
  address: string;
  name: string;
  label: string;
  profile: string;
  signal: "good" | "fair" | "weak";
  taken_by: string;
}

/** `others`: how many other Bluetooth devices were in reach. */
export interface BluetoothSearchResult {
  items: FoundBattery[];
  others: number;
}

/** An http resource of the configuration, as far as the wizard compares it. */
export interface HttpResourceInfo {
  id: string;
  host: string;
  port: number;
  adapter: string;
  tls: boolean;
}

export interface SetupAttachment {
  kinds: ("none" | "serial_stream" | "serial" | "network" | "tcp" | "multicast" | "bluetooth")[];
  /** The fixed group and port of the kind multicast. */
  multicast?: { group: string; port: number };
  tcp_modes?: TcpModeInfo[];
  adapter: string;
  defaults: Record<string, unknown>;
  shared: boolean;
  default_port: number | null;
  tls: "off" | "optional" | "required";
  auth: boolean;
  presets: SetupPreset[];
}

/** How the plugin is set up: the connection it needs and the steps of the wizard, in order. */
export interface SetupDeclaration {
  attachment: SetupAttachment;
  steps: string[];
}

export interface SetupPlugin {
  id: string;
  name: string;
  kind?: "device" | "service";
  /** The section of the first step of the wizard (manifest `category`); empty: none named. */
  category?: string;
  description?: string;
  setup?: SetupDeclaration;
  form: SetupStep[];
  suggested_roles: Record<string, string>;
  profiles?: SetupProfile[];
}

export interface SerialPortInfo {
  device: string;
  path: string;
  vendor_id: string | null;
  product_id: string | null;
  serial: string | null;
  description: string;
  busy: string | null;
  /** Own links right in /dev (udev SYMLINK+=), sorted; the first is `device`. */
  names?: string[];
  /** The USB socket chain, "1.2"; null for an internal port. */
  usb_port?: string | null;
  /** Adapter of the resource that holds the port (a shared Schüco bus names "schueco"). */
  busy_adapter?: string | null;
}

/** The line settings and what the telegram of a meter told, as listening found them. */
export interface ListenFound {
  baudrate: number;
  bytesize: number;
  parity: string;
  stopbits: number;
  format: string;
  server_id?: string;
  manufacturer?: string;
  known?: string[];
  unknown?: string[];
  coarse_counters?: boolean;
}

export interface ListenResult {
  device: string;
  found: ListenFound | null;
  tried: unknown[];
}

export interface TestEntity {
  point: string;
  value: string | number | boolean | null;
  quality: string | null;
  unit?: string | null;
  /** What the profile says: the kind of value, its name and the texts of its codes, in the language of the user. */
  entity_type?: string | null;
  name_text?: string;
  value_texts?: Record<string, string>;
  role_default: string | null;
  role_suggested: string | null;
}

/** A read value as the platform sends it: text, a truth value, or nothing. */
export type ReadValue = string | boolean | null;

/** One measurement of the check of an unverified profile at the device. */
export interface ProfileCheckPoint {
  point: string;
  raw: string | null;
  value: ReadValue;
  unit: string | null;
  /** The name of the point and the texts of its codes, in the language of the user. */
  name_text?: string;
  value_texts?: Record<string, string>;
  /** plausible, out_of_range, invalid_value, not_read or error. */
  verdict: string;
  /** Whether the value can be compared with the display: plausible and not zero. */
  comparable: boolean;
}

/** What the connection test says about an unverified profile (the block `profile_check`). */
export interface ProfileCheckBlock {
  required: boolean;
  profile: string;
  variant: string;
  content_hash: string;
  /** no_answer or address_rejected: why nothing can be compared. */
  problem: string | null;
  points: ProfileCheckPoint[];
}

/** The hourly statistics of one value (`GET /api/v1/statistics/{entity_id}`). */
export interface StatisticsReply {
  items: {
    start: string;
    hours: number;
    valid_seconds: number;
    mean: string | null;
    minimum: string | null;
    maximum: string | null;
    increase: string | null;
    energy_positive: string | null;
    energy_negative: string | null;
  }[];
}

export interface StoredPoint {
  t: string;
  value_type: string;
  value: unknown;
  quality: string;
}
/** `GET /api/v1/history/{entity_id}`: the stored values, or a level of the statistics. */
export type HistoryReply =
  | { level: "raw"; thinned: boolean; points: StoredPoint[] }
  | { level: "hour" | "day" | "month" | "year"; items: StatisticsReply["items"] };

/** The profile an instance reads with, confirmed or not (`profile_in_use` of an integration). */
export interface ProfileInUse {
  profile: string;
  variant: string;
  content_hash: string;
  /** As the device told them; empty before it answered. */
  model: string;
  firmware: string;
}

/** The confirmation record of an integration entry (`profile_check`). */
export interface ProfileCheckEntry {
  profile: string;
  variant: string;
  content_hash: string;
  model: string;
  firmware: string;
  confirmed_at: string;
  compared: string[];
}

/** What a device told about itself in a test, and how it fits the chosen profile. */
export interface TestIdentity {
  model?: string | null;
  firmware?: string | null;
  serial?: string | null;
  /** Codes of what does not fit, such as model_mismatch. */
  checks?: string[];
  suggestions?: string[];
  firmware_unchecked?: string[];
}

/** How a device is reached: the protocol, the settings of a serial line or the port, and the
 * address on the bus. The platform leaves out host and device path. */
export interface LinkFacts {
  adapter: string;
  baudrate?: number;
  bytesize?: number;
  parity?: string;
  stopbits?: number;
  port?: number;
  address?: string;
}

export interface TestResult {
  ok: boolean;
  /** Why a network test failed: auth_required, auth_failed, timeout, unreachable or not_a_device. */
  problem?: string | null;
  state: string;
  exit_code?: number;
  device?: Record<string, unknown>;
  identity?: TestIdentity | null;
  entities: TestEntity[];
  items: unknown[];
  /** Notes of the plugin about what the test found, in the language of the platform. */
  hint_texts?: string[];
  profile_check?: ProfileCheckBlock;
  /** The raw values of this test for the feedback report; only with a `profile_check`. */
  raw_values?: RawValues;
  /** How the test reached the device (absent when there was nothing to ask over). */
  link?: LinkFacts;
}

export interface ResourceDraft {
  kind: string;
  device: string;
  baudrate?: number;
  bytesize?: number;
  parity?: string;
  stopbits?: number;
  adapter?: string;
}

export type LogLevel = "DEBUG" | "INFO" | "WARNING" | "ERROR";

export interface LogEntry {
  seq: number;
  time: string;
  level: LogLevel;
  logger: string;
  message: string;
  exception?: string;
}

export interface LogPage {
  items: LogEntry[];
  last_seq: number;
}

/** What a target gets of one device: all values, none, or these points. */
export type Choice = "all" | "none" | string[];

export interface ExportSelection {
  new_devices: boolean;
  devices?: Record<string, Choice>;
}

export type Tone = "ok" | "warn" | "bad" | "idle";

/** What the platform tells about a target that sends from the history. */
export interface Delivery {
  /** null: it does not run, which is not "ok". */
  state: string | null;
  cause: string;
  last_success: string | null;
  backlog_age_seconds: number | null;
  gap: [string, string] | null;
  peer: string;
  never_recorded: { uid: string; name: string }[];
  never_recorded_total: number;
}

export interface ExportTarget {
  id: string;
  plugin: string;
  /** Empty: the page shows the id. */
  title: string;
  /** false: it stands in the configuration file. */
  editable: boolean;
  /** null: the platform filters nothing. */
  selection: ExportSelection | null;
  file_filter: boolean;
  state: string | null;
  counters: Record<string, number>;
  connection: { peer: string; connected: boolean } | null;
  /** null: it does not send from the history. */
  delivery: Delivery | null;
}

export interface ExportsReply {
  revision: number | null;
  items: ExportTarget[];
}

export interface BrokerTestReply {
  ok: boolean;
  /** Of a broker unreachable, auth_required, auth_failed, refused or not_a_broker; of a server
   * unreachable, auth_required, auth_failed, not_allowed, unknown_target, not_recognized or
   * invalid_settings. */
  problem: string | null;
  /** With invalid_settings: what is wrong at which setting; nothing was sent. */
  issues?: Issue[];
}

export interface TargetChange {
  new_devices?: boolean;
  devices?: Record<string, Choice>;
}

/** What can be chosen for a computed value (`GET /setup/catalog`). */
export interface CatalogReply {
  measurement_classes: { key: string; units: string[] | null; counter: boolean }[];
  units: string[];
}

/** One finding of `POST /setup/check`; message and hint are in the platform language. */
export interface Finding {
  severity: "error" | "hint";
  code: string;
  index: number | null;
  field: string | null;
  input: number | null;
  params: Record<string, unknown>;
  message: string;
  hint: string;
}

export interface Preview {
  value: string | null;
  incomplete: boolean;
  reason: { code: string; names: string[]; message: string } | null;
}

export interface CheckReply {
  revision: number | null;
  uids: Record<string, string>;
  findings: Finding[];
  previews: Record<string, Preview>;
}

/** A rule of the automations as stored; `trigger` and `action` are read only for their summary. */
export interface AutomationRule {
  id: string;
  name: string;
  enabled?: boolean;
  min_interval_seconds?: number;
  trigger: Record<string, Record<string, unknown>>[];
  condition?: unknown;
  action: Record<string, Record<string, unknown>>[];
}

export interface AutomationStatus {
  id: string;
  enabled: boolean;
  last_fired: string | null;
  result: "ok" | "partial" | "failed" | "skipped" | null;
  reason: string | null;
  fired: number;
  incomplete: string[];
}

export interface AutomationItem {
  rule: AutomationRule;
  status: AutomationStatus | null;
}

/** Where the messages of rules can go. */
export interface AutomationTargets {
  /** Notifications are switched on: a message to a person can go out. */
  notify_available: boolean;
  /** The MQTT broker resources and whether each is connected now. */
  brokers: { id: string; connected: boolean }[];
}

export interface AutomationsDoc {
  revision: number | null;
  from_yaml: boolean;
  items: AutomationItem[];
  /** Older servers do not send it. */
  targets?: AutomationTargets;
}

export interface NotificationDevice {
  id: string;
  name: string;
  watched: boolean;
  /** Only the broker it reports to is watched. */
  limited: boolean;
  night: {
    /** It produces solar power: it may be silent at night. */
    asked: boolean;
    /** null: nobody has answered yet. */
    answer: boolean | null;
    own_times: boolean;
    editable: boolean;
  };
}

export interface NotificationOutage {
  id: string;
  name: string;
  since: string;
  reported: boolean;
}

/** A state of charge that can stand for a battery or a shunt; empty uids: not reported. */
export interface BatteryCandidate {
  soc: string;
  name: string;
  remaining: string;
  capacity: string;
  /** Its power with a direction; empty: none, or more than one. */
  power: string;
  value: string | null;
  capacity_value: string | null;
}
export interface BatteryGroupDoc {
  name: string;
  /** null: nothing was compared yet, or there is no shunt. */
  level: "ok" | "hint" | "warning" | null;
  level_since: string | null;
  soc: string | null;
  remaining: string | null;
  capacity: string | null;
  reference: { name: string | null; value: string | null } | null;
  deviation: string | null;
  /** What keeps the group from being calculated; name: null for a device that is gone. */
  gaps: { name: string | null; gap: "missing" | "invalid" | "old" | "implausible"; since: string | null }[];
  batteries: {
    name: string | null;
    soc: string | null;
    remaining: string | null;
    capacity: string | null;
    capacity_typed: boolean;
    cell_delta: string | null;
    measured_at: string | null;
  }[];
}

export interface NotificationsDoc {
  revision: number | null;
  from_yaml: boolean;
  enabled: boolean;
  after_minutes: number;
  /** Also tell when a backup fails; older servers do not send it. */
  backup?: boolean;
  location_set: boolean;
  channel: NotificationChannel;
  /** topic: null for a viewer. */
  ntfy: { server: string; topic: string | null; topic_set: boolean; token_set: boolean };
  /** chat_id: null for a viewer; the token is never sent. */
  telegram: { token_set: boolean; chat_id: string | null; chat_set: boolean; chat_name: string };
  devices: NotificationDevice[];
  outages: NotificationOutage[];
  delivery: { waiting: number; dropped: number; last_delivered: string | null; problem: string | null };
}

/** A target as it is sent: what is not named stays, token null removes it. */
export interface NotificationTarget {
  server: string;
  topic?: string;
  token?: string | null;
}

export type NotificationChannel = "ntfy" | "telegram";

/** The Telegram target as it is sent: a token that is not named stays. */
export interface TelegramSettings {
  token?: string;
  chat_id: string;
  chat_name: string;
}

export interface TelegramChat {
  id: string;
  type: "private" | "group" | "supergroup";
  name: string;
}

/** The bot of a token and the chats that wrote to it lately, the newest first. */
export interface TelegramChats {
  bot: { username: string; name: string };
  chats: TelegramChat[];
}

export type BackupState =
  | "off"
  | "target_unusable"
  | "key_unreadable"
  | "waiting_for_password"
  | "failed"
  | "ok";

export interface BackupSettingsValues {
  enabled: boolean;
  time: string;
  keep: number;
  target: string;
}

/** The copy of every backup to another server over SFTP. */
export interface BackupRemoteSettings {
  enabled: boolean;
  host: string;
  port: number;
  user: string;
  folder: string;
  /** "<type> <base64>", as confirmed; empty while none is. */
  host_key: string;
  auth: "key" | "password";
}

/** What the page shows of the copy; host, user, folder, key and paths are empty or null for a
 * viewer. */
export interface BackupRemote {
  /** OpenSSH is there (Linux only). */
  available: boolean;
  settings: BackupRemoteSettings;
  fingerprint: string | null;
  public_key: string | null;
  /** A password is stored; it is never sent to the page. */
  password_set: boolean;
  /** Where the files go on the server, with the folder of this device. */
  device_folder: string | null;
  /** Switched on and complete: a copy follows every backup. */
  active: boolean;
  running: boolean;
  last_copy: string | null;
  last_error: string | null;
}

/** A change of the backup settings as typed: a keep that is no number goes as text, and the
 * platform says what is wrong with it. */
export type BackupSettingsChange = Partial<
  Omit<BackupSettingsValues, "keep"> & { keep: number | string; remote: Partial<BackupRemoteSettings & { password: string }> }
>;

export interface BackupFile {
  name: string;
  size: number;
  created: string;
}

/** `GET /backups`. `folder` is null and `settings.target` empty for a viewer. */
export interface BackupDoc {
  state: BackupState;
  running: boolean;
  enabled: boolean;
  last_success: string | null;
  last_error: string | null;
  next_run: string | null;
  same_device: boolean;
  /** Where the folder lies; older servers do not send it. */
  target_kind?: "network" | "other_device" | "same_device" | "unknown";
  owner: { name: string; since: string } | null;
  folder: string | null;
  items: BackupFile[];
  settings: BackupSettingsValues;
  /** Older servers do not send it. */
  remote?: BackupRemote;
  settings_editable: boolean;
  revision: number | null;
  restart_required: boolean;
}

/** The capture for a missing device (`/setup/submission`). */
export type SubmissionConnection = "serial_listen" | "modbus_tcp" | "modbus_rtu" | "http" | "pi_query" | "other";
export type ReadingKind = "counter" | "power" | "other";

/** A value read off the device; kind "" follows from the unit. */
export interface ReadingRow {
  name: string;
  value: string;
  unit: string;
  kind: ReadingKind | "";
}

export interface SubmissionCapture {
  draft: string;
  snapshots: number;
  state: "checked" | "unchecked";
  replaced: string[];
  /** A serial capture of mostly 0x00 or 0xFF bytes: the line settings are probably wrong. */
  suspect: boolean;
}

export interface RegisterSpan {
  table: "holding" | "input";
  start: number;
  count: number;
}

export interface SubmissionPreview {
  filename: string;
  text: string;
  view: string;
  state: "checked" | "unchecked";
  replaced: string[];
  has_readings: boolean;
  captures: { label: string; dropped: boolean; blocks: RegisterSpan[] }[];
}

/** The raw values of a device for the report on its profile, as the platform prepared them:
 * without the serial number, the content of text points and the query of a request. */
export interface RawRequest {
  request: string;
  points: string[];
  /** `ok`, `empty`, `split`, `not_tried`, `reader_failed` or the code of a communication error. */
  result: string;
}

export interface RawGroup {
  group: string;
  started_at: string | null;
  error: string | null;
  requests: RawRequest[];
}

export type RawKind = "words" | "bits" | "bytes" | "number" | "text" | "text_withheld" | "none";

export interface RawPoint {
  point: string;
  group: string;
  role: "measured" | "helper" | "computed" | "postprocess";
  address: Record<string, unknown> | null;
  decode: string | null;
  raw: unknown;
  raw_kind: RawKind;
  truncated: boolean;
  decoded: ReadValue;
  value: ReadValue;
  unit: string | null;
  quality: string | null;
  reason: string | null;
  refs: string[];
}

export interface RawBlock {
  profile: string;
  variant: string;
  addressing: string;
  defaults: Record<string, string>;
  groups: RawGroup[];
  points: RawPoint[];
  withheld: number;
}

/** The last telegram of an electricity meter, without the meter number. */
export interface MeterValue {
  code: string;
  raw: string | null;
  scaler: number;
  unit: number | null;
  point: string | null;
  text: boolean;
  /** D0: number and unit as the meter wrote them. */
  sent?: string | null;
}

export interface MeterMessage {
  format: "sml" | "d0" | "speedwire" | "solar_api";
  telegram: string | null;
  telegram_encoding: "hex" | "text";
  size: number;
  values: MeterValue[];
  received_at: string;
  dropped: number;
  failed: number;
  plugin_version?: string;
}

export type RawValues =
  | { kind: "profile"; blocks: RawBlock[] }
  | { kind: "message"; message: MeterMessage | null }
  | { kind: "none" };

export type EnergySpan = "day" | "month" | "year";
export type EnergyQuantity =
  | "pv_production"
  | "grid_import"
  | "grid_export"
  | "battery_charge"
  | "battery_discharge"
  | "house_consumption";

/** One quantity of a period; numbers are texts, null is "not known" and never 0. */
export interface EnergyValue {
  energy_kwh: string | null;
  status: "complete" | "partial" | "not_computable" | "not_assigned";
  origin: "measured" | "calculated";
}
export interface EnergyKpi {
  value: string | null;
  reason: string | null;
}
export interface EnergyPeriod {
  /** Hour in UTC, else the local date, month or year. */
  start: string;
  hours: number;
  complete: boolean;
  values: Record<EnergyQuantity, EnergyValue>;
  kpis: Record<"self_consumption" | "self_consumption_rate" | "autarky", EnergyKpi>;
}
export interface EnergySource {
  quantity: EnergyQuantity;
  device_uid: string;
  entity_id: string;
  kind: "counter" | "power";
  /** null: it counts here but has no value. */
  energy_kwh: string | null;
  whole_kwh: boolean;
}
export interface EnergyHint {
  code: string;
  params: Record<string, string>;
}
/** `GET /api/v1/balance/view`: one local day, month or year of the plant. */
export interface EnergyDoc {
  span: EnergySpan;
  /** The first day of the view, and today at the place of the plant. */
  date: string;
  today: string;
  zone: string;
  start: string;
  /** What is counted ends here: only full hours are. */
  until: string;
  first_day: string | null;
  plausible: boolean;
  total: EnergyPeriod | null;
  items: EnergyPeriod[];
  /** Sums over the hours in which everything is known: only these may be offset against each other. */
  compared: Partial<Record<EnergyQuantity, string>>;
  curve: { slot_seconds: number; values: Partial<Record<EnergyQuantity, (string | null)[]>> } | null;
  sources: EnergySource[];
  hints: EnergyHint[];
}
/** `GET /api/v1/balance/now`: the powers of this moment in W. */
export interface EnergyNow {
  values: Record<EnergyQuantity, { power_w: string | null; status: string }>;
}

/** One storage of the plant in `GET /api/v1/storages`; numbers are texts, null is "not known". */
export interface StorageItem {
  entity_id: string;
  name: string;
  soc: string | null;
  /** In W, positive while it is charged. */
  power_w: string | null;
  /** In Ah. */
  remaining: string | null;
  capacity: string | null;
  measured_at: string | null;
  /** Of a battery group: its page and how it compares with its shunt. */
  group: {
    instance: string;
    level: "ok" | "hint" | "warning" | null;
    level_since: string | null;
    reference_name: string | null;
    reference: string | null;
  } | null;
}
export interface StoragesDoc {
  items: StorageItem[];
  /** How many states of charge there are when nothing says which one is the storage, else 0. */
  candidates: number;
  suggest_group: boolean;
  /** false: the balance does not know of its charging and discharging. */
  counted: boolean;
}
export interface StorageCurveItem {
  entity_id: string;
  name: string;
  slot_seconds: number;
  /** Whole percent from midnight on; empty: nothing is known of the day. */
  values: (string | null)[];
  lowest: { value: string; at: string } | null;
  highest: { value: string; at: string } | null;
}
/** `GET /api/v1/storages/curve`: the state of charge over one local day. */
export interface StorageCurveDoc {
  date: string;
  zone: string;
  start: string;
  items: StorageCurveItem[];
}

/** `GET /api/v1/calendar`: a local day, month or year of the plant and its hours, days or months. */
export interface CalendarDoc {
  span: EnergySpan;
  date: string;
  today: string;
  zone: string;
  start: string;
  end: string;
  /** `key` is the `start` of the same period in the statistics. */
  parts: { key: string; start: string }[];
}

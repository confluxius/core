import { defineStore } from "pinia";
import { computed, ref, watch } from "vue";
import { ApiError } from "../api/client";
import { contactRefused, contactValid, sendReport } from "../feedbackPost";
import type {
  ReadingKind,
  ReadingRow,
  RegisterSpan,
  SerialPortInfo,
  SubmissionCapture,
  SubmissionConnection,
  SubmissionPreview,
} from "../api/types";
import { useSession } from "./session";

/** "unknown" is no connection the platform knows; "serial_request" is a listened-to line of a
 * device that only answers: it goes as `serial_listen`, with the settings of the line. */
export type ConnectionChoice = "" | SubmissionConnection | "unknown" | "serial_request";

export const MAX_CAPTURES = 3;
const BASE = "/api/v1/setup/submission";

export interface RangeRow {
  table: RegisterSpan["table"];
  start: string;
  count: string;
}

export const emptyReading = (): ReadingRow => ({ name: "", value: "", unit: "", kind: "" });
export const emptyRange = (): RangeRow => ({ table: "holding", start: "", count: "" });

/** Registers a capture may read at most: the typed ranges and the search for SunSpec together. */
export const MAX_REGISTERS = 2000;
/** What the search for SunSpec needs at the least: the marker, a model head and model 1. */
export const SUNSPEC_LEAST = 70;

/** Whether the registers of a device are read: they are mere numbers until a typed value tells
 * what they mean. */
export const isModbus = (connection: ConnectionChoice): boolean => connection === "modbus_tcp" || connection === "modbus_rtu";

/** The empty rows to type values in: power and a meter reading are what tells registers apart. */
export function freshReadings(connection: ConnectionChoice): ReadingRow[] {
  if (!isModbus(connection)) return [emptyReading()];
  return [
    { ...emptyReading(), unit: "W" },
    { ...emptyReading(), unit: "kWh" },
  ];
}

/** At first a PI device hangs at a serial port; the type keeps the way over the network open. */
const piSerial = (): "serial" | "network" => "serial";
const emptyFacts = () => ({ manufacturer: "", model: "", firmware: "", document_title: "", document_url: "", note: "" });
const emptyParams = () => ({
  device: "",
  host: "",
  port: "502",
  unit: "1",
  baudrate: "9600",
  bytesize: 8,
  parity: "N",
  stopbits: 1,
  soleMaster: false,
  ranges: [emptyRange()],
  sunspec: true,
  urls: [""],
  username: "",
  password: "",
  // a device with a PI protocol: at a serial port, or behind a network adapter of its line
  piVia: piSerial(),
  piBaudrate: "2400",
  piPort: "8899",
});
/** The kind of a reading that follows from its unit: electricity, water and gas meters count up. */
const isObject = (value: unknown): value is object => value !== null && typeof value === "object";

/** A text or number read from the file as it is shown, anything else as empty. */
const shown = (value: unknown): string => (typeof value === "string" || typeof value === "number" ? String(value) : "");

export function kindOfUnit(unit: string): ReadingKind {
  const lower = unit.trim().toLowerCase();
  if (["wh", "kwh", "mwh", "m³", "m3", "l"].includes(lower)) return "counter";
  return ["w", "kw"].includes(lower) ? "power" : "other";
}

/** What goes to the platform: "I do not know" is a device that cannot be asked yet. */
export function sentConnection(choice: ConnectionChoice): SubmissionConnection | "" {
  if (choice === "unknown") return "other";
  return choice === "serial_request" ? "serial_listen" : choice;
}

// eslint-disable-next-line no-control-regex -- control characters are exactly what is removed here
const HIDDEN = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]/g;

/** Direction and control characters written as JSON escapes: the text means the same, and
 * what is shown is what is there. */
export function escapeHidden(text: string): string {
  const slash = String.fromCodePoint(92);
  return text.replaceAll(HIDDEN, (char) => `${slash}u${(char.codePointAt(0) ?? 0).toString(16).padStart(4, "0")}`);
}

/** A link typed without its protocol ("www.example.com") is meant as a web address. */
function withScheme(link: string): string {
  const trimmed = link.trim();
  return /^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed) ? trimmed : ["https", trimmed].join("://");
}

function whole(text: string, lowest: number, highest: number): number | null {
  const trimmed = text.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const value = Number(trimmed);
  return value >= lowest && value <= highest ? value : null;
}

/** The register ranges as they are sent; null while a row is only partly filled or wrong. */
function spans(rows: RangeRow[]): RegisterSpan[] | null {
  const result: RegisterSpan[] = [];
  for (const row of rows) {
    if (!row.start.trim() && !row.count.trim()) continue;
    const start = whole(row.start, 0, 65535);
    const count = whole(row.count, 1, 65536);
    if (start === null || count === null || start + count > 65536) return null;
    result.push({ table: row.table, start, count });
  }
  return result;
}

/** What is wrong with a typed address, before anything is asked: "" if nothing is. */
export function urlProblemOf(urls: string[]): "" | "https" | "scheme" {
  const typed = urls.map((u) => u.trim()).filter(Boolean);
  if (typed.some((u) => /^https:/i.test(u))) return "https";
  return typed.every((u) => /^http:\/\/[^/]/i.test(u)) ? "" : "scheme";
}

type Params = ReturnType<typeof emptyParams>;

/** The registers of the typed ranges; null while a row is only partly filled or wrong. */
export function typedRegisters(rows: RangeRow[]): number | null {
  const ranges = spans(rows);
  return ranges === null ? null : ranges.reduce((sum, span) => sum + span.count, 0);
}

/** What the typed connection still lacks, as the key of its hint; "" if nothing. */
export function linkProblemOf(connection: ConnectionChoice, p: Params): string {
  if (connection === "" || connection === "unknown" || connection === "other") return "";
  if (connection === "serial_listen") return p.device ? "" : "device";
  if (connection === "pi_query") return piProblem(p);
  if (connection === "serial_request") return serialRequestProblem(p);
  if (connection === "http") return httpProblem(p);
  return modbusProblem(connection, p);
}

function serialRequestProblem(p: Params): string {
  if (!p.device) return "device";
  return whole(p.baudrate, 1, 4_000_000) === null ? "baudrate" : "";
}

function httpProblem(p: Params): string {
  if (!p.urls.some((u) => u.trim())) return "urls";
  return !p.username && p.password ? "user" : "";
}

/** What a Modbus connection over TCP or RTU still lacks. */
function modbusProblem(connection: ConnectionChoice, p: Params): string {
  if (connection === "modbus_tcp" && !p.host.trim()) return "host";
  if (connection === "modbus_tcp" && whole(p.port, 1, 65535) === null) return "port";
  if (connection === "modbus_rtu" && !p.device) return "device";
  if (whole(p.unit, 1, 247) === null) return "unit";
  if (connection === "modbus_rtu" && whole(p.baudrate, 1, 4_000_000) === null) return "baudrate";
  const ranges = rangesProblem(p);
  if (ranges) return ranges;
  return connection === "modbus_rtu" && !p.soleMaster ? "sole_master" : "";
}

/** What is wrong with the typed register ranges: "" if nothing is. */
function rangesProblem(p: Params): string {
  const typed = typedRegisters(p.ranges);
  if (typed === null) return "range";
  if (typed === 0 && !p.sunspec) return "ranges";
  return typed > MAX_REGISTERS ? "registers" : "";
}

/** What a PI device still lacks: the port and baud rate, or the address of the adapter. */
function piProblem(p: Params): string {
  if (p.piVia === "network") {
    if (!p.host.trim()) return "host";
    return whole(p.piPort, 1, 65535) === null ? "port" : "";
  }
  if (!p.device) return "device";
  return whole(p.piBaudrate, 1, 4_000_000) === null ? "baudrate" : "";
}

/** The parameters of a PI device; null while something is missing. */
function piWanted(p: Params): Record<string, unknown> | null {
  if (piProblem(p)) return null;
  if (p.piVia === "network") return { host: p.host.trim(), port: whole(p.piPort, 1, 65535) };
  return { device: p.device, baudrate: whole(p.piBaudrate, 1, 4_000_000) };
}

/** The parameters of what the person chose; null while something is missing. */
function wantedFor(choice: ConnectionChoice, p: Params): Record<string, unknown> | null {
  if (choice === "serial_request") {
    const baudrate = whole(p.baudrate, 1, 4_000_000);
    if (!p.device || baudrate === null) return null;
    const { bytesize, parity, stopbits } = p;
    return { device: p.device, settings: { baudrate, bytesize, parity, stopbits } };
  }
  const sent = sentConnection(choice);
  return sent === "" ? null : wanted(sent, p);
}

/** The parameters of a capture; null while something is missing. */
function wanted(connection: SubmissionConnection, p: Params): Record<string, unknown> | null {
  if (connection === "other") return {};
  if (connection === "serial_listen") return p.device ? { device: p.device } : null;
  if (connection === "pi_query") return piWanted(p);
  if (connection === "http") return httpWanted(p);
  return modbusWanted(connection, p);
}

function httpWanted(p: Params): Record<string, unknown> | null {
  const urls = p.urls.map((u) => u.trim()).filter(Boolean);
  if (!urls.length || urlProblemOf(urls) || (!p.username && p.password)) return null;
  return p.username ? { urls, username: p.username, password: p.password } : { urls };
}

/** The parameters of a Modbus capture over TCP or RTU; null while something is missing. */
function modbusWanted(connection: SubmissionConnection, p: Params): Record<string, unknown> | null {
  const unit = whole(p.unit, 1, 247);
  const ranges = spans(p.ranges);
  if (unit === null || ranges === null || (!ranges.length && !p.sunspec)) return null;
  const read = { unit, ranges, sunspec: p.sunspec };
  if (connection === "modbus_tcp") {
    const port = whole(p.port, 1, 65535);
    return p.host.trim() && port !== null ? { host: p.host.trim(), port, ...read } : null;
  }
  const baudrate = whole(p.baudrate, 1, 4_000_000);
  if (!p.device || baudrate === null || !p.soleMaster) return null;
  const { device, bytesize, parity, stopbits } = p;
  return { device, baudrate, bytesize, parity, stopbits, ...read, sole_master: true };
}

const used = (row: ReadingRow) => row.name.trim() !== "" || row.value.trim() !== "";
const half = (row: ReadingRow) => (row.name.trim() === "") !== (row.value.trim() === "");

export const useSubmission = defineStore("submission", () => {
  const session = useSession();
  const facts = ref(emptyFacts());
  const connection = ref<ConnectionChoice>("");
  const params = ref(emptyParams());
  const readings = ref<ReadingRow[]>([emptyReading()]);
  const label = ref("");
  const ports = ref<SerialPortInfo[]>([]);
  const draft = ref<string | null>(null);
  const taken = ref(0);
  const preview = ref<SubmissionPreview | null>(null);
  /** The file as the person sees and changes it. */
  const text = ref("");
  /** What `text` was built for, as text; a new request is needed when this changes. */
  const loadedFor = ref("");
  /** The settings the device was last read with successfully, as text. */
  const checkedFor = ref("");
  const busy = ref(false);
  const error = ref<ApiError | null>(null);
  const step = ref(0);
  /** Whether the file of the last step went to the clipboard; "": not tried. */
  const copied = ref<"" | "yes" | "no">("");
  /** Sending the file to the website: the address for questions (not kept), the state of the
   * last try and the reference the website gave. */
  const contact = ref("");
  const sendState = ref<"" | "sending" | "sent" | "failed" | "too_big" | "invalid">("");
  /** Raised when the draft is given up: an answer for an earlier one must not come back. */
  let generation = 0;

  /** Nothing can be asked of a device with no known connection: there is no capture to take. */
  const withoutCapture = computed(() => connection.value === "other" || connection.value === "unknown");
  const steps = computed(() =>
    withoutCapture.value ? ["device", "link", "preview", "save"] : ["device", "link", "capture", "again", "preview", "save"],
  );
  const key = computed(() => steps.value[step.value] ?? "device");

  /** Why no capture can be taken now: "" if one can. */
  const problem = computed<"" | "params" | "reading" | "full">(() => {
    const sent = sentConnection(connection.value);
    if (!sent || wantedFor(connection.value, params.value) === null) return "params";
    if (readings.value.some(half)) return "reading";
    return taken.value >= MAX_CAPTURES ? "full" : "";
  });

  const linkProblem = computed(() => linkProblemOf(connection.value, params.value));

  const urlProblem = computed(() => urlProblemOf(params.value.urls));

  const hasReadings = computed(() => readings.value.some(used));

  /** Whether the person was told that a Modbus capture without values helps little, and whether
   * they chose to take it anyway: they are asked once for a draft. */
  const askReadings = ref(false);
  const readingsWaived = ref(false);
  /** Whether the last capture looks like wrong line settings. */
  const suspect = ref(false);

  // the rows fit the connection as long as nothing was typed in them
  watch(connection, (chosen) => {
    if (!readings.value.some(used)) readings.value = freshReadings(chosen);
  });

  // a changed file is a new one: it may be sent again
  watch(text, () => {
    if (sendState.value !== "sending") sendState.value = "";
  });

  /** The device the file names, as the mail and the website name it. */
  const deviceName = computed(() => {
    try {
      const found: unknown = JSON.parse(text.value || "{}");
      const device = isObject(found) && "device" in found ? found.device : null;
      const maker = isObject(device) && "manufacturer" in device ? shown(device.manufacturer) : "";
      const model = isObject(device) && "model" in device ? shown(device.model) : "";
      return `${maker} ${model}`.replaceAll(/\p{C}+/gu, " ").trim();
    } catch {
      return "";
    }
  });
  const subject = computed(() => `Neues Gerät: ${deviceName.value}`.trim());

  async function send(): Promise<void> {
    if (sendState.value === "sending" || sendState.value === "sent" || textProblem.value) return;
    const address = contact.value.trim();
    if (!contactValid(address)) {
      sendState.value = "invalid";
      return;
    }
    sendState.value = "sending";
    const result = await sendReport({ kind: "device", subject: subject.value, report: text.value, contact: address });
    if (result.ok) {
      sendState.value = "sent";
    } else if (contactRefused(result)) {
      sendState.value = "invalid";
    } else {
      sendState.value = result.reason === "too_big" ? "too_big" : "failed";
    }
  }

  function forget(id: string): void {
    // the platform forgets a draft by itself later, so a failure here does not matter
    void session.api.send("DELETE", `${BASE}/${encodeURIComponent(id)}`).catch(() => {});
  }

  /** Throw the captures away; what was typed stays. */
  function discard(): void {
    generation += 1;
    if (draft.value) forget(draft.value);
    draft.value = null;
    taken.value = 0;
    askReadings.value = false;
    readingsWaived.value = false;
    suspect.value = false;
    preview.value = null;
    text.value = "";
    loadedFor.value = "";
    error.value = null;
    busy.value = false;
  }

  function reset(): void {
    discard();
    facts.value = emptyFacts();
    connection.value = "";
    params.value = emptyParams();
    readings.value = [emptyReading()];
    label.value = "";
    step.value = 0;
    checkedFor.value = "";
  }

  /** One request at a time; the answer is dropped if the draft was given up meanwhile. */
  async function ask<T>(path: string, body: unknown, stale?: (answer: T) => void): Promise<T | null> {
    if (busy.value) return null;
    const mine = generation;
    busy.value = true;
    error.value = null;
    try {
      const answer = await session.api.send<T>("POST", `${BASE}/${path}`, body);
      if (mine === generation) return answer;
      stale?.(answer);
    } catch (error_) {
      if (!(error_ instanceof ApiError)) throw error_;
      if (mine !== generation) return null;
      if (error_.code === "unknown_draft") {
        draft.value = null; // the platform has forgotten it: nothing to delete there
        discard();
        step.value = Math.max(steps.value.indexOf("capture"), steps.value.indexOf("link"));
      }
      error.value = error_;
    } finally {
      if (mine === generation) busy.value = false;
    }
    return null;
  }

  async function capture(empty = false): Promise<void> {
    const sent = sentConnection(connection.value);
    if (!sent || (!empty && problem.value)) return;
    if (!empty && isModbus(connection.value) && !hasReadings.value && !readingsWaived.value) {
      askReadings.value = true;
      return;
    }
    const rows = (empty ? [] : readings.value.filter(used)).map((r) => ({ ...r, kind: r.kind || kindOfUnit(r.unit) }));
    const body = { draft: draft.value, connection: sent, label: label.value, readings: rows, params: wantedFor(connection.value, params.value) };
    const answer = await ask<SubmissionCapture>("capture", body, (late) => forget(late.draft));
    if (!answer) return;
    draft.value = answer.draft;
    taken.value = answer.snapshots;
    preview.value = null;
    askReadings.value = false;
    suspect.value = answer.suspect === true;
    readings.value = freshReadings(connection.value);
    label.value = "";
  }

  /** Take the capture although no value was typed: the device may have no display. */
  async function captureWithoutReadings(): Promise<void> {
    readingsWaived.value = true;
    askReadings.value = false;
    await capture();
  }

  /** What a preview of the present entries asks for; null if it cannot be asked. */
  const request = computed(() => {
    if (!draft.value) return null;
    const typed = Object.fromEntries(Object.entries(facts.value).filter(([, value]) => value.trim() !== ""));
    typed.document_url &&= withScheme(typed.document_url);
    const words: string[] = [];
    const captures: never[] = [];
    return { draft: draft.value, facts: typed, edits: { words, captures } };
  });

  /** What the text of the file depends on: the entries and the number of captures. */
  const sourceKey = computed(() => JSON.stringify({ request: request.value, taken: taken.value }));

  /** Whether the text can be saved: it must still be a JSON object. */
  const textProblem = computed<"" | "invalid">(() => {
    try {
      const found = JSON.parse(text.value);
      return found !== null && typeof found === "object" && !Array.isArray(found) ? "" : "invalid";
    } catch {
      return "invalid";
    }
  });

  /** Whether the text is the one built for the present entries (not left over from earlier ones). */
  const textReady = computed(() => preview.value !== null && loadedFor.value === sourceKey.value && textProblem.value === "");

  /** Build the file, unless the text already is the one of the present entries: what the person
   * changed then stays. */
  async function loadPreview(): Promise<void> {
    const body = request.value;
    if (!body || (text.value !== "" && loadedFor.value === sourceKey.value)) return;
    const asked = sourceKey.value;
    const answer = await ask<SubmissionPreview>("preview", body);
    if (!answer) return;
    preview.value = answer;
    text.value = escapeHidden(answer.text);
    loadedFor.value = asked;
  }

  async function loadPorts(): Promise<void> {
    try {
      ports.value = (await session.api.get<{ ports: SerialPortInfo[] }>("/api/v1/system/ports")).ports;
    } catch (error_) {
      if (!(error_ instanceof ApiError)) throw error_;
      error.value = error_;
    }
  }

  /** Whether the device answers with the typed settings; asked once for the same settings, so
   * that the person learns of a wrong address or login before typing the values. */
  async function readable(): Promise<boolean> {
    const sent = sentConnection(connection.value);
    const settings = wantedFor(connection.value, params.value);
    if (!sent || !settings || sent === "serial_listen" || sent === "other") return true;
    const body = { connection: sent, params: settings };
    const asked = JSON.stringify(body);
    if (checkedFor.value === asked) return true;
    const answer = await ask<{ ok: boolean }>("check", body);
    if (!answer) return false;
    checkedFor.value = asked;
    return true;
  }

  /** Go on; leaving the connection step of a device nothing can be asked of makes the draft
   * the preview needs, with an empty capture. */
  async function next(): Promise<void> {
    error.value = null;
    if (key.value === "link" && withoutCapture.value && taken.value === 0) {
      await capture(true);
      if (taken.value === 0) return;
    } else if (key.value === "link" && !(await readable())) {
      return;
    }
    step.value = Math.min(step.value + 1, steps.value.length - 1);
  }

  function back(): void {
    error.value = null;
    step.value = Math.max(step.value - 1, 0);
  }

  return {
    facts, connection, params, readings, label, ports, draft, taken, preview, text, busy, error, copied,
    contact, sendState, deviceName, subject, send,
    step, steps, key, problem, hasReadings, askReadings, suspect, urlProblem, linkProblem, withoutCapture, request, textProblem, textReady,
    capture, captureWithoutReadings, loadPreview, loadPorts, discard, reset, next, back,
  };
});

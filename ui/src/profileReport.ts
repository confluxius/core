/** The report on an unverified device profile, as text. Pure: the dialog and the entry points
 * only hand over what they know. Nothing that names a device or a place goes in (see `scrub`). */

import type { LinkFacts, RawValues } from "./api/types";
import { hasPoint } from "./components/hasPoint";
import type { DayStat } from "./dayReport";
import { rawLines } from "./rawReport";
import { hideSensors, privateSensors } from "./sensorNames";
import type { EntityRecord, StateRecord } from "./stores/devices";

export const FEEDBACK_ADDRESS = "profile@confluxius.com";

const MAIL_BODY_LIMIT = 1500;
// The link as a whole must stay under what the Windows shell opens (2083). The body counts as
// it is written in the link, where a space, a colon or a line break take three characters.
const MAIL_BODY_ENCODED_LIMIT = 1800;

export type Verdict = "works" | "partly" | "fails";

export interface ProfileReportInput {
  plugin: string;
  profile: string;
  variant: string;
  contentHash: string;
  /** The file of the device was changed: it is not the profile of the plugin any more. */
  modified?: boolean;
  programVersion: string;
  pluginVersion: string | null;
  model: string;
  firmware: string;
  attachment: "serial" | "network" | "bluetooth" | "unknown";
  /** Protocol, line settings or port, and bus address; absent from older platforms. */
  link?: LinkFacts | null;
  /** `compared`: the person compared it with the display or the app of the device. */
  points: { point: string; value: string | null; unit: string | null; verdict: string; compared: boolean }[];
  warnings: string[];
  /** Names the person gave or typed (host, device, instance): removed from every free text, also
   * where they have no dot and no digits to recognise them by. */
  known?: string[];
  verdict: Verdict;
  note: string;
  date: string;
  /** The raw values of the last run; always attached when there are any. */
  raws?: RawValues | null;
  /** The raw values could not be had: the report says so. */
  rawsMissing?: boolean;
  /** The last 24 hours of each value; empty or absent: no such section (a new device). */
  day?: DayStat[] | null;
}

type ReportPoint = ProfileReportInput["points"][number];

/** Every value of a device for the report on its profile: the compared points first, then all
 * others it has. A value stays its code (`battery`, `false`), as the profile reads it; the
 * verdict is the quality of the last reading, `not_read` without one. */
export function devicePoints(
  compared: readonly string[],
  own: readonly EntityRecord[],
  states: Readonly<Record<string, StateRecord>>,
): ReportPoint[] {
  const verdictOf = (state: StateRecord): string => (state.quality === "valid" ? "plausible" : state.quality);
  const row = (point: string, entity: EntityRecord | undefined, isCompared: boolean): ReportPoint => {
    const state = entity ? states[entity.uid] : undefined;
    const read = state?.value !== undefined && state.value !== null;
    return {
      point,
      value: read ? String(state.value) : null,
      unit: entity?.unit ?? null,
      verdict: read ? verdictOf(state) : "not_read",
      compared: isCompared,
    };
  };
  const byPoint = new Map(own.filter(hasPoint).filter((e) => !e.orphaned && e.entity_type !== "button").map((e) => [e.point, e]));
  const first = compared.map((point) => row(point, byPoint.get(point), true));
  const rest = [...byPoint].filter(([point]) => !compared.includes(point)).map(([point, e]) => row(point, e, false));
  return [...first, ...rest];
}

export const VERDICT_WORD: Record<Verdict, string> = {
  works: "Läuft",
  partly: "Läuft teilweise",
  fails: "Läuft nicht",
};
const ATTACHMENT_WORD = { serial: "seriell", network: "Netzwerk", bluetooth: "Bluetooth", unknown: "unbekannt" };
const REMOVED = "[entfernt]";
const MIN_KNOWN = 3; // a shorter name would eat ordinary words
export const NUMBER = /^-?\d+(?:[.,]\d+)?$/;

const LONG_NUMBER = /\b\d{8,}\b/g;
// The same for a firmware, where a build time in front of the version is no serial number:
// `20230913-112003/v1.14.0-gcb84623` (Shelly, first generation).
const VERSION_LONG_NUMBER = /\b(?!20\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])-\d{6}\/v?\d+\.\d)\d{8,}\b/g;

/** Every occurrence of `word`, in any case, replaced; plain text search, no pattern. */
function removeWord(text: string, word: string): string {
  const lower = text.toLowerCase();
  const needle = word.toLowerCase();
  let out = "";
  let from = 0;
  for (let at = lower.indexOf(needle); at !== -1; at = lower.indexOf(needle, from)) {
    out += text.slice(from, at) + REMOVED;
    from = at + needle.length;
  }
  return out + text.slice(from);
}

/** Takes out what could name a device or a place: IP addresses, host names with a dot, and long
 * runs of letters and digits that look like a serial number. A model name such as `10000TL3`
 * stays (fewer than ten characters). */
export function scrub(text: string, version = false, known: readonly string[] = []): string {
  let given = text;
  for (const name of known) {
    const word = name.trim();
    if (word.length >= MIN_KNOWN) given = removeWord(given, word);
  }
  // A firmware is a version, not an address: `1.2.3.4` or `1.2.beta` stay there.
  const named = version
    ? given
    : given
        .replaceAll(/\b\d{1,3}(?:\.\d{1,3}){3}\b/g, REMOVED)
        .replaceAll(/\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}\b/gi, REMOVED);
  return named
    .replaceAll(/\b(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}\b/gi, REMOVED)
    .replaceAll(/\b(?=[a-z0-9]*\d{4})[a-z0-9]{10,}\b/gi, REMOVED)
    .replaceAll(version ? VERSION_LONG_NUMBER : LONG_NUMBER, REMOVED);
}

/** A number stays as it is (a counter may have eight digits); any other value could be a name or a
 * serial number and is scrubbed. */
function valueText(point: ProfileReportInput["points"][number], known: readonly string[]): string {
  if (point.value === null) return "–";
  const value = NUMBER.test(point.value.trim()) ? point.value : scrub(point.value, false, known);
  return `${value} ${point.unit ?? ""}`.trim();
}

function head(input: ProfileReportInput): string[] {
  return [
    `Rückmeldung zum Geräteprofil: ${VERDICT_WORD[input.verdict]}`,
    "Plugin: " + input.plugin + (input.pluginVersion ? " " + input.pluginVersion : ""),
    `Profil: ${input.profile} (Variante ${input.variant})`,
    `Profil-Hash: ${input.contentHash}`,
    ...(input.modified ? ["Profil lokal geändert: ja"] : []),
  ];
}

/** `19200 Baud, 8N1, Port 502, Adresse 1, modbus_rtu`, as far as each is known. */
function linkLine(link: LinkFacts | null | undefined): string[] {
  if (!link) return [];
  const parts: string[] = [];
  if (link.baudrate !== undefined) parts.push(`${link.baudrate} Baud`);
  if (link.bytesize !== undefined && link.parity && link.stopbits !== undefined) {
    parts.push(`${link.bytesize}${link.parity}${link.stopbits}`);
  }
  if (link.port !== undefined) parts.push(`Port ${link.port}`);
  if (link.address) parts.push(`Adresse ${link.address}`);
  if (link.adapter) parts.push(link.adapter);
  return parts.length ? [`Schnittstelle: ${parts.join(", ")}`] : [];
}

function device(input: ProfileReportInput): string[] {
  return [
    `Programmversion: ${input.programVersion}`,
    `Modell: ${scrub(input.model, false, input.known) || "–"}`,
    `Firmware: ${scrub(input.firmware, true, input.known) || "–"}`,
    `Anschluss: ${ATTACHMENT_WORD[input.attachment]}`,
    ...linkLine(input.link),
    `Datum: ${input.date}`,
  ];
}

/** One value a line, `name=value unit`; its state only when it is not plausible. The form costs
 * little in a mail link, where a line break takes three characters and `: ` six. */
function valueLine(p: ProfileReportInput["points"][number], known: readonly string[]): string {
  const state = p.verdict === "plausible" ? "" : ` (${p.verdict})`;
  return `${p.point}=${valueText(p, known)}${state}`;
}

/** `point=min/mean/max unit`, for a counter `point=+increase unit`. */
function dayLine(stat: DayStat): string {
  const unit = stat.unit ? ` ${stat.unit}` : "";
  if (stat.increase !== null) return `${stat.point}=+${stat.increase}${unit}`;
  return `${stat.point}=${stat.minimum ?? "–"}/${stat.mean ?? "–"}/${stat.maximum ?? "–"}${unit}`;
}

function dayLines(day: readonly DayStat[] | null | undefined): string[] {
  if (!day?.length) return [];
  return ["", "Werte der letzten 24 Stunden (min / mittel / max, Zuwachs):", ...day.map(dayLine)];
}

function rawPart(input: ProfileReportInput): string[] {
  if (input.raws) return rawLines(input.raws, input.known ?? []);
  return input.rawsMissing ? ["", "Rohwerte: nicht verfügbar"] : [];
}

/** The lines of a report with the note of the person right below its first line, the verdict:
 * further down it is easily missed among the values. */
export function withNote(lines: readonly string[], input: { note: string; known?: string[] }): string[] {
  const note = scrub(input.note, false, input.known).trim();
  if (!note) return [...lines];
  return [...lines.slice(0, 1), "", "Anmerkung:", note, "", ...lines.slice(1)];
}

/** The report, the same for mail, clipboard and file: nothing is ever cut. What the person
 * checks for anything personal comes first, the long sections last. */
export function buildReport(input: ProfileReportInput): string {
  const lines = [...head(input), ...device(input)];
  const compared = input.points.filter((p) => p.compared);
  const further = input.points.filter((p) => !p.compared);
  const listed = (title: string, points: typeof compared): void => {
    if (!points.length) return;
    lines.push("", title);
    for (const p of points) lines.push(valueLine(p, input.known ?? []));
  };
  listed("Mit Display oder App verglichen:", compared);
  listed(compared.length ? "Weitere gelesene Werte:" : "Gelesene Werte:", further);
  if (input.warnings.length) lines.push("", `Warnungen der Identitätsprüfung: ${input.warnings.join(", ")}`);
  lines.push(...dayLines(input.day), ...rawPart(input));
  const sensors = privateSensors(input.plugin, input.points.map((p) => p.point));
  return hideSensors(withNote(lines, input).join("\n"), sensors);
}

function encoded(text: string): string | null {
  try {
    return encodeURIComponent(text);
  } catch {
    return null; // a lone half of an emoji
  }
}

/** Whether a whole text goes into a mail link. */
export function fitsMail(text: string): boolean {
  const inLink = encoded(text);
  return text.length <= MAIL_BODY_LIMIT && inLink !== null && inLink.length <= MAIL_BODY_ENCODED_LIMIT;
}

/** Whether the whole report goes into a mail link. */
export function mailFits(input: ProfileReportInput): boolean {
  return fitsMail(buildReport(input));
}

export const PASTE_HINT =
  "Der Bericht ist zu lang für einen E-Mail-Link. confluxius hat ihn beim Öffnen dieser E-Mail in die Zwischenablage gelegt: Bitte fügen Sie ihn hier ein (Strg+V).";

/** The mail: the subject names plugin, profile and verdict; the body is the whole report, or,
 * when it is too long for a link, the head of it and the request to paste the report. */
/** The subject of the mail, the same when the website sends it. */
export function profileSubject(input: ProfileReportInput): string {
  return `Profilrückmeldung: ${input.plugin} ${input.profile} – ${VERDICT_WORD[input.verdict]}`;
}

export function mailtoLink(input: ProfileReportInput): string {
  const subject = profileSubject(input);
  const text = mailFits(input) ? buildReport(input) : [...head(input), "", PASTE_HINT, ""].join("\n");
  return `mailto:${FEEDBACK_ADDRESS}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(text)}`;
}

/** The report on an unverified device profile, as text. Pure: the dialog and the entry points
 * only hand over what they know. Nothing that names a device or a place goes in (see `scrub`). */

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
  attachment: "serial" | "network" | "unknown";
  /** `compared`: the person compared it with the display or the app of the device. */
  points: { point: string; value: string | null; unit: string | null; verdict: string; compared: boolean }[];
  warnings: string[];
  /** Names the person gave or typed (host, device, instance): removed from every free text, also
   * where they have no dot and no digits to recognise them by. */
  known?: string[];
  verdict: Verdict;
  note: string;
  date: string;
}

const VERDICT_WORD: Record<Verdict, string> = {
  works: "Läuft",
  partly: "Läuft teilweise",
  fails: "Läuft nicht",
};
const ATTACHMENT_WORD = { serial: "seriell", network: "Netzwerk", unknown: "unbekannt" };
const REMOVED = "[entfernt]";
const MIN_KNOWN = 3; // a shorter name would eat ordinary words
const NUMBER = /^-?\d+(?:[.,]\d+)?$/;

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
        .replace(/\b\d{1,3}(?:\.\d{1,3}){3}\b/g, REMOVED)
        .replace(/\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}\b/gi, REMOVED);
  return named
    .replace(/\b(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}\b/gi, REMOVED)
    .replace(/\b(?=[a-z0-9]*\d{4})[a-z0-9]{10,}\b/gi, REMOVED)
    .replace(/\b\d{8,}\b/g, REMOVED);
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
    `Plugin: ${input.plugin}${input.pluginVersion ? ` ${input.pluginVersion}` : ""}`,
    `Profil: ${input.profile} (Variante ${input.variant})`,
    `Profil-Hash: ${input.contentHash}`,
    ...(input.modified ? ["Profil lokal geändert: ja"] : []),
  ];
}

function device(input: ProfileReportInput): string[] {
  return [
    `Programmversion: ${input.programVersion}`,
    `Modell: ${scrub(input.model, false, input.known) || "–"}`,
    `Firmware: ${scrub(input.firmware, true, input.known) || "–"}`,
    `Anschluss: ${ATTACHMENT_WORD[input.attachment]}`,
    `Datum: ${input.date}`,
  ];
}

export function buildReport(input: ProfileReportInput): string {
  const lines = [...head(input), ...device(input)];
  const compared = input.points.filter((p) => p.compared);
  const further = input.points.filter((p) => !p.compared);
  const listed = (title: string, points: typeof compared): void => {
    if (!points.length) return;
    lines.push("", title);
    for (const p of points) lines.push(`- ${p.point}: ${valueText(p, input.known ?? [])} (${p.verdict})`);
  };
  listed("Mit Display oder App verglichen:", compared);
  listed(compared.length ? "Weitere gelesene Werte:" : "Gelesene Werte:", further);
  if (input.warnings.length) lines.push("", `Warnungen der Identitätsprüfung: ${input.warnings.join(", ")}`);
  const note = scrub(input.note, false, input.known).trim();
  if (note) lines.push("", "Anmerkung:", note);
  return lines.join("\n");
}

/** The mail: the subject names plugin, profile and verdict; the body is kept under the limit by
 * cutting the note first and the values second, never the identification of the profile. */
export function mailtoLink(input: ProfileReportInput): string {
  const subject = `Profilrückmeldung: ${input.plugin} ${input.profile} – ${VERDICT_WORD[input.verdict]}`;
  const fixed = [...head(input), `Programmversion: ${input.programVersion}`, `Modell: ${scrub(input.model, false, input.known) || "–"}`, `Firmware: ${scrub(input.firmware, true, input.known) || "–"}`];
  const joined = (compared: boolean): string =>
    input.points
      .filter((p) => p.compared === compared)
      .map((p) => `${p.point}=${valueText(p, input.known ?? [])}`)
      .join("; ");
  let verglichen = joined(true);
  let weitere = joined(false);
  let note = scrub(input.note, false, input.known).trim();
  const compose = (): string =>
    [
      ...fixed,
      ...(verglichen ? ["", `Verglichen: ${verglichen}`] : []),
      ...(weitere ? ["", `${verglichen ? "Weitere" : "Werte"}: ${weitere}`] : []),
      ...(note ? ["", `Anmerkung: ${note}`] : [])].join("\n");
  const fits = (text: string): boolean =>
    text.length <= MAIL_BODY_LIMIT && encodeURIComponent(text).length <= MAIL_BODY_ENCODED_LIMIT;
  // cut by whole characters (code points): half an emoji would make the encoding throw
  const cut = (text: string): string => Array.from(text).slice(0, -1).join("").trimEnd();
  let text = compose();
  while (!fits(text) && note) {
    note = cut(note);
    text = compose();
  }
  while (!fits(text) && weitere) {
    weitere = cut(weitere);
    text = compose();
  }
  while (!fits(text) && verglichen) {
    verglichen = cut(verglichen);
    text = compose();
  }
  return `mailto:${FEEDBACK_ADDRESS}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(text)}`;
}

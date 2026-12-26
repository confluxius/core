/** The section "Rohdaten" of the report on a device profile: what the platform prepared, written
 * out line by line. Numbers of registers, bits and bytes go as they are; every text goes through
 * `scrub`. */

import { asText } from "./asText";
import type { RawBlock, RawGroup, RawPoint, RawRequest, RawValues } from "./api/types";
import { NUMBER, scrub } from "./profileReport";

const SHOWN = 16; // elements of a raw value
const NO_RUN = "Kein Lesedurchlauf im Speicher (Gerät noch nicht gelesen oder nicht gestartet).";
const RESULT_WORD: Record<string, string> = {
  not_tried: "nicht mehr versucht",
  empty: "keine Werte",
  split: "geteilt",
};

type Address = Record<string, unknown>;

const times = (width: unknown) => (typeof width === "number" && width > 1 ? ` ×${width}` : "");

const ADDRESS_TEXT: Record<string, (a: Address, known: readonly string[]) => string> = {
  register: (a) => `${a.table} ${a.address}${times(a.width)}`,
  // a path is no host name: `getinformation.php` stays; the platform has cut query and host
  path: (a, known) => `Anfrage ${scrub(String(a.request), true, known)} · Pfad ${scrub(String(a.path), true, known)}`,
  field: (a) => {
    const char = a.char === null ? "" : ` Zeichen ${asText(a.char)}`;
    return `${a.command} Feld ${a.field}${char}`;
  },
  offset: (a) => `Daten-ID ${a.command} Byte ${a.offset}${times(a.width)}`,
};
// the address alone does not say how these are decoded
const TYPED = new Set(["register", "offset"]);

const cut = (items: string[]): string =>
  items.length > SHOWN ? `${items.slice(0, SHOWN).join(" ")} … (+${items.length - SHOWN})` : items.join(" ");

const asList = (raw: unknown): unknown[] => (Array.isArray(raw) ? raw : []);
const hex = (word: unknown) => `0x${Number(word).toString(16).toUpperCase().padStart(4, "0")}`;

const RAW_TEXT: Partial<Record<RawPoint["raw_kind"], (raw: unknown, known: readonly string[]) => string>> = {
  words: (raw) => cut(asList(raw).map(hex)),
  bits: (raw) => cut(asList(raw).map((bit) => (bit ? "1" : "0"))),
  bytes: (raw) => cut(String(raw).toUpperCase().match(/.{1,2}/g) ?? []),
  number: String,
  text: (raw, known) => scrub(String(raw), false, known),
};

/** A raw value that does not read like a number needs the decoded one beside it. */
const BINARY = new Set(["words", "bits", "bytes"]);

function rawText(p: RawPoint, addressing: string, known: readonly string[]): string {
  const write = RAW_TEXT[p.raw_kind];
  if (!write) return p.raw_kind === "text_withheld" ? "Rohwert nicht beigelegt (Text)" : "nicht gelesen";
  const value = write(p.raw, known);
  const shown = addressing === "field" ? `"${value}"` : value;
  return `Rohwert ${shown}${p.truncated ? " (gekürzt)" : ""}`;
}

function placeText(p: RawPoint, addressing: string, known: readonly string[]): string | null {
  const write = ADDRESS_TEXT[addressing];
  if (!p.address || !write) return null;
  const type = TYPED.has(addressing) && p.decode ? ` (${p.decode})` : "";
  return `${write(p.address, known)}${type}`;
}

function valueText(p: RawPoint, known: readonly string[]): string {
  if (p.value === null) return "–";
  const text = String(p.value);
  const value = NUMBER.test(text) ? text : scrub(text, false, known);
  return `${value} ${p.unit ?? ""}`.trim();
}

/** `name = value unit (why not plausible)`; a helper and a withheld text show no value here. */
function nameText(p: RawPoint, known: readonly string[]): string {
  if (p.role === "helper") return `${p.point} · Hilfswert`;
  if (p.raw_kind === "text_withheld") return p.point;
  const why = p.reason ?? (p.quality === "valid" ? null : p.quality);
  const reason = why ? ` (${why})` : "";
  return `${p.point} = ${valueText(p, known)}${reason}`;
}

/** A number stays whole: its decimal places are no serial number. */
function decodedText(decoded: unknown, known: readonly string[]): string {
  const text = String(decoded);
  return NUMBER.test(text) ? text : scrub(text, true, known);
}

function pointLine(p: RawPoint, addressing: string, known: readonly string[]): string {
  if (p.role === "computed") return `${nameText(p, known)} · berechnet aus ${p.refs.join(", ")}`;
  const parts = [nameText(p, known), placeText(p, addressing, known), rawText(p, addressing, known)];
  if (BINARY.has(p.raw_kind) && p.decoded !== null) parts.push(`dekodiert ${decodedText(p.decoded, known)}`);
  if (p.role === "postprocess") parts.push("vom Plugin nachbearbeitet");
  return parts.filter((part) => part !== null).join(" · ");
}

function requestLine(r: RawRequest, addressing: string, known: readonly string[]): string {
  const key = scrub(r.request, addressing === "path", known);
  const count = r.points.length === 1 ? "1 Punkt" : `${r.points.length} Punkte`;
  return `Abfrage ${key} (${count}): ${RESULT_WORD[r.result] ?? r.result}`;
}

function groupLine(g: RawGroup): string {
  if (g.started_at === null) return `Gruppe ${g.group}, noch nicht gelesen`;
  const error = g.error ? `, Fehler: ${g.error}` : "";
  return `Gruppe ${g.group}, gelesen ${g.started_at.slice(11, 19)} UTC${error}`;
}

export function rawSection(block: RawBlock, known: readonly string[]): string[] {
  if (!block.groups.length && !block.points.length) return [NO_RUN];
  const orders = Object.entries(block.defaults).map(([name, order]) => `, ${name} ${order}`);
  const lines = [`Rohdaten (letzter Lesedurchlauf, Adressierung ${block.addressing}${orders.join("")}):`];
  for (const group of block.groups) {
    lines.push("", groupLine(group), ...group.requests.map((r) => requestLine(r, block.addressing, known)));
    const points = block.points.filter((p) => p.group === group.group);
    lines.push(...points.map((p) => pointLine(p, block.addressing, known)));
  }
  if (block.withheld) {
    const what = block.withheld === 1 ? "Punkt" : "Punkte";
    lines.push(`${block.withheld} ${what} aus Datenschutzgründen weggelassen.`);
  }
  return lines;
}

/** All lines the raw values add to a report, each block after an empty line. */
export function rawLines(raws: RawValues, known: readonly string[]): string[] {
  if (raws.kind === "message") return [];
  if (raws.kind === "none") return ["", NO_RUN];
  return raws.blocks.flatMap((block) => ["", ...rawSection(block, known)]);
}

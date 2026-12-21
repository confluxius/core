/** The report on an electricity meter, as text. The platform has already taken the meter number
 * out of values and telegram; what a person or a name adds here goes through `scrub`. */

import type { MeterMessage, MeterValue } from "./api/types";
import { FEEDBACK_ADDRESS, PASTE_HINT, VERDICT_WORD, fitsMail, scrub, type Verdict } from "./profileReport";

export interface MeterReportInput {
  /** The plugin of the device; the report of the eHZ plugin `meter` is the default. */
  plugin?: string;
  programVersion: string;
  pluginVersion: string | null;
  /** null: no telegram yet; undefined: not known (still loading, or loading failed). */
  message: MeterMessage | null | undefined;
  withTelegram: boolean;
  /** Names the person gave: removed from the free text. */
  known: string[];
  verdict: Verdict;
  note: string;
  date: string;
}

/** DLMS unit codes the plugin reads. */
const UNITS: Record<number, string> = { 8: "°", 27: "W", 30: "Wh", 33: "A", 35: "V", 44: "Hz" };
const BYTES_PER_LINE = 32;
const NO_TELEGRAM = "Bisher kein gültiges Telegramm empfangen.";
const WITHHELD = "Telegramm nicht beigelegt (konnte nicht unkenntlich gemacht werden).";

/** `raw` × 10^`scaler` written out digit by digit; a number of a meter may be too long for a float. */
function shift(raw: string, scaler: number): string {
  if (scaler >= 0) return raw === "0" ? raw : raw + "0".repeat(scaler);
  const sign = raw.startsWith("-") ? "-" : "";
  const digits = raw.slice(sign.length).padStart(1 - scaler, "0");
  return `${sign}${digits.slice(0, scaler)}.${digits.slice(scaler)}`;
}

function valueLine(v: MeterValue): string {
  if (v.text) return v.raw === null ? `${v.code} · Text, nicht beigelegt` : `${v.code} = ${scrub(v.raw, true)}`;
  if (v.raw === null) return `${v.code} = –`;
  const unit = v.unit === null ? "" : (UNITS[v.unit] ?? "");
  const sent = v.sent
    ? [`gesendet ${v.sent}`]
    : [`Rohwert ${v.raw}`, `Skalierer ${v.scaler}`, ...(v.unit === null ? [] : [`Einheit ${v.unit}`])];
  const parts = [`${v.code} = ${shift(v.raw, v.scaler)} ${unit}`.trimEnd(), ...sent];
  const target = v.point ? " → " + v.point : "";
  return parts.join(" · ") + target;
}

function telegramLines(message: MeterMessage): string[] {
  if (message.telegram === null) return [WITHHELD];
  const head = `Telegramm (${message.size} Byte, empfangen ${message.received_at.slice(11, 19)} UTC):`;
  if (message.telegram_encoding === "text") return [head, message.telegram.replaceAll("\r", "").trimEnd()];
  const bytes = message.telegram.match(/.{1,2}/g) ?? [];
  const lines = [head];
  for (let at = 0; at < bytes.length; at += BYTES_PER_LINE) lines.push(bytes.slice(at, at + BYTES_PER_LINE).join(" "));
  return lines;
}

function counterLines(message: MeterMessage): string[] {
  const lines: string[] = [];
  if (message.dropped) lines.push(`Verworfene Telegramme: ${message.dropped}`);
  if (message.failed) lines.push(`Nicht verarbeitete Telegramme: ${message.failed}`);
  return lines;
}

/** The firmware the meter sent itself (OBIS 0.2.0), for the head. */
function firmwareLines(message: MeterMessage | null | undefined): string[] {
  const found = message?.values.find((v) => v.code.includes(":0.2.0*") && v.raw !== null);
  return found?.raw ? [`Firmware: ${scrub(found.raw, true)}`] : [];
}

function messageLines(input: MeterReportInput): string[] {
  const message = input.message;
  if (message === undefined) return [];
  if (message === null) return ["", NO_TELEGRAM];
  const lines = ["", "Werte:", ...message.values.map(valueLine), ...counterLines(message)];
  if (input.withTelegram) lines.push("", ...telegramLines(message));
  return lines;
}

function head(input: MeterReportInput): string[] {
  const plugin = input.plugin || "meter";
  const title = plugin === "meter" ? "Rückmeldung zum Stromzähler" : "Rückmeldung zum Zähler";
  return [
    `${title}: ${VERDICT_WORD[input.verdict]}`,
    ...(input.message ? [`Format: ${input.message.format.toUpperCase()}`] : []),
    `Programmversion: ${input.programVersion}`,
    ...(input.pluginVersion ? [`Plugin: ${plugin} ${input.pluginVersion}`] : []),
    ...firmwareLines(input.message),
    `Datum: ${input.date}`,
  ];
}

export function buildMeterReport(input: MeterReportInput): string {
  const lines = [...head(input), ...messageLines(input)];
  const note = scrub(input.note, false, input.known).trim();
  if (note) lines.push("", "Anmerkung:", note);
  return lines.join("\n");
}

/** The subject of the mail, the same when the website sends it. */
export function meterSubject(input: MeterReportInput): string {
  const format = input.message ? `: ${input.message.format.toUpperCase()}` : "";
  return `Zählerrückmeldung${format} – ${VERDICT_WORD[input.verdict]}`;
}

export function meterMailtoLink(input: MeterReportInput): string {
  const subject = meterSubject(input);
  const report = buildMeterReport(input);
  const text = fitsMail(report) ? report : [...head(input), "", PASTE_HINT, ""].join("\n");
  return `mailto:${FEEDBACK_ADDRESS}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(text)}`;
}

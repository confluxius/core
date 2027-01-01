import { asText } from "./asText";
import type { CalendarDoc, HistoryReply, StoredPoint, StatisticsReply } from "./api/types";
import { storedOnChange } from "./readings";
import type { EntityRecord } from "./stores/devices";
import { reading, textOf } from "./stores/display";

/** Moments in ms; null is a gap, never 0. */
export interface Dot {
  x: number;
  y: number | null;
}
export interface BandDot {
  x: number;
  low: number | null;
  high: number | null;
}
export interface ReadingLine {
  id: string;
  name: string;
  level: "raw" | "hour" | "day";
  dots: Dot[];
  /** From the lowest to the highest value of each hour or day; null for single values. */
  band: BandDot[] | null;
}
export interface ReadingBars {
  id: string;
  name: string;
  /** One per part of the calendar. */
  values: (number | null)[];
}
export interface Stretch {
  from: number;
  to: number;
  state: "on" | "off" | "unknown";
}
export interface Change {
  at: number;
  /** null: the value was not available. */
  text: string | null;
  /** It was like that when the period began. */
  before: boolean;
}
type Items = StatisticsReply["items"];

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

function finite(value: unknown): number | null {
  if (typeof value !== "string" && typeof value !== "number") return null;
  const found = Number(value);
  return value === "" || !Number.isFinite(found) ? null : found;
}

/** The distance from which on two values are not connected: confluxius writes nothing while it is
 * off, and a device that is asked rarely has no gap between two answers. */
export function gapLimit(times: number[], level: "raw" | "hour" | "day", steady: boolean): number {
  if (level === "hour") return 1.5 * HOUR;
  if (level === "day") return 1.5 * DAY;
  const steps = times.slice(1).map((t, i) => t - (times[i] ?? t)).sort((a, b) => a - b);
  const median = steps[Math.floor(steps.length / 2)] ?? 0;
  // what is stored when it changes is stored once an hour at least
  return Math.max(3 * median, (steady ? 15 : 65) * MINUTE);
}

/** The list with a gap between two entries that are too far apart. */
function withGaps<T extends { x: number }>(list: T[], limit: number, gap: (x: number) => T): T[] {
  return list.flatMap((one, i) => {
    const before = list[i - 1];
    return before !== undefined && one.x - before.x > limit ? [gap((before.x + one.x) / 2), one] : [one];
  });
}

/** When a period of the statistics began; its day or month is a local one. */
function beginOf(start: string, doc: CalendarDoc): number {
  if (start.includes("T")) return Date.parse(start);
  const own = doc.parts.find((p) => p.key === start);
  if (own !== undefined) return Date.parse(own.start);
  const month = doc.parts.find((p) => p.key === start.slice(0, 7));
  return month === undefined ? Date.parse(`${start}T00:00:00Z`) : Date.parse(month.start) + (Number(start.slice(8)) - 1) * DAY;
}

/** What was known when the period began stands at its edge; everything older is left out. */
function fromEdge(dots: Dot[], start: number): Dot[] {
  const found = dots.findIndex((d) => d.x > start); // they are sorted by time
  const first = found < 0 ? dots.length : found;
  const inside = dots.slice(first);
  const last = dots[first - 1];
  return last === undefined ? inside : [{ x: start, y: last.y }, ...inside];
}

function rawLine(entity: EntityRecord, points: StoredPoint[], start: number): Dot[] {
  const dots = points.map((p) => ({ x: Date.parse(p.t), y: p.quality === "valid" ? finite(p.value) : null }));
  const limit = gapLimit(dots.map((d) => d.x), "raw", !storedOnChange(entity));
  return fromEdge(withGaps(dots, limit, (x) => ({ x, y: null })), start);
}

/** The course of a number. A period of the statistics is drawn at its middle. */
export function lineOf(entity: EntityRecord, name: string, reply: HistoryReply, doc: CalendarDoc): ReadingLine {
  const { entity_id: id } = entity;
  const start = Date.parse(doc.start);
  if (reply.level === "raw") return { id, name, level: "raw", dots: rawLine(entity, reply.points, start), band: null };
  const level = reply.level === "hour" ? "hour" : "day";
  const middle = level === "hour" ? HOUR / 2 : DAY / 2;
  const limit = gapLimit([], level, true);
  const rows = reply.items.map((item) => ({ item, x: beginOf(item.start, doc) + middle })).filter(({ x }) => x > start);
  return {
    id,
    name,
    level,
    dots: withGaps(rows.map(({ item, x }): Dot => ({ x, y: finite(item.mean) })), limit, (x) => ({ x, y: null })),
    band: withGaps(
      rows.map(({ item, x }): BandDot => ({ x, low: finite(item.minimum), high: finite(item.maximum) })),
      limit,
      (x) => ({ x, low: null, high: null }),
    ),
  };
}

/** What a counter counted in each part of the period; Wh as kWh, like everywhere else. */
export function barsOf(entity: EntityRecord, name: string, items: Items, doc: CalendarDoc): ReadingBars {
  const byStart = new Map(items.map((item) => [item.start, item.increase]));
  const values = doc.parts.map(({ key }) => {
    const increase = byStart.get(key) ?? null;
    return increase === null ? null : finite(reading(increase, entity.unit ?? "").value);
  });
  return { id: entity.entity_id, name, values };
}

function flagOf(point: StoredPoint): Stretch["state"] {
  if (point.quality !== "valid" || typeof point.value !== "boolean") return "unknown";
  return point.value ? "on" : "off";
}

/** A switch over the whole period up to now. A value holds until the next one, but not longer
 * than a line would be drawn. */
export function stretchesOf(points: StoredPoint[], doc: CalendarDoc, now: number): Stretch[] {
  const start = Date.parse(doc.start);
  const end = Math.min(Date.parse(doc.end), now);
  const found: Stretch[] = [];
  const add = (begin: number, to: number, state: Stretch["state"]): void => {
    const from = Math.max(begin, start);
    const last = found.at(-1);
    if (to <= from) return;
    if (last?.state === state) last.to = to;
    else found.push({ from, to, state });
  };
  const times = points.map((p) => Date.parse(p.t));
  const limit = gapLimit(times, "raw", false);
  add(start, Math.min(times[0] ?? end, end), "unknown");
  points.forEach((point, i) => {
    const from = times[i] ?? end;
    const next = Math.min(times[i + 1] ?? end, end);
    const held = next - from > limit ? from + limit : next;
    add(from, held, flagOf(point));
    add(held, next, "unknown");
  });
  return found;
}

function wordOf(entity: EntityRecord, point: StoredPoint): string | null {
  if (point.quality !== "valid" || point.value === null || point.value === undefined) return null;
  return textOf(entity.value_texts, asText(point.value));
}

/** The changes of a text, the newest first; what it was before them comes last. */
export function changesOf(entity: EntityRecord, points: StoredPoint[], doc: CalendarDoc): Change[] {
  const start = Date.parse(doc.start);
  const found: Change[] = [];
  for (const point of points) {
    const text = wordOf(entity, point);
    const at = Date.parse(point.t);
    if (at < start) found.splice(0, 1, { at: start, text, before: true });
    else if (found.length === 0 || found.at(-1)?.text !== text) found.push({ at, text, before: false });
  }
  return found.reverse();
}

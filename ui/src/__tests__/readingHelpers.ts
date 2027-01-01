import type { CalendarDoc, HistoryReply, StoredPoint, StatisticsReply } from "../api/types";

const HOUR = 3_600_000;
export const iso = (ms: number): string => new Date(ms).toISOString().replace(".000Z", "Z");

/** A day in Berlin; `hours` 23 or 25 at a change of the clock. */
export function dayDoc(start = "2026-12-27T23:00:00Z", date = "2026-12-28", hours = 24): CalendarDoc {
  const from = Date.parse(start);
  const parts = Array.from({ length: hours }, (_, i) => iso(from + i * HOUR)).map((at) => ({ key: at, start: at }));
  return { span: "day", date, today: "2026-12-29", zone: "Europe/Berlin", start, end: iso(from + hours * HOUR), parts };
}

export function yearDoc(): CalendarDoc {
  const parts = Array.from({ length: 12 }, (_, month) => ({
    key: `2026-${String(month + 1).padStart(2, "0")}`,
    start: iso(Date.UTC(2026, month, 1) - (month > 2 && month < 10 ? 2 : 1) * HOUR),
  }));
  return {
    span: "year", date: "2026-01-01", today: "2026-12-29", zone: "Europe/Berlin",
    start: "2025-12-31T23:00:00Z", end: "2026-12-31T23:00:00Z", parts,
  };
}

export const rawPoint = (t: number, value: unknown, extra: Partial<StoredPoint> = {}): StoredPoint => ({
  t: iso(t), value_type: "decimal", value, quality: "valid", ...extra,
});
export const rawReply = (points: StoredPoint[]): HistoryReply => ({ level: "raw", thinned: false, points });

type Item = StatisticsReply["items"][number];
export const statItem = (start: string, extra: Partial<Item> = {}): Item => ({
  start, hours: 1, valid_seconds: 3600, mean: null, minimum: null, maximum: null, increase: null,
  energy_positive: null, energy_negative: null, ...extra,
});

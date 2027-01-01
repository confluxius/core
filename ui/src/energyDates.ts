import type { EnergySpan } from "./api/types";

/** Local days of the plant as "YYYY-MM-DD". They are counted as texts and in UTC, so the zone of
 * the browser never moves a day. */
const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;

function utc(date: string): Date {
  return new Date(`${date}T00:00:00Z`);
}
const text = (date: Date): string => date.toISOString().slice(0, 10);

export function isDay(value: string): boolean {
  if (!DAY.test(value)) return false;
  const date = utc(value);
  return !Number.isNaN(date.getTime()) && text(date) === value;
}

/** The first day of the day, month or year that holds the date. */
export function startOf(span: EnergySpan, date: string): string {
  if (span === "year") return `${date.slice(0, 4)}-01-01`;
  return span === "month" ? `${date.slice(0, 7)}-01` : date;
}

/** The date some days, months or years on; a day the month does not have becomes its last one. */
export function shiftDate(span: EnergySpan, date: string, steps: number): string {
  const from = utc(date);
  if (span === "day") {
    from.setUTCDate(from.getUTCDate() + steps);
    return text(from);
  }
  const day = from.getUTCDate();
  const months = span === "year" ? 12 * steps : steps;
  const target = new Date(Date.UTC(from.getUTCFullYear(), from.getUTCMonth() + months, 1));
  const last = new Date(Date.UTC(target.getUTCFullYear(), target.getUTCMonth() + 1, 0)).getUTCDate();
  target.setUTCDate(Math.min(day, last));
  return text(target);
}

/** The nearest day there can be something to see on; no day at all means today. */
export function clampDate(date: string | null, first: string | null, today: string): string {
  if (date === null || !isDay(date) || date > today) return today;
  return first !== null && date < first ? first : date;
}

const FORMATS: Record<EnergySpan, Intl.DateTimeFormatOptions> = {
  day: { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" },
  month: { month: "long", year: "numeric" },
  year: { year: "numeric" },
};

export function periodLabel(span: EnergySpan, date: string, language: string): string {
  return new Intl.DateTimeFormat(language, { ...FORMATS[span], timeZone: "UTC" }).format(utc(date));
}

/** The clock time of a moment at the place of the plant; UTC for a zone the browser does not know. */
export function clockIn(moment: string | Date, zone: string, language: string): string {
  const options: Intl.DateTimeFormatOptions = { hour: "2-digit", minute: "2-digit" };
  const date = new Date(moment);
  try {
    return new Intl.DateTimeFormat(language, { ...options, timeZone: zone }).format(date);
  } catch {
    return new Intl.DateTimeFormat(language, { ...options, timeZone: "UTC" }).format(date);
  }
}

/** Day and clock time of a moment at the place of the plant, or only the day. */
export function momentIn(moment: number, zone: string, language: string, withClock = true): string {
  const day: Intl.DateTimeFormatOptions = { day: "2-digit", month: "2-digit" };
  const options: Intl.DateTimeFormatOptions = withClock ? { ...day, hour: "2-digit", minute: "2-digit" } : { ...day, year: "numeric" };
  try {
    return new Intl.DateTimeFormat(language, { ...options, timeZone: zone }).format(moment);
  } catch {
    return new Intl.DateTimeFormat(language, { ...options, timeZone: "UTC" }).format(moment);
  }
}

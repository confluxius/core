/** Numbers and times of a battery group, as its two pages write them. */

/** A number as the language writes it, with a real minus sign. */
export function numberText(value: string, language: string, digits = 1): string {
  const parsed = Number(value);
  const text = new Intl.NumberFormat(language, { maximumFractionDigits: digits }).format(Math.abs(parsed));
  return parsed < 0 ? `−${text}` : text;
}

/** The time of day of a moment, with the day if that is not today. */
export function momentText(iso: string, now: Date, language: string): string {
  const moment = new Date(iso);
  const time = new Intl.DateTimeFormat(language, { hour: "2-digit", minute: "2-digit" }).format(moment);
  if (moment.toDateString() === now.toDateString()) return time;
  const day = new Intl.DateTimeFormat(language, { day: "numeric", month: "numeric" }).format(moment);
  return `${day}, ${time}`;
}

/** How long ago, in the largest unit that fits. */
export function ageOf(iso: string, now: Date): { unit: "minutes" | "hours" | "days"; count: number } {
  const minutes = Math.max(0, Math.floor((now.getTime() - new Date(iso).getTime()) / 60_000));
  if (minutes < 60) return { unit: "minutes", count: minutes };
  if (minutes < 48 * 60) return { unit: "hours", count: Math.floor(minutes / 60) };
  return { unit: "days", count: Math.floor(minutes / 1440) };
}

import { language } from "../../text";

/** A number of the platform as a person reads it; text that is no number stays. */
export function shownNumber(value: string, unit: string): string {
  const parsed = Number(value);
  const text = Number.isFinite(parsed)
    ? new Intl.NumberFormat(language.value, { maximumFractionDigits: 3 }).format(parsed)
    : value;
  return unit ? `${text} ${unit}` : text;
}

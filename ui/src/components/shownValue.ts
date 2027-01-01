import type { DisplayValue } from "../stores/display";
import { language, t } from "../text";

/** Watts are whole; the cells of a battery differ by millivolts, so a small voltage has three
 * places; anything else (kW too) has two. */
function digitsOf(size: number, unit: string): number {
  if (unit === "W") return 0;
  return unit === "V" && size < 10 ? 3 : 2;
}

function number(value: string, unit: string): string {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return value;
  const digits = digitsOf(Math.abs(parsed), unit);
  const text = new Intl.NumberFormat(language.value, { maximumFractionDigits: digits }).format(Math.abs(parsed));
  return parsed < 0 ? `−${text}` : text;
}

/** A number as the device page writes it, with its unit. */
export function figure(value: number, unit: string): string {
  const text = number(String(value), unit);
  return unit ? `${text} ${unit}` : text;
}

/** A value as the device page writes it, with its unit. */
export function shownValue(item: DisplayValue): string {
  if (item.kind === "onoff" || item.kind === "movement" || item.kind === "text") {
    return item.unit ? `${item.text} ${item.unit}` : item.text;
  }
  const text = number(item.text, item.unit);
  if (item.kind === "percent") return `${text} ${item.unit} ${t("devices.value.open")}`;
  return item.unit ? `${text} ${item.unit}` : text;
}

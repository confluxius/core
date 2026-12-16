import type { DisplayValue } from "../stores/display";
import { language, t } from "../text";

function number(value: string, unit: string): string {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return value;
  // watts are whole, anything else (kW too) has two places
  const digits = unit === "W" ? 0 : 2;
  const text = new Intl.NumberFormat(language.value, { maximumFractionDigits: digits }).format(Math.abs(parsed));
  return parsed < 0 ? `−${text}` : text;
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

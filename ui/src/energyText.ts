import type { EnergyDoc, EnergyQuantity } from "./api/types";

export type Part = "sun" | "battery" | "grid" | "house";
export interface Share {
  part: Part;
  kwh: number;
  percent: number;
}
export interface Shares {
  /** null: cannot be told from what is known. */
  origin: Share[] | null;
  use: Share[] | null;
}

const NONE: Shares = { origin: null, use: null };
/** A remainder this far below zero is the rounding of the meters. */
const ROUNDING = 0.05;

/** The parts of a whole; null when there is nothing to split or a part would be below zero. */
function split(whole: number, parts: [Part, number][]): Share[] | null {
  if (whole <= 0 || parts.some(([, kwh]) => kwh < -ROUNDING)) return null;
  return parts.map(([part, kwh]) => {
    const amount = Math.max(kwh, 0);
    return { part, kwh: amount, percent: Math.min(100, (amount / whole) * 100) };
  });
}

/** Where the power of the house came from and where the production went, from the sums over the
 * hours in which everything is known. */
export function shares(doc: EnergyDoc): Shares {
  if (!doc.plausible) return NONE;
  const amount = (quantity: EnergyQuantity): number | null => {
    const found = doc.compared[quantity];
    return found === undefined ? null : Number(found);
  };
  // without a place the hours of the night are missing, and with them the power from the grid
  const nights = !doc.hints.some((hint) => hint.code === "location_missing");
  const production = amount("pv_production");
  const bought = amount("grid_import");
  const sold = amount("grid_export");
  const house = amount("house_consumption");
  if (production === null || bought === null || sold === null || house === null) return NONE;
  const charged = amount("battery_charge");
  const discharged = amount("battery_discharge");
  const battery = (value: number | null): [Part, number][] => (value === null ? [] : [["battery", value]]);
  const origin = split(house, [["sun", house - bought - (discharged ?? 0)], ...battery(discharged), ["grid", bought]]);
  const use = split(production, [["house", production - sold - (charged ?? 0)], ...battery(charged), ["grid", sold]]);
  // charging from the grid mixes both: one bar without the other would be half the truth
  return (origin === null && house > 0) || (use === null && production > 0) ? NONE : { origin: nights ? origin : null, use };
}

/** Whether the consumption follows from numbers that cannot be true. */
export function doubtful(doc: EnergyDoc): boolean {
  return !doc.plausible && doc.total?.values.house_consumption.origin === "calculated";
}

/** Whether one amount is larger than another in the hours in which both are known: a share of it
 * would be below zero, and the 0 of the platform only the end of the scale. */
export function exceeds(doc: EnergyDoc, part: EnergyQuantity, whole: EnergyQuantity): boolean {
  return Number(doc.compared[part] ?? 0) > Number(doc.compared[whole] ?? Infinity);
}

export function kwh(value: string | number, language: string): string {
  const number = new Intl.NumberFormat(language, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  return `${number.format(Number(value))} kWh`;
}

/** A share from 0 to 1 in full percent; what is there but small, or nearly all, is not rounded away. */
export function percent(value: string | number, language: string): string {
  const share = Number(value);
  if (share > 0 && share < 0.005) return "< 1 %";
  if (share < 1 && share >= 0.995) return "> 99 %";
  return `${new Intl.NumberFormat(language, { maximumFractionDigits: 0 }).format(share * 100)} %`;
}

export function watts(value: string | number, language: string): string {
  const power = Number(value);
  const large = Math.abs(power) >= 1000;
  const number = new Intl.NumberFormat(language, {
    minimumFractionDigits: large ? 1 : 0,
    maximumFractionDigits: large ? 1 : 0,
  });
  return large ? `${number.format(power / 1000)} kW` : `${number.format(power)} W`;
}

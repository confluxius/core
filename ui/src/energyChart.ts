import type {
  EnergyDoc, EnergyPeriod, EnergyQuantity, EnergySpan, StorageCurveDoc, StorageCurveItem,
} from "./api/types";
import { doubtful } from "./energyText";
import { clockIn, periodLabel, shiftDate } from "./energyDates";

export interface ChartPoint {
  /** Under the axis, and in full for the tooltip and the table. */
  label: string;
  long: string;
  /** What a click opens; null: nothing. */
  open: { span: EnergySpan; date: string } | null;
}
export type ChartQuantity = EnergyQuantity | "battery_level";
export interface ChartSeries {
  quantity: ChartQuantity;
  /** One per point; null: not known, never 0. */
  values: (number | null)[];
  partial: boolean[];
}
/** What the chart and the table show, without anything of how it is drawn. */
export interface ChartModel {
  kind: "line" | "bar";
  unit: "kW" | "kWh" | "%";
  points: ChartPoint[];
  series: ChartSeries[];
}

/** Powers finer, they are often below 1 kW. */
const DIGITS: Record<ChartModel["unit"], number> = { kW: 2, kWh: 1, "%": 0 };

/** A number of the chart without its unit. */
export function shownValue(value: number, unit: ChartModel["unit"], language: string): string {
  const digits = DIGITS[unit];
  const format = { minimumFractionDigits: digits, maximumFractionDigits: digits };
  return new Intl.NumberFormat(language, format).format(value);
}

const DAY_SERIES: EnergyQuantity[] = ["pv_production", "house_consumption", "grid_import", "grid_export"];
const BAR_SERIES: EnergyQuantity[] = ["pv_production", "house_consumption"];
const FOLLOWS_FROM: EnergyQuantity[] = ["pv_production", "grid_import", "grid_export"];
const HOUR = 3600;

/** The local day of a moment as "YYYY-MM-DD". */
function dayFormat(zone: string): Intl.DateTimeFormat {
  const options: Intl.DateTimeFormatOptions = { year: "numeric", month: "2-digit", day: "2-digit" };
  try {
    return new Intl.DateTimeFormat("en-CA", { ...options, timeZone: zone });
  } catch {
    return new Intl.DateTimeFormat("en-CA", { ...options, timeZone: "UTC" });
  }
}

/** Which day, and where. */
type Day = Pick<EnergyDoc, "date" | "zone" | "start">;

/** The moments of the whole day in steps: 23 or 25 hours when the clock changes. */
function momentsOf(doc: Day, seconds: number): Date[] {
  const day = dayFormat(doc.zone);
  const start = new Date(doc.start).getTime();
  const found: Date[] = [];
  for (let at = start; at < start + 26 * HOUR * 1000; at += seconds * 1000) {
    const moment = new Date(at);
    if (day.format(moment) !== doc.date) break;
    found.push(moment);
  }
  return found;
}

function clockPoints(doc: Day, moments: Date[], language: string): ChartPoint[] {
  return moments.map((moment) => {
    const label = clockIn(moment, doc.zone, language);
    return { label, long: label, open: null };
  });
}

function curveOf(doc: EnergyDoc, curve: NonNullable<EnergyDoc["curve"]>, language: string): ChartModel {
  const moments = momentsOf(doc, curve.slot_seconds);
  const series = DAY_SERIES.flatMap((quantity): ChartSeries[] => {
    const slots = curve.values[quantity];
    if (slots === undefined) return [];
    const values = moments.map((_, i) => {
      const watts = slots[i] ?? null;
      return watts === null ? null : Number(watts) / 1000;
    });
    return [{ quantity, values, partial: values.map(() => false) }];
  });
  return { kind: "line", unit: "kW", points: clockPoints(doc, moments, language), series };
}

function barsOf(quantities: EnergyQuantity[], items: (EnergyPeriod | undefined)[]): ChartSeries[] {
  return quantities.map((quantity) => {
    const values = items.map((item) => item?.values[quantity]);
    return {
      quantity,
      values: values.map((v) => (v === undefined || v.energy_kwh === null ? null : Number(v.energy_kwh))),
      partial: values.map((v) => v?.status === "partial"),
    };
  });
}

/** Whether the hours of a quantity mean something: a meter reading that moves in steps does not
 * say when the energy flowed. */
function fromPowers(doc: EnergyDoc, quantity: EnergyQuantity): boolean {
  const own = doc.sources.filter((s) => s.quantity === quantity);
  if (own.length > 0) return own.every((s) => s.kind === "power");
  if (quantity !== "house_consumption") return false;
  const batteries = doc.sources.filter((s) => s.quantity.startsWith("battery_"));
  return FOLLOWS_FROM.every((q) => fromPowers(doc, q)) && batteries.every((s) => s.kind === "power");
}

function hoursOf(doc: EnergyDoc, language: string): ChartModel {
  const moments = momentsOf(doc, HOUR);
  const byStart = new Map(doc.items.map((item) => [new Date(item.start).getTime(), item]));
  const items = moments.map((moment) => byStart.get(moment.getTime()));
  const quantities = DAY_SERIES.filter((quantity) => fromPowers(doc, quantity));
  return { kind: "bar", unit: "kWh", points: clockPoints(doc, moments, language), series: barsOf(quantities, items) };
}

function periodsOf(doc: EnergyDoc, language: string): ChartModel {
  const inner = doc.span === "year" ? "month" : "day";
  const dates: string[] = [];
  const same = doc.span === "year" ? 4 : 7; // the letters of "2026" and of "2026-12"
  for (let date = doc.date; date.slice(0, same) === doc.date.slice(0, same); date = shiftDate(inner, date, 1)) {
    dates.push(date);
  }
  const byKey = new Map(doc.items.map((item) => [item.start, item]));
  const items = dates.map((date) => byKey.get(inner === "month" ? date.slice(0, 7) : date));
  const short = new Intl.DateTimeFormat(language, inner === "month" ? { month: "short", timeZone: "UTC" } : { day: "numeric", timeZone: "UTC" });
  const points = dates.map((date, i) => ({
    label: inner === "month" ? short.format(new Date(date)) : dayNumber(short, date, language),
    long: periodLabel(inner, date, language),
    open: items[i] === undefined ? null : { span: inner, date } as const,
  }));
  return { kind: "bar", unit: "kWh", points, series: barsOf(BAR_SERIES, items) };
}
const dayNumber = (format: Intl.DateTimeFormat, date: string, language: string): string =>
  language === "de" ? `${format.format(new Date(date))}.` : format.format(new Date(date));

/** The state of charge of a storage over the whole day; null without any value. */
export function storageChart(doc: StorageCurveDoc, item: StorageCurveItem, language: string): ChartModel | null {
  if (item.values.length === 0) return null;
  const moments = momentsOf(doc, item.slot_seconds);
  const values = moments.map((_, i) => {
    const value = item.values[i] ?? null;
    return value === null ? null : Number(value);
  });
  const series: ChartSeries[] = [{ quantity: "battery_level", values, partial: values.map(() => false) }];
  return { kind: "line", unit: "%", points: clockPoints(doc, moments, language), series };
}

/** The course of a view; null when there is nothing that could be drawn. */
export function chartOf(doc: EnergyDoc, language: string): ChartModel | null {
  let model: ChartModel;
  if (doc.span !== "day") model = periodsOf(doc, language);
  else if (doc.curve !== null) model = curveOf(doc, doc.curve, language);
  else model = hoursOf(doc, language);
  const wrong = doubtful(doc) ? "house_consumption" : null;
  const shown = model.series.filter((one) => one.quantity !== wrong);
  const series = shown.filter((one) => one.values.some((value) => value !== null));
  return series.length === 0 ? null : { ...model, series };
}

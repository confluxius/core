import type { LocationQuery, RouteLocationRaw } from "vue-router";
import type { EnergySpan } from "./api/types";
import { isDay } from "./energyDates";
import { MAX_READINGS } from "./readings";

/** What the energy page shows, as it stands in its address. */
export interface EnergyAddress {
  show: "balance" | "readings";
  span: EnergySpan;
  /** null: today, also after midnight. */
  date: string | null;
  /** The ids of the chosen values; they stay while the balance is shown. */
  values: string[];
}

/** The words in the address are German like the other addresses of the UI. */
const SPANS: Record<EnergySpan, string> = { day: "tag", month: "monat", year: "jahr" };
export const SPAN_ORDER: EnergySpan[] = ["day", "month", "year"];
const READINGS = "messwerte";

function valuesOf(text: unknown): string[] {
  if (typeof text !== "string") return [];
  return [...new Set(text.split(",").filter((id) => id !== ""))].slice(0, MAX_READINGS);
}

/** Anything the address does not say, or says wrongly, has its default. */
export function readAddress(query: LocationQuery): EnergyAddress {
  const { zeige, ansicht, datum, werte } = query;
  return {
    show: zeige === READINGS ? "readings" : "balance",
    span: SPAN_ORDER.find((s) => SPANS[s] === ansicht) ?? "day",
    date: typeof datum === "string" && isDay(datum) ? datum : null,
    values: valuesOf(werte),
  };
}

export function writeAddress({ show, span, date, values }: EnergyAddress): Record<string, string> {
  const query: Record<string, string> = show === "readings" ? { zeige: READINGS } : {};
  query.ansicht = SPANS[span];
  if (date !== null) query.datum = date;
  if (values.length > 0) query.werte = values.join(",");
  return query;
}

/** The course of one value today. */
export function readingLink(entityId: string): RouteLocationRaw {
  return { name: "energy", query: writeAddress({ show: "readings", span: "day", date: null, values: [entityId] }) };
}

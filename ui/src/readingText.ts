import type { CalendarDoc } from "./api/types";
import { figure } from "./components/shownValue";
import { clockIn, periodLabel } from "./energyDates";
import { entityName, reading } from "./stores/display";
import type { ReadingResult } from "./stores/readings";
import { t } from "./text";

/** An hour, a day or a month of a period: short under the axis, in full elsewhere. */
export function partLabel(part: CalendarDoc["parts"][number], doc: CalendarDoc, language: string, long = false): string {
  if (doc.span === "day") {
    const from = clockIn(part.start, doc.zone, language);
    return long ? `${from} – ${clockIn(new Date(Date.parse(part.start) + 3_600_000), doc.zone, language)}` : from;
  }
  if (doc.span === "month") {
    if (long) return periodLabel("day", part.key, language);
    const day = String(Number(part.key.slice(8)));
    return language === "de" ? `${day}.` : day;
  }
  if (long) return periodLabel("month", `${part.key}-01`, language);
  return new Intl.DateTimeFormat(language, { month: "short", timeZone: "UTC" }).format(new Date(`${part.key}-01T00:00:00Z`));
}

/** The figures of a value over the period in one line; null: there are none. */
export function summaryLine({ entity, kind, summary }: ReadingResult): string | null {
  if (summary === null) return null;
  const name = entityName(entity);
  const unit = entity.unit ?? "";
  if (kind === "counter") {
    if (summary.increase === null) return null;
    const amount = reading(String(summary.increase), unit);
    return t("readings.summary.counter", { name, amount: figure(Number(amount.value), amount.unit) });
  }
  const { minimum, mean, maximum } = summary;
  if (minimum === null || mean === null || maximum === null) return null;
  return t("readings.summary", { name, low: figure(minimum, unit), mean: figure(mean, unit), high: figure(maximum, unit) });
}

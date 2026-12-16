/** The last 24 hours of the values of a device, for the report on its profile: per value the
 * lowest, the mean and the highest of the hourly statistics, and for a counter its increase.
 * Wrong factors, signs and standing counters show there. */

import type { StatisticsReply } from "./api/types";

export interface DayStat {
  point: string;
  unit: string | null;
  minimum: string | null;
  mean: string | null;
  maximum: string | null;
  increase: string | null;
}

const DAY_MS = 24 * 3600 * 1000;

/** A computed number as short text, without the noise of binary fractions. */
function short(value: number): string {
  return String(Number(value.toPrecision(10)));
}

/** The text of the lowest or highest of the given numbers, as the server wrote it. */
function extreme(values: (string | null)[], pick: (a: number, b: number) => boolean): string | null {
  let best: string | null = null;
  for (const value of values) {
    if (value !== null && (best === null || pick(Number(value), Number(best)))) best = value;
  }
  return best;
}

/** One summary of hourly rows: lowest minimum, highest maximum, the mean weighed by the valid
 * seconds, the sum of the increase; null without rows. */
export function summarizeDay(items: StatisticsReply["items"]): Omit<DayStat, "point" | "unit"> | null {
  if (items.length === 0) return null;
  let seconds = 0;
  let weighed = 0;
  let increase: number | null = null;
  for (const item of items) {
    if (item.mean !== null && item.valid_seconds > 0) {
      seconds += item.valid_seconds;
      weighed += Number(item.mean) * item.valid_seconds;
    }
    if (item.increase !== null) increase = (increase ?? 0) + Number(item.increase);
  }
  return {
    minimum: extreme(items.map((i) => i.minimum), (a, b) => a < b),
    mean: seconds > 0 ? short(weighed / seconds) : null,
    maximum: extreme(items.map((i) => i.maximum), (a, b) => a > b),
    increase: increase === null ? null : short(increase),
  };
}

/** The one request the day report makes: the client of the platform fits, and so does a test. */
interface Getter {
  get(path: string): Promise<StatisticsReply>;
}

/** The statistics of the last 24 hours before `now`, one request per value; a value whose
 * statistics fail (no database: 503) or that has no hours is left out. */
export async function loadDay(
  api: Getter,
  entities: readonly { point: string; entity_id: string; unit: string | null }[],
  now: Date,
): Promise<DayStat[]> {
  const from = encodeURIComponent(new Date(now.getTime() - DAY_MS).toISOString());
  const to = encodeURIComponent(now.toISOString());
  const rows = await Promise.all(
    entities.map(async ({ point, entity_id, unit }) => {
      try {
        const path = `/api/v1/statistics/${encodeURIComponent(entity_id)}?period=hour&from=${from}&to=${to}`;
        const day = summarizeDay((await api.get(path)).items);
        return day === null ? null : { point, unit, ...day };
      } catch {
        return null;
      }
    }),
  );
  return rows.filter((row): row is DayStat => row !== null);
}

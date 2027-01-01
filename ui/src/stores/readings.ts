import { defineStore } from "pinia";
import { ref } from "vue";
import { ApiError } from "../api/client";
import type { CalendarDoc, EnergySpan, HistoryReply, StatisticsReply } from "../api/types";
import { summarizeDay } from "../dayReport";
import { startOf } from "../energyDates";
import { hasStatistics, isReading, kindFound, kindOf, storedOnChange, type ReadingKind } from "../readings";
import type { DeviceRecord, EntityRecord } from "./devices";
import { useSession } from "./session";

export interface ReadingDevice {
  uid: string;
  name: string;
  entities: EntityRecord[];
}
export interface ReadingSummary {
  minimum: number | null;
  mean: number | null;
  maximum: number | null;
  increase: number | null;
}
export interface ReadingResult {
  entity: EntityRecord;
  kind: ReadingKind;
  reply: HistoryReply | null;
  /** The figures of the whole period; null: there are none for this value. */
  summary: ReadingSummary | null;
  failed: "unavailable" | "lost" | null;
}
interface Wanted {
  span: EnergySpan;
  date: string | null;
  ids: string[];
}

const TICK_MS = 60_000;
const MAX_POINTS = 1000;
/** Changes must not be thinned out: as many as the platform gives. */
const MAX_CHANGES = 5000;
/** A value that is stored when it changes is repeated every hour: that far back it was stored. */
const LOOK_BACK_MS = 65 * 60_000;
/** What a counter counted is shown by the next smaller period. */
const INNER: Record<EnergySpan, string> = { day: "hour", month: "day", year: "month" };

const boundsOf = (from: string, to: string): string => `from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`;
const amount = (value: string | null): number | null => (value === null ? null : Number(value));

/** The figures of the periods together; null: there are none. */
function figuresOf(items: StatisticsReply["items"]): ReadingSummary | null {
  const found = summarizeDay(items);
  if (found === null) return null;
  const { minimum, mean, maximum, increase } = found;
  return { minimum: amount(minimum), mean: amount(mean), maximum: amount(maximum), increase: amount(increase) };
}

/** The figures of a month, a year or a counter are in its course: reading them again would
 * walk through every hour a second time. */
async function summaryOf(
  kind: ReadingKind, reply: HistoryReply, asked: Promise<ReadingSummary | null> | null, ask: () => Promise<ReadingSummary | null>,
): Promise<ReadingSummary | null> {
  if (!hasStatistics(kind)) return null;
  if (asked !== null) return asked;
  return reply.level === "raw" ? ask() : figuresOf(reply.items);
}

function devicesOf(devices: DeviceRecord[], entities: EntityRecord[]): ReadingDevice[] {
  return devices
    .filter((d) => d.orphaned !== true)
    .map((d) => ({
      uid: d.uid,
      name: d.name ?? d.model ?? d.device_key,
      entities: entities.filter((e) => e.device_uid === d.uid && isReading(e)),
    }))
    .filter((d) => d.entities.length > 0)
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** The stored values of a day, month or year. Without an answer there are no curves at all: old
 * ones must never pass for those of another period. */
export const useReadings = defineStore("readings", () => {
  const session = useSession();
  const devices = ref<ReadingDevice[]>([]);
  const listed = ref(false);
  const calendar = ref<CalendarDoc | null>(null);
  const results = ref<ReadingResult[]>([]);
  const missing = ref<string[]>([]);
  const loading = ref(false);
  const failed = ref<"lost" | null>(null);
  let wanted: Wanted | null = null;
  let request = 0;
  let timer: ReturnType<typeof setInterval> | null = null;

  async function loadList(): Promise<void> {
    if (listed.value) return;
    const [found, values] = await Promise.all([
      session.api.get<{ items: DeviceRecord[] }>("/api/v1/devices"),
      session.api.get<{ items: EntityRecord[] }>("/api/v1/entities"),
    ]);
    devices.value = devicesOf(found.items, values.items);
    listed.value = true;
  }

  async function readCalendar({ span, date }: Wanted): Promise<CalendarDoc> {
    const path = `/api/v1/calendar?span=${span}`;
    if (date === null) return session.api.get<CalendarDoc>(path);
    try {
      return await session.api.get<CalendarDoc>(`${path}&date=${date}`);
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 422) throw error;
      return session.api.get<CalendarDoc>(path); // a day there is not (yet): today
    }
  }

  async function readSummary(id: string, span: EnergySpan, bounds: string): Promise<ReadingSummary | null> {
    try {
      const { items } = await session.api.get<StatisticsReply>(`/api/v1/statistics/${id}?period=${span}&${bounds}`);
      return figuresOf(items);
    } catch {
      return null; // the course is worth showing without its figures
    }
  }

  /** Single values from a little before the period on, or what a counter counted. */
  function readCourse(entity: EntityRecord, kind: ReadingKind, doc: CalendarDoc): Promise<HistoryReply> {
    const path = `/api/v1/history/${encodeURIComponent(entity.entity_id)}?`;
    const limit = `&max_points=${kind === "number" || kind === "counter" ? MAX_POINTS : MAX_CHANGES}`;
    if (kind === "counter") {
      return session.api.get<HistoryReply>(`${path}${boundsOf(doc.start, doc.end)}${limit}&resolution=${INNER[doc.span]}`);
    }
    // the hours and days of a month or year begin with it: they make its figures too
    const looksBack = storedOnChange(entity) && (doc.span === "day" || !hasStatistics(kind));
    const start = Date.parse(doc.start) - (looksBack ? LOOK_BACK_MS : 0);
    const from = new Date(start).toISOString().replace(".000Z", "Z");
    return session.api.get<HistoryReply>(`${path}${boundsOf(from, doc.end)}${limit}`);
  }

  /** The single values of a number may be deleted or never stored: its hours are still there. */
  async function orHours(entity: EntityRecord, kind: ReadingKind, reply: HistoryReply, doc: CalendarDoc): Promise<HistoryReply> {
    if (kind !== "number" || reply.level !== "raw" || reply.points.length > 0) return reply;
    const path = `/api/v1/history/${encodeURIComponent(entity.entity_id)}?${boundsOf(doc.start, doc.end)}`;
    try {
      return await session.api.get<HistoryReply>(`${path}&max_points=${MAX_POINTS}&resolution=hour`);
    } catch {
      return reply;
    }
  }

  async function readOne(entity: EntityRecord, doc: CalendarDoc): Promise<ReadingResult> {
    const kind = kindOf(entity);
    const ask = () => readSummary(encodeURIComponent(entity.entity_id), doc.span, boundsOf(doc.start, doc.end));
    // the single values of a day say nothing exact about it: ask at once, not one after the other
    const asked = kind === "number" && doc.span === "day" ? ask() : null;
    try {
      const reply = await orHours(entity, kind, await readCourse(entity, kind, doc), doc);
      const summary = await summaryOf(kind, reply, asked, ask);
      const found = reply.level === "raw" ? kindFound(kind, reply.points) : kind;
      return { entity, kind: found, reply, summary, failed: null };
    } catch (error) {
      const why = error instanceof ApiError && error.status === 503 ? "unavailable" : "lost";
      return { entity, kind, reply: null, summary: null, failed: why };
    }
  }

  async function load(): Promise<void> {
    if (wanted === null) return;
    const mine = ++request;
    const now = wanted;
    try {
      const [doc] = await Promise.all([readCalendar(now), loadList()]);
      if (mine !== request) return;
      const known = new Map(devices.value.flatMap((d) => d.entities.map((e) => [e.entity_id, e])));
      const chosen = now.ids.flatMap((id) => known.get(id) ?? []);
      const found = await Promise.all(chosen.map((entity) => readOne(entity, doc)));
      if (mine !== request) return;
      calendar.value = doc;
      results.value = found;
      missing.value = now.ids.filter((id) => !known.has(id));
      failed.value = null;
    } catch {
      if (mine !== request) return;
      results.value = [];
      failed.value = "lost";
    }
    loading.value = false;
  }

  /** Show values over the period that holds the date; null: the one of today, also after midnight. */
  async function open(span: EnergySpan, date: string | null, ids: string[]): Promise<void> {
    wanted = { span, date, ids };
    results.value = [];
    missing.value = [];
    failed.value = null;
    loading.value = true;
    await load();
  }

  function isDue(): boolean {
    if (failed.value !== null || results.value.some((r) => r.failed !== null)) return true;
    const doc = calendar.value;
    return doc === null ? false : doc.date === startOf(doc.span, doc.today);
  }

  function refresh(): void {
    if (!document.hidden && !loading.value && isDue()) void load();
  }

  function start(): void {
    if (timer !== null) return;
    timer = setInterval(refresh, TICK_MS);
    document.addEventListener("visibilitychange", refresh);
  }

  /** Leaving the page: the names and values may change until it is opened again. */
  function stop(): void {
    if (timer !== null) clearInterval(timer);
    timer = null;
    document.removeEventListener("visibilitychange", refresh);
    request += 1;
    wanted = null;
    listed.value = false;
  }

  return { devices, listed, calendar, results, missing, loading, failed, open, start, stop };
});

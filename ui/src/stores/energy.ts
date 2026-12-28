import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { ApiError } from "../api/client";
import type { EnergyDoc, EnergyNow, EnergySpan } from "../api/types";
import { startOf } from "../energyDates";
import type { DeviceRecord } from "./devices";
import { useSession } from "./session";

const TICK_MS = 10_000;
/** Whether the view is the day, month or year of today at the plant. */
function isRunning(view: EnergyDoc | null): boolean {
  return view === null ? false : view.date === startOf(view.span, view.today);
}
const VIEW_TICKS = 6; // the view every minute, the powers with every tick

/** One day, month or year of the energy page. Without an answer there are no numbers at all: old
 * ones must never pass for those of another day or of now. */
export const useEnergy = defineStore("energy", () => {
  const session = useSession();
  const view = ref<EnergyDoc | null>(null);
  const now = ref<EnergyNow | null>(null);
  const failed = ref<"lost" | "unavailable" | null>(null);
  const loading = ref(false);
  const names = ref<ReadonlyMap<string, string>>(new Map());
  /** The last known limits, so that paging does not wait for an answer. */
  const limits = ref<{ today: string; first: string | null } | null>(null);
  let wanted: { span: EnergySpan; date: string | null } | null = null;
  let request = 0;
  let timer: ReturnType<typeof setInterval> | null = null;
  let ticks = 0;

  const running = computed(() => isRunning(view.value));
  const isToday = computed(() => running.value && view.value?.span === "day");

  async function read(span: EnergySpan, date: string | null): Promise<EnergyDoc> {
    const query = date === null ? "" : `&date=${date}`;
    return session.api.get<EnergyDoc>(`/api/v1/balance/view?span=${span}${query}`);
  }

  async function load(): Promise<void> {
    if (wanted === null) return;
    const mine = ++request;
    const { span, date } = wanted;
    try {
      const found = await read(span, date);
      if (mine !== request) return;
      view.value = found;
      limits.value = { today: found.today, first: found.first_day };
      failed.value = null;
    } catch (error) {
      if (mine !== request) return;
      if (error instanceof ApiError && error.status === 422 && date !== null) {
        wanted = { span, date: null }; // a day there is not (yet): today
        await load();
        return;
      }
      view.value = null;
      now.value = null;
      failed.value = error instanceof ApiError && error.status === 503 ? "unavailable" : "lost";
    }
    loading.value = false;
  }

  async function loadNow(): Promise<void> {
    if (!isToday.value) {
      now.value = null;
      return;
    }
    const mine = request;
    try {
      const found = await session.api.get<EnergyNow>("/api/v1/balance/now");
      if (mine === request && isToday.value) now.value = found;
    } catch {
      now.value = null;
    }
  }

  /** Show the period that holds the date; null: the one of today, also after midnight. */
  async function open(span: EnergySpan, date: string | null): Promise<void> {
    wanted = { span, date };
    view.value = null;
    now.value = null;
    failed.value = null;
    loading.value = true;
    ticks = 0;
    await load();
    await loadNow();
  }

  async function loadNames(): Promise<void> {
    try {
      const { items } = await session.api.get<{ items: DeviceRecord[] }>("/api/v1/devices");
      names.value = new Map(items.flatMap((d) => (d.name === null ? [] : [[d.uid, d.name]])));
    } catch {
      // the list then names the values instead of the devices
    }
  }

  function tick(): void {
    if (document.hidden || loading.value) return;
    ticks += 1;
    if (ticks % VIEW_TICKS === 0 && (running.value || failed.value !== null)) void load();
    void loadNow();
  }

  function onVisibility(): void {
    if (document.hidden) return;
    if (running.value || failed.value !== null) void load();
    void loadNow();
  }

  function start(): void {
    if (timer !== null) return;
    void loadNames();
    timer = setInterval(tick, TICK_MS);
    document.addEventListener("visibilitychange", onVisibility);
  }

  function stop(): void {
    if (timer !== null) clearInterval(timer);
    timer = null;
    document.removeEventListener("visibilitychange", onVisibility);
  }

  return { view, now, failed, loading, names, limits, running, open, start, stop };
});

import { defineStore } from "pinia";
import { ref } from "vue";
import { ApiError } from "../api/client";
import type { StorageCurveDoc, StoragesDoc } from "../api/types";
import { useSession } from "./session";

const TICK_MS = 10_000;
const CURVE_TICKS = 6; // the curve every minute, the moment with every tick

/** The storage on the energy page. It does not need the balance: a plant without a grid meter
 * has one too. Without an answer there is nothing to show, never something old. */
export const useStorages = defineStore("storages", () => {
  const session = useSession();
  const now = ref<StoragesDoc | null>(null);
  const curve = ref<StorageCurveDoc | null>(null);
  /** When `now` was read. */
  const readAt = ref(new Date());
  /** The day on the page; null: a month or a year. */
  let wanted: { date: string | null; today: boolean } | null = null;
  let request = 0;
  let timer: ReturnType<typeof setInterval> | null = null;
  let ticks = 0;

  async function read<T>(path: string): Promise<T | null> {
    try {
      return await session.api.get<T>(path);
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      return null;
    }
  }

  async function loadNow(): Promise<void> {
    if (!wanted?.today) return;
    const mine = request;
    const found = await read<StoragesDoc>("/api/v1/storages");
    if (mine !== request) return;
    readAt.value = new Date();
    now.value = found;
  }

  async function loadCurve(): Promise<void> {
    if (wanted === null) return;
    const mine = request;
    const query = wanted.date === null || wanted.today ? "" : `?date=${wanted.date}`;
    const found = await read<StorageCurveDoc>(`/api/v1/storages/curve${query}`);
    if (mine === request) curve.value = found;
  }

  /** Show a day; null: today, also after midnight. */
  function open(date: string | null, today: boolean): void {
    close();
    wanted = { date, today };
    void loadNow();
    void loadCurve();
  }

  /** Show no day: neither block nor curve. */
  function close(): void {
    request += 1;
    wanted = null;
    now.value = null;
    curve.value = null;
    ticks = 0;
  }

  const curveIsDue = () => wanted?.today === true || curve.value === null;

  function tick(): void {
    if (document.hidden) return;
    ticks += 1;
    void loadNow();
    if (ticks % CURVE_TICKS === 0 && curveIsDue()) void loadCurve();
  }

  function onVisibility(): void {
    if (document.hidden) return;
    void loadNow();
    if (curveIsDue()) void loadCurve();
  }

  function start(): void {
    if (timer !== null) return;
    timer = setInterval(tick, TICK_MS);
    document.addEventListener("visibilitychange", onVisibility);
  }

  function stop(): void {
    if (timer !== null) clearInterval(timer);
    timer = null;
    document.removeEventListener("visibilitychange", onVisibility);
  }

  return { now, curve, readAt, open, close, start, stop };
});

import { defineStore } from "pinia";
import { computed, ref } from "vue";
import type { LogEntry, LogLevel, LogPage } from "../api/types";
import { useSession } from "./session";

export const POLL_MS = 1000;
export const MAX_ENTRIES = 2000;
const FIRST_LIMIT = 200;
const POLL_LIMIT = 2000;

/** The log of the platform, followed live by asking for what is new once a second. */
export const useLogs = defineStore("logs", () => {
  const session = useSession();
  const entries = ref<LogEntry[]>([]);
  const level = ref<LogLevel>("INFO");
  const query = ref("");
  const live = ref(true);
  const lost = ref(false);
  const loaded = ref(false);
  /** Counts how often the list was replaced by a fresh load; the view starts over then. */
  const epoch = ref(0);

  let lastSeq: number | null = null;
  let generation = 0;
  let busy = false;
  /** A request failed: the numbers may belong to a platform that is gone, so load afresh. */
  let stale = false;
  let timer: ReturnType<typeof setInterval> | null = null;
  let listening = false;

  const visible = computed(() => {
    const needle = query.value.trim().toLowerCase();
    if (needle === "") return entries.value;
    return entries.value.filter(
      (e) => e.message.toLowerCase().includes(needle) || e.logger.toLowerCase().includes(needle),
    );
  });

  function hidden(): boolean {
    return document.visibilityState === "hidden";
  }

  async function reload(): Promise<void> {
    const mine = ++generation;
    lastSeq = null;
    try {
      const answer = await session.api.get<LogPage>(
        `/api/v1/logs?level=${level.value}&limit=${FIRST_LIMIT}`,
      );
      if (mine !== generation) return;
      entries.value = answer.items;
      lastSeq = answer.last_seq;
      loaded.value = true;
      lost.value = false;
      stale = false;
      epoch.value += 1;
    } catch {
      if (mine === generation) {
        lost.value = true;
        stale = true;
      }
    }
  }

  async function poll(): Promise<void> {
    if (!live.value || hidden() || busy) return;
    busy = true;
    try {
      if (lastSeq === null || stale) {
        await reload();
        return;
      }
      const mine = generation;
      const answer = await session.api.get<LogPage>(
        `/api/v1/logs?after=${lastSeq}&level=${level.value}&limit=${POLL_LIMIT}`,
      );
      if (mine !== generation) return;
      lost.value = false;
      if (answer.last_seq < lastSeq) {
        // the platform restarted and numbers again from 1
        await reload();
        return;
      }
      lastSeq = answer.last_seq;
      if (answer.items.length > 0) {
        entries.value = [...entries.value, ...answer.items].slice(-MAX_ENTRIES);
      }
    } catch {
      lost.value = true;
      stale = true;
    } finally {
      busy = false;
    }
  }

  function onVisibility(): void {
    if (!hidden()) void poll();
  }

  function start(): void {
    void reload();
    if (timer === null) timer = setInterval(() => void poll(), POLL_MS);
    if (!listening) {
      document.addEventListener("visibilitychange", onVisibility);
      listening = true;
    }
  }

  function stop(): void {
    if (timer !== null) clearInterval(timer);
    timer = null;
    if (listening) document.removeEventListener("visibilitychange", onVisibility);
    listening = false;
  }

  async function setLevel(next: LogLevel): Promise<void> {
    level.value = next;
    await reload();
  }

  function setLive(on: boolean): void {
    live.value = on;
    if (on) void poll();
  }

  return { entries, level, query, live, lost, loaded, epoch, visible, start, stop, reload, poll, setLevel, setLive };
});

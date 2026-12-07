import { defineStore } from "pinia";
import { ref } from "vue";
import type { SystemReading, UpdateStatus } from "../api/types";
import { useSession } from "./session";

const POLL_MS = 5000;

/** The readings of the system, polled. Without an answer there is no reading at all: an old
 * value must never pass for the current one. */
export const useSystem = defineStore("system", () => {
  const session = useSession();
  const reading = ref<SystemReading | null>(null);
  const reachable = ref(true);
  const update = ref<UpdateStatus | null>(null);
  let timer: ReturnType<typeof setInterval> | null = null;
  let updateAsked = false;

  async function load(): Promise<void> {
    try {
      reading.value = await session.api.get<SystemReading>("/api/v1/system");
      reachable.value = true;
    } catch {
      reading.value = null;
      reachable.value = false;
    }
  }

  /** Once per page load, however many views ask: a failed request leaves everything as it is, just
   * without a notice or version (and lets the next view try again). */
  async function loadUpdate(): Promise<void> {
    if (updateAsked) return;
    updateAsked = true;
    try {
      update.value = await session.api.get<UpdateStatus>("/api/v1/system/update");
    } catch {
      update.value = null;
      updateAsked = false;
    }
  }

  function start(): void {
    if (timer !== null) return;
    void load();
    timer = setInterval(() => void load(), POLL_MS);
  }

  function stop(): void {
    if (timer !== null) clearInterval(timer);
    timer = null;
  }

  return { reading, reachable, update, load, loadUpdate, start, stop };
});

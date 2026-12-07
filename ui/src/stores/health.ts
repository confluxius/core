import { defineStore } from "pinia";
import { ref } from "vue";
import type { Health } from "../api/types";
import { useSession } from "./session";

const POLL_MS = 15000;

/** The overall state of the platform, polled; `connected` is false while it cannot be reached. */
export const useHealth = defineStore("health", () => {
  const session = useSession();
  const status = ref<Health["status"] | null>(null);
  const connected = ref(true);
  /** A change waits for a restart; kept while the platform cannot be asked. */
  const restartRequired = ref(false);
  /** A restart asked for in the bar is under way. */
  const restarting = ref(false);
  let timer: ReturnType<typeof setInterval> | null = null;

  async function poll(): Promise<void> {
    try {
      const health = await session.api.get<Health>("/api/v1/health");
      status.value = health.status;
      restartRequired.value = health.config_version?.restart_required === true;
      connected.value = true;
    } catch {
      connected.value = false;
    }
  }

  function start(): void {
    void poll();
    if (timer === null) timer = setInterval(() => void poll(), POLL_MS);
  }

  /** Ask at once, if the state is being watched at all. */
  function refresh(): void {
    if (timer !== null) void poll();
  }

  function stop(): void {
    if (timer !== null) clearInterval(timer);
    timer = null;
  }

  return { status, connected, restartRequired, restarting, poll, refresh, start, stop };
});

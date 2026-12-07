import { defineStore } from "pinia";
import { ref } from "vue";
import { ApiError } from "../api/client";
import type { AutomationItem, AutomationsDoc } from "../api/types";
import { useSession } from "./session";

const REFRESH_MS = 5000;

/** The rules and what they did last. Read only here: they are changed in the file or by the API. */
export const useAutomations = defineStore("automations", () => {
  const session = useSession();
  const items = ref<AutomationItem[]>([]);
  const fromYaml = ref(false);
  const revision = ref<number | null>(null);
  const loaded = ref(false);
  /** The last read failed: what is shown is from before. */
  const failed = ref(false);
  /** A change was refused because the rules had changed meanwhile. */
  const stale = ref(false);
  let timer: ReturnType<typeof setInterval> | null = null;

  async function load(): Promise<void> {
    try {
      const doc = await session.api.get<AutomationsDoc>("/api/v1/automations");
      items.value = doc.items;
      fromYaml.value = doc.from_yaml;
      revision.value = doc.revision;
      loaded.value = true;
      failed.value = false;
    } catch (caught) {
      if (!(caught instanceof ApiError)) throw caught;
      failed.value = true;
    }
  }

  function start(): void {
    if (timer !== null) return;
    void load();
    timer = setInterval(() => void load(), REFRESH_MS);
  }

  function stop(): void {
    if (timer !== null) clearInterval(timer);
    timer = null;
  }

  /** Switch one rule on or off with the revision that was read; then read again. */
  async function setEnabled(id: string, enabled: boolean): Promise<boolean> {
    stale.value = false;
    try {
      await session.api.send("PATCH", `/api/v1/automations/${encodeURIComponent(id)}`, {
        base_revision: revision.value,
        enabled,
      });
      await load();
      return true;
    } catch (caught) {
      if (!(caught instanceof ApiError)) throw caught;
      stale.value = caught.code === "stale_revision";
      await load();
      return false;
    }
  }

  return { items, fromYaml, revision, loaded, failed, stale, load, start, stop, setEnabled };
});

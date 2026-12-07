/** The export targets as the platform lists them, read again while a page shows them. */
import { defineStore } from "pinia";
import { ref } from "vue";
import { ApiError } from "../api/client";
import type { ExportsReply, ExportTarget, SetupPlugin } from "../api/types";
import { groupTitle, useDevices } from "./devices";
import { useSession } from "./session";

const POLL_MS = 5000;

export interface ExportDevice {
  uid: string;
  name: string;
  plugin: string;
  /** The heading of its group in the list of devices. */
  group: string;
}

/** The devices a target can get something of: those the list of devices shows. */
export function exportDevices(): ExportDevice[] {
  return useDevices().groups.flatMap((g) =>
    g.devices.map((d) => ({ uid: d.uid, name: d.name, plugin: g.plugin, group: groupTitle(g.plugin) })),
  );
}

export const useExports = defineStore("exports", () => {
  const session = useSession();
  const targets = ref<ExportTarget[]>([]);
  const revision = ref<number | null>(null);
  const loaded = ref(false);
  const failure = ref<ApiError | null>(null);
  const plugins = ref<SetupPlugin[]>([]);
  // counted per request: an answer to an earlier one must not undo a later one. The revision
  // says nothing about that, it need not only grow.
  let asked = 0;
  let held = 0;
  let timer: ReturnType<typeof setInterval> | null = null;

  /** false: it could not be read, what was there stays. */
  async function load(): Promise<boolean> {
    const mine = ++asked;
    let reply: ExportsReply;
    try {
      reply = await session.api.get<ExportsReply>("/api/v1/exports");
    } catch (caught) {
      if (!(caught instanceof ApiError)) throw caught;
      if (mine > held) failure.value = caught;
      return false;
    }
    if (mine < held) return true;
    held = mine;
    targets.value = reply.items;
    revision.value = reply.revision;
    loaded.value = true;
    failure.value = null;
    return true;
  }

  function startPolling(): void {
    if (timer !== null) return;
    void load();
    timer = setInterval(() => void load(), POLL_MS);
  }

  function stopPolling(): void {
    if (timer !== null) clearInterval(timer);
    timer = null;
  }

  /** The names and forms of the export plugins; without them a target shows its plugin id. */
  async function loadPlugins(): Promise<void> {
    try {
      plugins.value = (await session.api.get<{ items: SetupPlugin[] }>("/api/v1/setup/plugins?kind=export")).items;
    } catch (caught) {
      if (!(caught instanceof ApiError)) throw caught;
    }
  }

  const pluginName = (id: string): string => plugins.value.find((p) => p.id === id)?.name ?? id;

  return { targets, revision, loaded, failure, plugins, load, startPolling, stopPolling, loadPlugins, pluginName };
});

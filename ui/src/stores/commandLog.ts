import { defineStore } from "pinia";
import { computed, ref } from "vue";
import type { CommandRecord, CommandStep, OutputAction, OutputsReply } from "../api/types";
import { t } from "../text";
import { actionLabel, reasonText, stateText } from "./commandState";
import type { DeviceRecord, EntityRecord } from "./devices";
import { useSession } from "./session";

export const REFRESH_MS = 5000;
export const LIMIT = 100;

export interface CommandRow {
  id: number;
  time: string;
  device: string;
  output: string;
  action: string;
  result: string;
  reason: string;
  origin: string;
}

function two(n: number): string {
  return String(n).padStart(2, "0");
}

/** Local date and time with seconds. */
function clock(iso: string): string {
  const date = new Date(iso.replace(/(\.\d{3})\d+/, "$1"));
  if (Number.isNaN(date.getTime())) return iso;
  return (
    `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())} ` +
    `${two(date.getHours())}:${two(date.getMinutes())}:${two(date.getSeconds())}`
  );
}

/** The commands of the platform, newest last like the messages, refreshed while the log is open. */
export const useCommandLog = defineStore("commandLog", () => {
  const session = useSession();
  const records = ref<CommandRecord[]>([]);
  const devices = ref<DeviceRecord[]>([]);
  const entities = ref<EntityRecord[]>([]);
  const outputs = ref<OutputsReply["items"]>([]);
  const loaded = ref(false);
  const failed = ref(false);
  let timer: ReturnType<typeof setInterval> | null = null;
  let generation = 0;

  const rows = computed<CommandRow[]>(() =>
    // the platform sends the newest first
    [...records.value].reverse().map((r) => {
      const entity = entities.value.find((e) => e.entity_id === r.entity_id);
      const device = entity ? devices.value.find((d) => d.uid === entity.device_uid) : undefined;
      let output: (typeof outputs.value)[number] | undefined;
      let action: OutputAction | null = null;
      for (const o of outputs.value) {
        const value = o.values.find((v) => v.entity_id === r.entity_id);
        if (value) {
          output = o;
          action = value.action;
        }
      }
      return {
        id: r.id,
        time: clock(r.created_at),
        device: device?.name ?? "–",
        output: output ? output.settings.name || output.key : r.entity_id,
        action: actionLabel(action, r.setpoint),
        result: stateText(r.state),
        reason: reasonText(r.reason),
        origin: t(`command.origin.${r.origin}`),
      };
    }),
  );

  async function readLookups(): Promise<void> {
    const [d, e, o] = await Promise.all([
      session.api.get<{ items: DeviceRecord[] }>("/api/v1/devices"),
      session.api.get<{ items: EntityRecord[] }>("/api/v1/entities"),
      session.api.get<OutputsReply>("/api/v1/outputs"),
    ]);
    devices.value = d.items;
    entities.value = e.items;
    outputs.value = o.items;
  }

  async function refresh(mine: number): Promise<void> {
    try {
      const reply = await session.api.get<{ items: CommandRecord[] }>(`/api/v1/commands?limit=${LIMIT}`);
      if (mine !== generation) return;
      // an entity the lists do not know yet: read them again, once for this round
      if (reply.items.some((r) => !entities.value.some((e) => e.entity_id === r.entity_id))) {
        await readLookups().catch(() => undefined);
        if (mine !== generation) return;
      }
      records.value = reply.items;
      failed.value = false;
    } catch {
      if (mine !== generation) return;
      failed.value = true;
    }
    loaded.value = true;
  }

  function start(): void {
    stop();
    const mine = ++generation;
    void (async () => {
      await readLookups().catch(() => undefined);
      if (mine !== generation) return;
      await refresh(mine);
      if (mine !== generation) return;
      timer = setInterval(() => void refresh(mine), REFRESH_MS);
    })();
  }

  function stop(): void {
    generation += 1;
    if (timer !== null) clearInterval(timer);
    timer = null;
  }

  async function steps(id: number): Promise<CommandStep[]> {
    const reply = await session.api.get<{ items: CommandStep[] }>(`/api/v1/commands/${id}/events`);
    return reply.items;
  }

  return { rows, loaded, failed, start, stop, steps };
});

import { isRecord } from "../guards";
import { defineStore } from "pinia";
import { reactive, watch } from "vue";
import { ApiError } from "../api/client";
import type { CommandRecord, CommandStateName, CommandSubmission, OutputAction, OutputValue } from "../api/types";
import { FINAL, phaseOf, type Phase } from "./commandState";
import { useDevices } from "./devices";
import { useSession } from "./session";

export const POLL_MS = 1000;

/** Reasons after which the lists of outputs may be out of date: read them again. */
const STALE_OUTPUTS = new Set(["control_off", "output_not_released", "device_unavailable"]);

export interface Tracked {
  /** Opaque id of the output (`outputId` of the output view). */
  output: string;
  entityId: string;
  action: OutputAction | null;
  button: boolean;
  /** null: refused before it got an id, or the answer was lost. */
  id: number | null;
  phase: Phase | "lost";
  reason: string | null;
  retryAfter: number | null;
  /** A lost command stays a lock until the user says he understood. */
  acknowledged: boolean;
}

/**
 * Sends a command exactly once and follows it by asking once a second until it has ended. The
 * store never sends a second time on its own, not after an error and not after a lost answer.
 */
/** When a refused command may be sent again, as far as the platform says. */
function retryAfterOf(body: Record<string, unknown>): number | null {
  const command = isRecord(body.command) ? body.command : {};
  return typeof command.retry_after === "number" ? command.retry_after : null;
}

export const useCommands = defineStore("commands", () => {
  const session = useSession();
  const entries = reactive<Record<string, Tracked[]>>({});
  let timers = new Set<ReturnType<typeof setTimeout>>();
  let generation = 0;

  function latest(output: string): Tracked | undefined {
    return entries[output]?.[entries[output].length - 1];
  }

  /** A command of the output is open, or one was lost and the user has not yet acknowledged it. */
  function locked(output: string): boolean {
    return (entries[output] ?? []).some((e) => e.phase === "open" || (e.phase === "lost" && !e.acknowledged));
  }

  function acknowledge(output: string): void {
    for (const e of entries[output] ?? []) if (e.phase === "lost") e.acknowledged = true;
  }

  function reset(): void {
    generation += 1;
    timers.forEach(clearTimeout);
    timers = new Set();
    for (const key of Object.keys(entries)) delete entries[key];
  }

  function apply(entry: Tracked, state: CommandStateName, reason: string | null, retryAfter: number | null): void {
    entry.phase = phaseOf(state);
    entry.reason = reason;
    entry.retryAfter = retryAfter;
  }

  function finished(entry: Tracked): void {
    if (entry.phase === "failed" && entry.reason !== null && STALE_OUTPUTS.has(entry.reason)) {
      void useDevices()
        .loadAll()
        .catch(() => undefined);
    }
  }

  function schedule(entry: Tracked, id: number): void {
    const mine = generation;
    const handle = setTimeout(() => {
      timers.delete(handle);
      if (mine === generation) void poll(entry, id, mine);
    }, POLL_MS);
    timers.add(handle);
  }

  async function poll(entry: Tracked, id: number, mine: number): Promise<void> {
    if (!session.token) return;
    try {
      const record = await session.api.get<CommandRecord>(`/api/v1/commands/${id}`);
      if (mine !== generation) return;
      apply(entry, record.state, record.reason, null);
      if (FINAL.has(record.state)) {
        finished(entry);
        return;
      }
    } catch (error) {
      if (mine !== generation) return;
      if (error instanceof ApiError && error.status === 404) {
        entry.phase = "lost";
        return;
      }
      // a failing poll changes nothing: it is still being carried out, the next round asks again
    }
    if (session.token) schedule(entry, id);
  }

  async function send(output: string, value: OutputValue, setpoint: string, button: boolean): Promise<void> {
    const entry = reactive<Tracked>({
      output,
      entityId: value.entity_id,
      action: value.action,
      button,
      id: null,
      phase: "open",
      reason: null,
      retryAfter: null,
      acknowledged: false,
    });
    const list = entries[output] ?? [];
    entries[output] = list;
    list.push(entry);
    const mine = generation;
    try {
      const answer = await session.api.send<CommandSubmission>("POST", "/api/v1/commands", {
        entity_id: value.entity_id,
        setpoint,
      });
      if (mine !== generation) return;
      entry.id = answer.duplicate_of ?? answer.id;
      if (FINAL.has(answer.state)) {
        apply(entry, answer.state, answer.reason, answer.retry_after);
        finished(entry);
      } else {
        schedule(entry, entry.id);
      }
    } catch (error) {
      if (mine !== generation) return;
      if (error instanceof ApiError && !(error.status === 0 || (error.status >= 500 && error.code !== "commands_unavailable"))) {
        entry.phase = "failed";
        entry.reason = error.code;
        entry.retryAfter = retryAfterOf(error.body);
        finished(entry);
      } else {
        entry.phase = "lost";
      }
    }
  }

  watch(
    () => session.token,
    (token) => {
      if (token === null) reset();
    },
    { flush: "sync" },
  );

  return { send, latest, locked, acknowledge, reset };
});

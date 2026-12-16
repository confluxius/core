/** What a target says that sends from the history: how it is doing and how far behind it is.
 * Only what can be known is claimed. */
import type { Delivery, Tone } from "../api/types";

/** A map and no object: a state like "toString" is no known one. */
const TONES: ReadonlyMap<string, Tone> = new Map<string, Tone>([
  ["starting", "idle"],
  ["ok", "ok"],
  ["rejected", "warn"],
  ["history_off", "warn"],
  ["unreachable", "bad"],
  ["login_refused", "bad"],
  ["unknown_target", "bad"],
  ["too_large", "bad"],
  ["all_refused", "bad"],
  ["resource_credentials", "bad"],
  ["unknown", "warn"],
]);

/** The state as a name the texts know. */
export function deliveryState(state: string | null): string {
  if (state === null) return "none";
  return TONES.has(state) ? state : "unknown";
}

export function deliveryStatus(delivery: Delivery): { key: string; tone: Tone } {
  const state = deliveryState(delivery.state);
  return { key: `exports.delivery.status.${state}`, tone: TONES.get(state) ?? "idle" };
}

/** Under this age it counts as up to date: rows wait some 30 s to be saved, and the age the
 * platform names can be up to a minute too high. */
const CURRENT_SECONDS = 120;

/** null: nothing can be said, or there is nothing to say. */
export function backlogOf(delivery: Delivery): { key: string; params: Record<string, number> } | null {
  const { state, backlog_age_seconds: age } = delivery;
  if (state === null || state === "history_off") return null;
  const noCount: Record<string, number> = {};
  const said = (name: string, count?: number) => ({
    key: `exports.delivery.backlog.${name}`,
    params: count === undefined ? noCount : { count },
  });
  if (age === null || age < CURRENT_SECONDS) {
    // only where the server last answered to values does a small age mean that all is there
    return state === "ok" || state === "rejected" ? said("current") : null;
  }
  if (age < 3600) return said("minutes", Math.floor(age / 60));
  if (age < 7200) return said("hour");
  if (age < 172800) return said("hours", Math.floor(age / 3600));
  return said("days", Math.floor(age / 86400));
}

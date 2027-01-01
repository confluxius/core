import type { StoredPoint } from "./api/types";
import type { EntityRecord } from "./stores/devices";
import { isButton } from "./stores/display";

/** How the course of a value is shown; `plain`: a number without a unit. */
export type ReadingKind = "number" | "counter" | "plain" | "flag" | "text";
/** Whether a value can join the chosen ones; `alone`: one of them is only shown by itself. */
export type Fit = "ok" | "full" | "alone" | "different";

export const MAX_READINGS = 8;
const TEXT_TYPES = new Set(["select", "text"]);
const ON_CHANGE = new Set(["energy", "other"]);
const SINGLE = new Set<ReadingKind>(["plain", "text"]);

/** Stored when it changes and else once an hour, not at every reading (history_policy.py). */
export function storedOnChange(entity: EntityRecord): boolean {
  return entity.unit === null || ON_CHANGE.has(entity.measurement_class ?? "");
}

/** Words for its numbers: a code, not a number. */
function hasCodes(entity: EntityRecord): boolean {
  return Object.keys(entity.value_texts ?? {}).some((code) => code.trim() !== "" && Number.isFinite(Number(code)));
}

export function kindOf(entity: EntityRecord): ReadingKind {
  if (entity.entity_type === "switch") return "flag";
  if (TEXT_TYPES.has(entity.entity_type ?? "")) return "text";
  if (entity.unit === null) return hasCodes(entity) ? "text" : "plain";
  return (entity.value_behavior ?? "measurement") === "measurement" ? "number" : "counter";
}

/** Whether the platform keeps hours and days of a value; all others are gone after some days. */
export function hasStatistics(kind: ReadingKind): boolean {
  return kind === "number" || kind === "counter";
}

/** What a value without a unit is, once its stored values are known. */
export function kindFound(kind: ReadingKind, points: StoredPoint[]): ReadingKind {
  if (kind !== "plain") return kind;
  if (points.some((p) => p.value_type === "text")) return "text";
  return points.some((p) => p.value_type === "bool") ? "flag" : "plain";
}

export function fits(chosen: EntityRecord[], other: EntityRecord): Fit {
  const [first] = chosen;
  if (first === undefined) return "ok";
  if (SINGLE.has(kindOf(first)) || SINGLE.has(kindOf(other))) return "alone";
  const same = first.device_uid === other.device_uid && first.unit === other.unit && kindOf(first) === kindOf(other);
  if (!same) return "different";
  return chosen.length >= MAX_READINGS ? "full" : "ok";
}

/** A value the platform keeps a course of. */
export function isReading(entity: EntityRecord): boolean {
  return entity.orphaned !== true && !isButton(entity);
}

/** The value a device is shown with at first. */
export function firstReading(own: EntityRecord[]): EntityRecord | null {
  const found = own.filter(isReading);
  return found.find((e) => e.unit !== null) ?? found[0] ?? null;
}

/** The colour of each chosen value, 1 to 8: its place among the values of the device it can stand
 * beside, so that it keeps its colour when another one is taken away. */
export function colourSlots(chosen: string[], together: string[]): number[] {
  const taken = new Set<number>();
  return chosen.map((id) => {
    let slot = Math.max(together.indexOf(id), 0) % MAX_READINGS;
    while (taken.has(slot)) slot = (slot + 1) % MAX_READINGS;
    taken.add(slot);
    return slot + 1;
  });
}

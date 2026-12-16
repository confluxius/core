/** What an export target gets: the rules every page that shows or changes it goes by. A draft
 * lies over what is stored and counts only where it differs, so that reading again never
 * overwrites an input and a save that arrived leaves the draft by itself. */
import type { Choice, ExportSelection, ExportTarget, TargetChange, Tone } from "../api/types";
import { hasPoint } from "../components/hasPoint";
import { pointText } from "../components/pointText";
import type { EntityRecord } from "./devices";
import { isButton } from "./display";
import { deliveryStatus } from "./exportDelivery";

export interface Draft {
  newDevices?: boolean;
  devices: Record<string, Choice>;
}

export const emptyDraft = (): Draft => ({ devices: {} });

/** What a target gets of a device as stored: without a block everything, without an entry what
 * the switch says. */
export function storedChoice(selection: ExportSelection | null, uid: string): Choice {
  if (selection === null) return "all";
  return selection.devices?.[uid] ?? (selection.new_devices ? "all" : "none");
}

function asText(choice: Choice): string {
  if (typeof choice === "string") return choice;
  if (choice.length === 0) return "none";
  return JSON.stringify([...choice].sort((a, b) => a.localeCompare(b)));
}

export function sameChoice(a: Choice, b: Choice): boolean {
  return asText(a) === asText(b);
}

/** A device without an entry keeps what it had when the switch moves: the platform writes that
 * down, so the switch of the draft plays no part here. */
export function shownChoice(selection: ExportSelection | null, draft: Draft, uid: string): Choice {
  return draft.devices[uid] ?? storedChoice(selection, uid);
}

export function changeOf(selection: ExportSelection | null, draft: Draft): TargetChange | null {
  const change: TargetChange = {};
  if (draft.newDevices !== undefined && draft.newDevices !== (selection?.new_devices ?? true)) {
    change.new_devices = draft.newDevices;
  }
  const devices = Object.entries(draft.devices).filter(
    ([uid, choice]) => !sameChoice(choice, storedChoice(selection, uid)),
  );
  if (devices.length > 0) change.devices = Object.fromEntries(devices);
  return Object.keys(change).length > 0 ? change : null;
}

/** The draft once the stored selection was read again. What arrived leaves it. What said the
 * same as the old stored value was no change (an empty list of ticks over "nothing"): it stays
 * while nothing moves, and goes once the stored value moves, or it would undo what somebody
 * else saved. */
export function settleDraft(draft: Draft, before: ExportSelection | null, after: ExportSelection | null): Draft {
  const open = <T>(pick: T, was: T, is: T, same: (a: T, b: T) => boolean) =>
    same(was, is) || (!same(pick, is) && !same(pick, was));
  const settled: Draft = {
    devices: Object.fromEntries(
      Object.entries(draft.devices).filter(([uid, pick]) =>
        open(pick, storedChoice(before, uid), storedChoice(after, uid), sameChoice),
      ),
    ),
  };
  const switchOf = (selection: ExportSelection | null) => selection?.new_devices ?? true;
  if (
    draft.newDevices !== undefined &&
    open(draft.newDevices, switchOf(before), switchOf(after), (a, b) => a === b)
  ) {
    settled.newDevices = draft.newDevices;
  }
  return settled;
}

/** The picks of one device per target, once the targets were read again. */
export function settlePicks(
  picks: Record<string, Choice>,
  uid: string,
  before: ExportTarget[],
  after: ExportTarget[],
): Record<string, Choice> {
  return Object.fromEntries(
    Object.entries(picks).flatMap(([id, pick]) => {
      const was = before.find((x) => x.id === id);
      const is = after.find((x) => x.id === id);
      if (!was || !is) return [];
      const settled = settleDraft({ devices: { [uid]: pick } }, was.selection, is.selection).devices[uid];
      return settled === undefined ? [] : [[id, settled] as const];
    }),
  );
}

/** Whether every choice of a change stands at its target. */
export function holdsChange(
  targets: ExportTarget[],
  change: Record<string, { devices: Record<string, Choice> }>,
): boolean {
  return Object.entries(change).every(([id, { devices }]) => {
    const target = targets.find((x) => x.id === id);
    return (
      target !== undefined &&
      Object.entries(devices).every(([uid, choice]) => sameChoice(storedChoice(target.selection, uid), choice))
    );
  });
}

export function sends(choice: Choice): boolean {
  return choice === "all" || (Array.isArray(choice) && choice.length > 0);
}

/** The values of a device to tick, and every chosen one it does not have right now: what is
 * stored stays visible until somebody unticks it. */
export function pointRows(
  own: EntityRecord[],
  choice: Choice,
  before?: Choice,
): { point: string; label: string; present: boolean }[] {
  const rows = own
    .filter(hasPoint)
    .filter((e) => !e.orphaned && !isButton(e))
    .map((e) => ({
      point: e.point,
      label: e.name || e.name_text || pointText(own, e.point),
      present: true,
    }));
  const named = [choice, before].flatMap((x) => (Array.isArray(x) ? x : []));
  for (const point of new Set(named)) {
    if (!rows.some((r) => r.point === point)) rows.push({ point, label: point, present: false });
  }
  return rows;
}

/** The `changes.exports` of a device, or the `targets` of a change of the selection: only what
 * differs, only targets that can be changed here, and never their switch. */
export function deviceChange(
  targets: ExportTarget[],
  uid: string,
  picks: Record<string, Choice>,
): Record<string, { devices: Record<string, Choice> }> | null {
  const changed = targets.flatMap((target) => {
    const pick = picks[target.id];
    if (!target.editable || pick === undefined) return [];
    if (sameChoice(pick, storedChoice(target.selection, uid))) return [];
    return [[target.id, { devices: { [uid]: pick } }] as const];
  });
  return changed.length > 0 ? Object.fromEntries(changed) : null;
}

const FAILED = new Set(["failed", "rejected", "config_invalid", "retrying"]);

/** "running" alone does not mean that anything arrives: only the broker connection says that,
 * or, of a target that sends from the history, what it says itself. */
export function statusOf(target: ExportTarget): { key: string; tone: Tone } {
  // not `!== null`: an entry without the key is a target at a broker
  const delivery = target.delivery ?? null;
  if (target.state === "running") {
    if (delivery !== null) return deliveryStatus(delivery);
    return target.connection?.connected
      ? { key: "exports.status.connected", tone: "ok" }
      : { key: "exports.status.disconnected", tone: "bad" };
  }
  if (FAILED.has(target.state ?? "")) return { key: "exports.status.failed", tone: "bad" };
  const off = target.state === null || target.state === "stopped";
  if (!off) return { key: "exports.status.starting", tone: "warn" };
  // one that waits for the restart is no trouble
  return { key: "exports.status.off", tone: delivery === null ? "warn" : "idle" };
}

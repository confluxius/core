import type { Attached, OutputItem, OutputKind, OutputSettings } from "../api/types";

/** The release of one output as the edit dialog holds it while it is open. */
export interface OutputDraft {
  deviceKey: string;
  key: string;
  kind: OutputKind | null;
  choices: Attached[];
  allowed: boolean;
  attached: Attached | null;
  confirm: boolean;
  name: string;
  withdrawn: boolean;
  editable: boolean;
}

export function draftOf(item: OutputItem): OutputDraft {
  return {
    deviceKey: item.device_key,
    key: item.key,
    kind: item.kind,
    choices: item.attached_choices,
    allowed: item.settings.allowed,
    attached: item.settings.attached,
    confirm: item.settings.confirm,
    name: item.settings.name,
    withdrawn: item.withdrawn,
    editable: item.editable,
  };
}

/** The dialog lists switches, lights and rollers, and outputs the platform does not know. */
export function shownInSettings(item: OutputItem): boolean {
  return item.kind === null || item.kind === "switch" || item.kind === "light" || item.kind === "roller";
}

/** A door or gate asks first by default; nothing else does. */
export function confirmDefault(attached: Attached | null): boolean {
  return attached === "door";
}

export function withAttached(d: OutputDraft, attached: Attached | null): OutputDraft {
  return {
    ...d,
    attached,
    confirm: confirmDefault(attached),
    allowed: attached === null ? false : d.allowed,
  };
}

function same(a: OutputDraft, b: OutputDraft): boolean {
  return (
    a.allowed === b.allowed &&
    a.attached === b.attached &&
    a.confirm === b.confirm &&
    a.name.trim() === b.name.trim()
  );
}

/**
 * What to send for the outputs that changed: all four fields of each, because an entry replaces
 * the stored setting as a whole. Null when nothing changed.
 */
export function outputsChange(
  before: OutputDraft[],
  now: OutputDraft[],
): Record<string, Record<string, OutputSettings>> | null {
  const result: Record<string, Record<string, OutputSettings>> = {};
  for (const draft of now) {
    const old = before.find((b) => b.deviceKey === draft.deviceKey && b.key === draft.key);
    if (old && same(old, draft)) continue;
    (result[draft.deviceKey] ??= {})[draft.key] = {
      allowed: draft.allowed,
      attached: draft.attached,
      confirm: draft.confirm,
      name: draft.name.trim(),
    };
  }
  return Object.keys(result).length > 0 ? result : null;
}

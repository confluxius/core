import type { Attached, OutputItem, OutputKind, OutputSettings } from "../api/types";
import type { EntityRecord } from "./devices";
import { valueNameOf } from "./outputView";

/** The release of one output as the edit dialog holds it while it is open. */
export interface OutputDraft {
  deviceKey: string;
  key: string;
  /** The heading: the name the device gives the output (`Leistungsgrenze`), else its key. */
  title: string;
  kind: OutputKind | null;
  choices: Attached[];
  allowed: boolean;
  attached: Attached | null;
  confirm: boolean;
  name: string;
  withdrawn: boolean;
  editable: boolean;
}

/** The one thing that can be attached, when there is no other (a value the device keeps). */
function onlyChoice(choices: Attached[]): Attached | null {
  return choices.length === 1 ? (choices[0] ?? null) : null;
}

export function draftOf(item: OutputItem, entities: EntityRecord[] = []): OutputDraft {
  return {
    deviceKey: item.device_key,
    key: item.key,
    title: valueNameOf(item, entities),
    kind: item.kind,
    choices: item.attached_choices,
    allowed: item.settings.allowed,
    attached: item.settings.attached ?? onlyChoice(item.attached_choices),
    confirm: item.settings.confirm,
    name: item.settings.name,
    withdrawn: item.withdrawn,
    editable: item.editable,
  };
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
    const ofDevice = result[draft.deviceKey] ?? {};
    result[draft.deviceKey] = ofDevice;
    ofDevice[draft.key] = {
      allowed: draft.allowed,
      attached: draft.attached,
      confirm: draft.confirm,
      name: draft.name.trim(),
    };
  }
  return Object.keys(result).length > 0 ? result : null;
}

/** What a computed value can read: every number of the platform and the other values of the
 * edited device, saved or not. */
import { asText } from "../asText";
import { ownUid, type ValueDraft } from "./computedDraft";
import type { DeviceRecord, EntityRecord, StateRecord } from "./devices";

export interface SourceOption {
  uid: string;
  device: string;
  name: string;
  /** The current number, null while there is none. */
  value: string | null;
  unit: string;
  own: boolean;
}

const NUMERIC_TYPES = new Set(["sensor", "number"]);
const NOT_NUMBERS = new Set(["bool", "text"]);

function current(state: StateRecord | undefined): string | null {
  return state?.quality === "valid" && state.value !== null && state.value !== undefined
    ? asText(state.value)
    : null;
}

export function sourceOptions(
  devices: DeviceRecord[],
  entities: EntityRecord[],
  states: Record<string, StateRecord>,
  draft: ValueDraft[],
  instance: string,
  self: string,
  ownLabel: string,
): SourceOption[] {
  const own = draft
    .filter((value) => value.key !== self)
    .map((value) => ({
      uid: ownUid(instance, value.key),
      device: ownLabel,
      name: value.name,
      value: current(states[ownUid(instance, value.key)]),
      unit: value.unit,
      own: true,
    }));
  const names = new Map(devices.map((d) => [d.uid, d.name ?? d.device_key]));
  // the saved values of this device are offered as the draft has them
  const prefix = ownUid(instance, "");
  const others = entities.flatMap((e) => {
    const device = names.get(e.device_uid);
    const state = states[e.uid];
    if (
      device === undefined ||
      e.uid.startsWith(prefix) ||
      e.orphaned ||
      e.enabled === false ||
      !NUMERIC_TYPES.has(e.entity_type ?? "") ||
      // a sleeping device has no value: only what was seen to be no number is left out
      NOT_NUMBERS.has(state?.value_type ?? "")
    ) {
      return [];
    }
    const name = e.name || e.name_text || e.point || e.entity_id;
    return [{ uid: e.uid, device, name, value: current(state), unit: e.unit ?? "", own: false }];
  });
  return [...own, ...others];
}

export function matches(option: SourceOption, query: string): boolean {
  const text = `${option.device} ${option.name}`.toLowerCase();
  return query
    .toLowerCase()
    .split(/\s+/)
    .every((word) => text.includes(word));
}

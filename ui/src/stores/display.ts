import type { DeviceRecord, EntityRecord, StateRecord } from "./devices";

export type Translate = (key: string, params?: Record<string, unknown>) => string;

export interface DisplayValue {
  key: string;
  name: string;
  /** The value as a raw string (or the translated word for on/off and movement); the view formats numbers. */
  text: string;
  unit: string;
  state: "ok" | "stale";
  /** A computed result with a part replaced or left out (flag `substituted`). */
  incomplete: boolean;
  kind: "onoff" | "power" | "percent" | "movement" | "number" | "text";
}

const POWER_UNITS = ["W", "kW"];
const ENERGY_UNITS = ["Wh", "kWh", "MWh"];
const MOVEMENT_KEYS = ["roller_state", "cover_state"];
// Gen 1 (roller_state) reports the movement, Gen 2 (cover_state) also the end positions.
const MOVEMENT_TEXT_KEY: Record<string, Record<string, string>> = {
  roller_state: { stop: "stopped", open: "opening", close: "closing" },
  cover_state: {
    open: "open",
    closed: "closed",
    opening: "opening",
    closing: "closing",
    stopped: "stopped",
    calibrating: "calibrating",
  },
};

/** A meter reading is shown in kWh; a device that counts in Wh is converted. */
export function reading(value: string, unit: string): { value: string; unit: string } {
  if (unit !== "Wh") return { value, unit };
  const kwh = Number(value) / 1000;
  return Number.isFinite(kwh) ? { value: String(kwh), unit: "kWh" } : { value, unit };
}

/** The API sends `shelly.point.roller_state`; only the last segment names the point. */
function pointName(nameKey: string): string {
  return nameKey.slice(nameKey.lastIndexOf(".") + 1);
}

function movementText(point: string, code: string, t: Translate): string {
  const key = MOVEMENT_TEXT_KEY[point]?.[code];
  return key ? t(`devices.value.movement.${key}`) : code;
}

function entityName(e: EntityRecord): string {
  return e.name_text ?? e.point ?? e.entity_id;
}

function build(e: EntityRecord, s: StateRecord, t: Translate): DisplayValue {
  const unit = e.unit ?? "";
  const stale = s.quality !== "valid";
  const base = {
    key: e.point ?? e.entity_id,
    name: entityName(e),
    state: stale ? ("stale" as const) : ("ok" as const),
    incomplete: s.flags?.includes("substituted") === true,
  };
  const nameKey = pointName(e.name_key ?? "");
  if (e.entity_type === "switch" || typeof s.value === "boolean") {
    const on = s.value === true || s.value === "on" || s.value === "true" || s.value === 1;
    return { ...base, text: t(on ? "devices.value.on" : "devices.value.off"), unit: "", kind: "onoff" };
  }
  if (MOVEMENT_KEYS.includes(nameKey)) {
    return { ...base, text: movementText(nameKey, String(s.value), t), unit: "", kind: "movement" };
  }
  if (unit === "%" && nameKey.endsWith("position")) {
    return { ...base, text: String(s.value), unit, kind: "percent" };
  }
  if (POWER_UNITS.includes(unit)) return { ...base, text: String(s.value), unit, kind: "power" };
  const numeric = typeof s.value === "number" || (typeof s.value === "string" && s.value !== "" && Number.isFinite(Number(s.value)));
  return { ...base, text: String(s.value), unit, kind: numeric ? "number" : "text" };
}

export interface ListedValue {
  uid: string;
  name: string;
  entityId: string;
  /** null: there is no valid value now. */
  value: DisplayValue | null;
}

/** A button is something to press, not a measured value: it has no state and is listed nowhere. */
export function isButton(e: EntityRecord): boolean {
  return e.entity_type === "button";
}

/** Every value of a device, with its id; a value the device no longer has is left out. */
export function listValues(own: EntityRecord[], states: Record<string, StateRecord>, t: Translate): ListedValue[] {
  return own
    .filter((e) => !e.orphaned && !isButton(e))
    .map((e) => {
      const s = states[e.uid];
      const valid = s !== undefined && s.quality === "valid" && s.value !== null && s.value !== undefined;
      return {
        uid: e.uid,
        name: e.name || e.name_text || e.point || e.entity_id,
        entityId: e.entity_id,
        value: valid ? build(e, s, t) : null,
      };
    });
}

function sumPower(own: EntityRecord[], states: Record<string, StateRecord>, t: Translate): DisplayValue | null {
  // every power entity of the device counts (kW is converted to W); one without a valid value voids the sum
  const power = own.filter((e) => POWER_UNITS.includes(e.unit ?? ""));
  if (power.length < 2) return null;
  let total = 0;
  for (const e of power) {
    const s = states[e.uid];
    if (!s || s.value === null || s.value === undefined || s.quality !== "valid") return null;
    const n = Number(s.value);
    if (!Number.isFinite(n)) return null;
    total += e.unit === "kW" ? n * 1000 : n;
  }
  return {
    key: "sum:power",
    name: t("devices.value.sum"),
    text: String(Math.round(total * 1000) / 1000),
    unit: "W",
    state: "ok",
    incomplete: power.some((e) => states[e.uid]?.flags?.includes("substituted") === true),
    kind: "power",
  };
}

/** The basic rule: the first power, otherwise the first meter reading (as `mainValue` always did). */
function basicValue(own: EntityRecord[], states: Record<string, StateRecord>, t: Translate): DisplayValue | null {
  const power = own.find((e) => POWER_UNITS.includes(e.unit ?? "") && states[e.uid]);
  const powerState = power ? states[power.uid] : undefined;
  if (power && powerState && powerState.value !== null) return build(power, powerState, t);
  const energy = own.find((e) => ENERGY_UNITS.includes(e.unit ?? "") && states[e.uid]);
  const energyState = energy ? states[energy.uid] : undefined;
  if (energy && energyState && energyState.value !== null) {
    const shown = reading(String(energyState.value), energy.unit ?? "");
    return { ...build(energy, energyState, t), text: shown.value, unit: shown.unit, kind: "number" };
  }
  return null;
}

/** The values a device row shows, in the order of the display of the device. */
export function buildValues(
  device: DeviceRecord,
  entities: EntityRecord[],
  states: Record<string, StateRecord>,
  t: Translate,
): DisplayValue[] {
  const own = entities.filter((e) => e.device_uid === device.uid && !e.orphaned);
  if (device.display == null) {
    const one = basicValue(own, states, t);
    return one ? [one] : [];
  }
  const values: DisplayValue[] = [];
  for (const token of device.display.points) {
    if (token === "sum:power") {
      const sum = sumPower(own, states, t);
      if (sum) values.push(sum);
      continue;
    }
    const entity = own.find((e) => e.point === token);
    const state = entity ? states[entity.uid] : undefined;
    if (!entity || !state || state.value === null || state.value === undefined) continue;
    values.push(build(entity, state, t));
  }
  return values;
}

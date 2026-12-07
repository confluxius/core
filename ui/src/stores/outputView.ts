import type { OutputAction, OutputItem, OutputKind, Role } from "../api/types";
import { t } from "../text";
import { actionLabel } from "./commandState";
import type { DeviceView, EntityRecord, StateRecord } from "./devices";

/** The id of an output in the browser: instance, device key and output key. */
export function outputId(o: Pick<OutputItem, "instance" | "device_key" | "key">): string {
  return `${o.instance}/${o.device_key}/${o.key}`;
}

const OPERABLE: OutputKind[] = ["switch", "light", "roller"];

/** The release, as far as the interface can tell: allowed, a known kind, a fitting choice. */
export function isReleased(o: OutputItem): boolean {
  return (
    o.settings.allowed &&
    o.kind !== null &&
    OPERABLE.includes(o.kind) &&
    o.settings.attached !== null &&
    o.attached_choices.includes(o.settings.attached) &&
    o.blocked !== "output_not_released"
  );
}

export interface ControlButton {
  action: OutputAction;
  entityId: string;
  setpoint: "0" | "1";
  label: string;
  stop: boolean;
}

export interface ControlSlider {
  action: "level" | "position";
  entityId: string;
  min: number;
  max: number;
  value: number | null;
}

export interface OutputPanel {
  id: string;
  name: string;
  kind: OutputKind;
  mode: "controls" | "control_off";
  /** "Aus", "Ein", "Relais: Aus", "40 %", or "" without a valid state. */
  stateText: string;
  buttons: ControlButton[];
  slider: ControlSlider | null;
  /** Why everything except Stopp is locked (device unreachable, values stale), else null. */
  locked: string | null;
  confirm: boolean;
}

export interface PanelContext {
  role: Role | null;
  controlActive: boolean;
  device: DeviceView;
  entities: EntityRecord[];
  states: Record<string, StateRecord>;
}

function isOn(value: unknown): boolean | null {
  if (value === true || value === "on" || value === "true" || value === 1 || value === "1") return true;
  if (value === false || value === "off" || value === "false" || value === 0 || value === "0") return false;
  return null;
}

/** What an operator may do with each released output, decided in one place. */
export function panelsOf(items: OutputItem[], ctx: PanelContext): OutputPanel[] {
  if (ctx.role !== "operator") return [];
  const panels: OutputPanel[] = [];
  for (const o of items) {
    if (!isReleased(o)) continue;
    panels.push(panelOf(o, ctx));
  }
  return panels;
}

function panelOf(o: OutputItem, ctx: PanelContext): OutputPanel {
  const entityOf = (id: string) => ctx.entities.find((e) => e.entity_id === id);
  const stateOf = (id: string): StateRecord | undefined => {
    const e = entityOf(id);
    return e ? ctx.states[e.uid] : undefined;
  };
  const valid = (id: string): StateRecord | undefined => {
    const s = stateOf(id);
    return s !== undefined && s.quality === "valid" && s.value !== null && s.value !== undefined ? s : undefined;
  };
  const valueOf = (action: OutputAction) => o.values.find((v) => v.action === action);
  const stateValue = o.values.find((v) => v.action === "state");
  const nameFrom = o.values.map((v) => entityOf(v.entity_id)?.name_text).find((x) => x);
  const base = {
    id: outputId(o),
    name: o.settings.name || nameFrom || o.key,
    kind: o.kind as OutputKind,
    confirm: o.settings.confirm,
  };
  if (!ctx.controlActive || o.blocked === "control_off") {
    return { ...base, mode: "control_off", stateText: "", buttons: [], slider: null, locked: null };
  }

  const door = o.settings.attached === "door";
  const on = stateValue ? isOn(valid(stateValue.entity_id)?.value) : null;
  const buttons: ControlButton[] = [];
  let slider: ControlSlider | null = null;
  let stateText = "";
  const add = (action: OutputAction, setpoint: "0" | "1", entityId: string) =>
    buttons.push({ action, entityId, setpoint, label: actionLabel(action, setpoint), stop: action === "stop" });
  const word = (value: boolean) => t(value ? "command.action.state_on" : "command.action.state_off");

  const stateEntity = valueOf("state")?.entity_id;
  if (o.kind === "switch" || o.kind === "light") {
    if (on !== null) stateText = o.kind === "switch" && door ? t("outputs.relay_state", { state: word(on) }) : word(on);
    if (o.kind === "switch" && door) {
      const pulse = valueOf("pulse");
      if (pulse) add("pulse", "1", pulse.entity_id);
      if (stateEntity && on === true) add("state", "0", stateEntity);
    } else if (stateEntity) {
      // a door on a light never offers "on": the platform refuses it
      const canOn = !(o.kind === "light" && door);
      if (canOn && on !== true) add("state", "1", stateEntity);
      if (on !== false) add("state", "0", stateEntity);
    }
    const level = valueOf("level");
    if (o.kind === "light" && level) {
      const raw = Number(valid(level.entity_id)?.value);
      slider = {
        action: "level",
        entityId: level.entity_id,
        min: 1,
        max: 100,
        value: Number.isFinite(raw) && valid(level.entity_id) ? raw : null,
      };
    }
  } else {
    for (const action of ["up", "stop", "down"] as const) {
      const v = valueOf(action);
      if (v) add(action, "1", v.entity_id);
    }
    const position = valueOf("position");
    if (position) {
      const reading = valid(position.entity_id);
      const raw = Number(reading?.value);
      const value = reading && Number.isFinite(raw) ? raw : null;
      slider = { action: "position", entityId: position.entity_id, min: 0, max: 100, value };
      if (value !== null) stateText = `${value} %`;
    }
  }

  let locked: string | null = null;
  if (o.blocked === "device_unavailable" || ctx.device.status === "problem") {
    locked = t("outputs.locked.unreachable");
  } else {
    const watched = o.values.filter((v) => v.action === "state" || v.action === "level" || v.action === "position");
    if (watched.some((v) => stateOf(v.entity_id) !== undefined && valid(v.entity_id) === undefined)) {
      locked = t("outputs.locked.stale");
    }
  }
  return { ...base, mode: "controls", stateText, buttons, slider, locked };
}

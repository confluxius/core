import type { OutputAction, OutputItem, OutputKind, OutputLimits, OutputValue, Role } from "../api/types";
import { t } from "../text";
import { actionLabel } from "./commandState";
import { textOf } from "./display";
import type { DeviceView, EntityRecord, StateRecord } from "./devices";

/** The id of an output in the browser: instance, device key and output key. */
export function outputId(o: Pick<OutputItem, "instance" | "device_key" | "key">): string {
  return `${o.instance}/${o.device_key}/${o.key}`;
}

const OPERABLE: Set<OutputKind> = new Set(["switch", "light", "roller", "value"]);

/** The release, as far as the interface can tell: allowed, a known kind, a fitting choice. */
export function isReleased(o: OutputItem): boolean {
  return (
    o.settings.allowed &&
    o.kind !== null &&
    OPERABLE.has(o.kind) &&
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

/** A value of an output that is set or chosen, not switched. */
export interface ValueControl {
  entityId: string;
  kind: "choice" | "number";
  options: { value: string; label: string }[];
  min: string;
  max: string;
  step: string | null;
  unit: string | null;
  /** What the device holds now; null without a valid reading. */
  value: string | null;
  /** Texts of single values (a power limit of 255: "not limited"); empty without. */
  texts: Record<string, string>;
}

/** More steps than this are never offered as a list. */
const MOST_CHOICES = 50;

const PLAIN_DECIMAL = /^-?\d+(\.\d+)?$/;

/** A plain decimal text as a whole number of 10^-digits units; null for anything else. */
function scaled(text: string, digits: number): bigint | null {
  if (!PLAIN_DECIMAL.test(text)) return null;
  const [whole = "", fraction = ""] = text.replace("-", "").split(".");
  const units = BigInt(whole + fraction.padEnd(digits, "0"));
  return text.startsWith("-") ? -units : units;
}

function unscaled(units: bigint, digits: number): string {
  const sign = units < 0n ? "-" : "";
  const text = (units < 0n ? -units : units).toString().padStart(digits + 1, "0");
  const cut = text.length - digits;
  return digits === 0 ? `${sign}${text}` : `${sign}${text.slice(0, cut)}.${text.slice(cut)}`;
}

function places(text: string): number {
  const dot = text.indexOf(".");
  return dot < 0 ? 0 : text.length - dot - 1;
}

/** The values a limits record allows, as text; empty when they are not a short list. */
export function stepsOf(limits: OutputLimits): string[] {
  if (limits.values.length > 0) return limits.values;
  const stepText = limits.step ?? "1";
  const digits = Math.max(places(limits.minimum), places(limits.maximum), places(stepText));
  const min = scaled(limits.minimum, digits);
  const max = scaled(limits.maximum, digits);
  const step = scaled(stepText, digits);
  if (min === null || max === null || step === null || step <= 0n || max < min) return [];
  if (limits.step === null && (places(limits.minimum) > 0 || places(limits.maximum) > 0)) return [];
  const count = (max - min) / step + 1n;
  if (count > BigInt(MOST_CHOICES)) return [];
  return Array.from({ length: Number(count) }, (_, i) => unscaled(min + BigInt(i) * step, digits));
}

/** The control of the one writable value of an output, or null when it has none. */
export function valueControlOf(o: OutputItem, entities: EntityRecord[], current: string | null): ValueControl | null {
  const found = o.values.find((v) => v.writable && v.limits !== undefined && v.action === null);
  const limits = found?.limits;
  if (found === undefined || limits === undefined) return null;
  const texts = entities.find((e) => e.entity_id === found.entity_id)?.value_texts;
  const steps = stepsOf(limits);
  const listed = limits.values.length > 0;
  const named = texts !== undefined && steps.length > 0 && steps.every((v) => Object.hasOwn(texts, v));
  const choice = listed || named;
  return {
    entityId: found.entity_id,
    kind: choice ? "choice" : "number",
    options: choice ? steps.map((value) => ({ value, label: textOf(texts, value) })) : [],
    min: limits.minimum,
    max: limits.maximum,
    step: limits.step,
    unit: limits.unit,
    value: current,
    texts: texts ?? {},
  };
}

export type ValueRefusal = "number" | "range" | "step" | "values";

/** Why a text may not be sent as the value, or null when it may; nothing is rounded. */
export function refusalOf(control: ValueControl, text: string): ValueRefusal | null {
  if (!PLAIN_DECIMAL.test(text)) return "number";
  if (control.kind === "choice") return control.options.some((o) => sameNumber(o.value, text)) ? null : "values";
  const digits = Math.max(places(text), places(control.min), places(control.max), places(control.step ?? ""));
  const n = scaled(text, digits);
  const min = scaled(control.min, digits);
  const max = scaled(control.max, digits);
  if (n === null || min === null || max === null) return null; // limits the form cannot read: the command path decides
  if (n < min || n > max) return "range";
  const step = control.step === null ? null : scaled(control.step, digits);
  return step === null || step <= 0n || (n - min) % step === 0n ? null : "step";
}

function sameNumber(a: string, b: string): boolean {
  const digits = Math.max(places(a), places(b));
  const left = scaled(a, digits);
  return left !== null && left === scaled(b, digits);
}

/** A value in words: the text of its state or of the value, else the number with its unit. */
export function valueInWords(control: ValueControl, text: string): string {
  const option = control.options.find((o) => o.value === text);
  if (option) return option.label;
  if (Object.hasOwn(control.texts, text)) return textOf(control.texts, text);
  return control.unit ? `${text} ${control.unit}` : text;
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
  /** Set or choose a value (kind "value"), else null. */
  value: ValueControl | null;
  /** Why everything except Stopp is locked (device unreachable, values stale), else null. */
  locked: string | null;
  confirm: boolean;
}

export interface PanelContext {
  role: Role | null;
  controlActive: boolean;
  /** Only whether the device answers counts here. */
  device: Pick<DeviceView, "status">;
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
    if (!isReleased(o) || o.kind === null) continue;
    if (o.kind === "value" && valueControlOf(o, ctx.entities, null) === null) continue;
    panels.push(panelOf(o, o.kind, ctx));
  }
  return panels;
}

interface Reader {
  stateOf: (id: string) => StateRecord | undefined;
  valid: (id: string) => StateRecord | undefined;
  valueOf: (action: OutputAction) => OutputValue | undefined;
}

interface Parts {
  buttons: ControlButton[];
  slider: ControlSlider | null;
  stateText: string;
}

const buttonOf = (action: OutputAction, setpoint: "0" | "1", entityId: string): ControlButton => ({
  action,
  entityId,
  setpoint,
  label: actionLabel(action, setpoint),
  stop: action === "stop",
});

/** The buttons of a switch or a light, after the state it is in (null: unknown). */
function switchButtons(o: OutputItem, r: Reader, on: boolean | null, door: boolean): ControlButton[] {
  const buttons: ControlButton[] = [];
  const stateEntity = r.valueOf("state")?.entity_id;
  if (o.kind === "switch" && door) {
    const pulse = r.valueOf("pulse");
    if (pulse) buttons.push(buttonOf("pulse", "1", pulse.entity_id));
    if (stateEntity && on === true) buttons.push(buttonOf("state", "0", stateEntity));
  } else if (stateEntity) {
    // a door on a light never offers "on": the platform refuses it
    const canOn = !(o.kind === "light" && door);
    if (canOn && on !== true) buttons.push(buttonOf("state", "1", stateEntity));
    if (on !== false) buttons.push(buttonOf("state", "0", stateEntity));
  }
  return buttons;
}

/** The brightness slider of a light; null for anything else. */
function lightSlider(o: OutputItem, r: Reader): ControlSlider | null {
  const level = r.valueOf("level");
  if (o.kind !== "light" || !level) return null;
  const raw = Number(r.valid(level.entity_id)?.value);
  return {
    action: "level",
    entityId: level.entity_id,
    min: 1,
    max: 100,
    value: Number.isFinite(raw) && r.valid(level.entity_id) ? raw : null,
  };
}

/** The buttons and the slider of a switch or a light. */
function switchParts(o: OutputItem, r: Reader): Parts {
  const door = o.settings.attached === "door";
  const stateValue = o.values.find((v) => v.action === "state");
  const on = stateValue ? isOn(r.valid(stateValue.entity_id)?.value) : null;
  const word = (value: boolean) => t(value ? "command.action.state_on" : "command.action.state_off");
  let stateText = "";
  if (on !== null) stateText = o.kind === "switch" && door ? t("outputs.relay_state", { state: word(on) }) : word(on);
  return { buttons: switchButtons(o, r, on, door), slider: lightSlider(o, r), stateText };
}

/** The buttons and the slider of a roller. */
function rollerParts(r: Reader): Parts {
  const buttons: ControlButton[] = [];
  let slider: ControlSlider | null = null;
  let stateText = "";
  for (const action of ["up", "stop", "down"] as const) {
    const v = r.valueOf(action);
    if (v) buttons.push(buttonOf(action, "1", v.entity_id));
  }
  const position = r.valueOf("position");
  if (position) {
    const reading = r.valid(position.entity_id);
    const raw = Number(reading?.value);
    const value = reading && Number.isFinite(raw) ? raw : null;
    slider = { action: "position", entityId: position.entity_id, min: 0, max: 100, value };
    if (value !== null) stateText = `${value} %`;
  }
  return { buttons, slider, stateText };
}

/** The control for setting a value (kind "value") and the words of its current value. */
function valueControlFor(o: OutputItem, ctx: PanelContext, r: Reader): { control: ValueControl | null; stateText: string } {
  if (o.kind !== "value") return { control: null, stateText: "" };
  const first = o.values.find((v) => v.writable && v.limits !== undefined && v.action === null);
  const reading = first ? r.valid(first.entity_id) : undefined;
  const control = valueControlOf(o, ctx.entities, reading ? String(reading.value) : null);
  const stateText = control && control.value !== null ? valueInWords(control, control.value) : "";
  return { control, stateText };
}

/** Why everything except Stopp is locked, or null. */
function lockedOf(o: OutputItem, ctx: PanelContext, r: Reader, control: ValueControl | null): string | null {
  if (o.blocked === "device_unavailable" || ctx.device.status === "problem") return t("outputs.locked.unreachable");
  const watched = o.values.filter(
    (v) => v.action === "state" || v.action === "level" || v.action === "position" || v.entity_id === control?.entityId,
  );
  const stale = watched.some((v) => r.stateOf(v.entity_id) !== undefined && r.valid(v.entity_id) === undefined);
  return stale ? t("outputs.locked.stale") : null;
}

/** How an output is called by its device: the name of its first value with one, else its key. */
export function valueNameOf(o: OutputItem, entities: EntityRecord[]): string {
  const named = o.values
    .map((v) => entities.find((e) => e.entity_id === v.entity_id))
    .map((e) => e?.name || e?.name_text)
    .find(Boolean);
  return named || o.key;
}

/** How an output is called: the name that was given, else the name its device gives it. */
export function outputName(o: OutputItem, entities: EntityRecord[]): string {
  return o.settings.name || valueNameOf(o, entities);
}

function panelOf(o: OutputItem, kind: OutputKind, ctx: PanelContext): OutputPanel {
  const entityOf = (id: string) => ctx.entities.find((e) => e.entity_id === id);
  const stateOf = (id: string): StateRecord | undefined => {
    const e = entityOf(id);
    return e ? ctx.states[e.uid] : undefined;
  };
  const valid = (id: string): StateRecord | undefined => {
    const s = stateOf(id);
    return s?.quality === "valid" && s.value !== null && s.value !== undefined ? s : undefined;
  };
  const reader: Reader = { stateOf, valid, valueOf: (action) => o.values.find((v) => v.action === action) };
  const base = {
    id: outputId(o),
    name: outputName(o, ctx.entities),
    kind,
    confirm: o.settings.confirm,
  };
  if (!ctx.controlActive || o.blocked === "control_off") {
    return { ...base, mode: "control_off", stateText: "", buttons: [], slider: null, value: null, locked: null };
  }
  const parts =
    o.kind === "switch" || o.kind === "light" ? switchParts(o, reader) : rollerParts(reader);
  const { control, stateText } = valueControlFor(o, ctx, reader);
  return {
    ...base,
    mode: "controls",
    stateText: stateText || parts.stateText,
    buttons: parts.buttons,
    slider: parts.slider,
    value: control,
    locked: lockedOf(o, ctx, reader, control),
  };
}

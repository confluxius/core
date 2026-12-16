import { isOneOf, isRecord } from "../guards";
import { asText } from "../asText";

/** The draft of a computed device as the editor holds it. No Vue and no requests here: what the
 * values are, what goes to the platform and what is still missing on a card. Whether a value can
 * be computed is the platform's judgement, never made here. */

const BEHAVIORS = ["measurement", "total_increasing", "total_resetting"] as const;
export type Behavior = (typeof BEHAVIORS)[number];

export interface InputDraft {
  name: string;
  source: string;
  /** The replacement as typed; "" is none. */
  replacement: string;
  /** What the editor does not show; it goes back as it came. */
  rest: Record<string, unknown>;
}

export interface ValueDraft {
  key: string;
  name: string;
  measurement_class: string;
  unit: string;
  value_behavior: Behavior;
  formula: string;
  inputs: InputDraft[];
  rest: Record<string, unknown>;
}

export type Gap = {
  field: "name" | "formula" | "inputs";
  input: number | null;
  code: "required" | "too_long" | "bad_name" | "no_source" | "bad_number";
};

export const MAX_VALUES = 100;
export const MAX_INPUTS = 32;
export const MAX_NAME = 100;
export const MAX_FORMULA = 200;
export const INPUT_NAME = /^[a-z_][a-z0-9_]{0,31}$/;
/** The functions of a formula: no input takes such a name. */
const FUNCTIONS = ["min", "max", "abs", "round", "sum", "if"];
const NUMBER = /^[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:e[+-]?\d+)?$/i;
const CHARACTERS = "abcdefghijklmnopqrstuvwxyz0123456789";

export function randomId(prefix: string, length: number, random: () => number = Math.random): string {
  let id = prefix;
  for (let i = 0; i < length; i += 1) id += CHARACTERS[Math.floor(random() * CHARACTERS.length)];
  return id;
}

/** Under this source a value of this device is read, saved or not. */
export function ownUid(instance: string, key: string): string {
  return `computed:${instance}:${key}`;
}

function without(record: Record<string, unknown>, keys: string[]): Record<string, unknown> {
  return Object.fromEntries(Object.entries(record).filter(([key]) => !keys.includes(key)));
}

function object(value: unknown): Record<string, unknown> | null {
  return isRecord(value) ? value : null;
}

/** The platform knows only these; anything else counts as a measurement. */
function behaviorOf(value: unknown): Behavior {
  const shown = text(value);
  return isOneOf(BEHAVIORS, shown) ? shown : "measurement";
}

function text(value: unknown): string {
  return asText(value);
}

function inputOf(stored: Record<string, unknown>): InputDraft {
  return {
    name: text(stored.name),
    source: text(stored.source),
    replacement: text(stored.replacement),
    rest: without(stored, ["name", "source", "replacement"]),
  };
}

/** Stored values; what they leave out is the default of the platform. */
export function fromStored(values: unknown[]): ValueDraft[] {
  return values.flatMap((entry) => {
    const stored = object(entry);
    if (!stored) return [];
    const inputs = Array.isArray(stored.inputs) ? stored.inputs : [];
    return [
      {
        key: text(stored.key),
        name: text(stored.name),
        measurement_class: text(stored.measurement_class) || "other",
        unit: text(stored.unit),
        value_behavior: behaviorOf(stored.value_behavior),
        formula: text(stored.formula),
        inputs: inputs.filter(isRecord).map(inputOf),
        rest: without(stored, [
          "key", "name", "measurement_class", "unit", "value_behavior", "formula", "inputs",
        ]),
      },
    ];
  });
}

export function parseNumber(typed: string): number | null {
  const trimmed = typed.trim();
  if (!NUMBER.test(trimmed)) return null;
  const parsed = Number(trimmed.replace(",", "."));
  return Number.isFinite(parsed) ? parsed : null;
}

export function inputSettings(input: InputDraft): Record<string, unknown> {
  const replacement = parseNumber(input.replacement);
  return {
    ...input.rest,
    name: input.name,
    source: input.source,
    ...(replacement === null ? {} : { replacement }),
  };
}

/** The setting `values` as the platform stores it. A replacement that is no number is left out:
 * `gaps` names it, and nothing is saved while a card has a gap. */
export function toSettings(values: ValueDraft[]): Record<string, unknown>[] {
  return values.map((value) => ({
    ...value.rest,
    key: value.key,
    name: value.name,
    measurement_class: value.measurement_class,
    unit: value.unit,
    value_behavior: value.value_behavior,
    formula: value.formula,
    inputs: value.inputs.map(inputSettings),
  }));
}

export function newValue(random: () => number = Math.random): ValueDraft {
  return {
    key: randomId("w", 8, random),
    name: "",
    measurement_class: "other",
    unit: "",
    value_behavior: "measurement",
    formula: "",
    inputs: [{ name: "a", source: "", replacement: "", rest: {} }],
    rest: {},
  };
}

export function copyValue(value: ValueDraft, name: string, random: () => number = Math.random): ValueDraft {
  return {
    ...value,
    key: randomId("w", 8, random),
    name: name.slice(0, MAX_NAME),
    inputs: value.inputs.map((input) => ({ ...input, rest: { ...input.rest } })),
    rest: { ...value.rest },
  };
}

/** Every value that is not in `keep` gets a new key, and who reads it reads the new one. After a
 * save that was taken back the platform has used up the keys it saw. */
export function rekey(
  values: ValueDraft[],
  instance: string,
  keep: ReadonlySet<string>,
  random: () => number = Math.random,
): ValueDraft[] {
  const renewed = new Map(
    values.filter((v) => !keep.has(v.key)).map((v) => [v.key, randomId("w", 8, random)]),
  );
  const moved = new Map([...renewed].map(([old, now]) => [ownUid(instance, old), ownUid(instance, now)]));
  return values.map((value) => ({
    ...value,
    key: renewed.get(value.key) ?? value.key,
    inputs: value.inputs.map((input) => ({ ...input, source: moved.get(input.source) ?? input.source })),
  }));
}

/** `a` to `z`, then `a1` …, without the names that are taken. */
export function nextInputName(inputs: InputDraft[]): string {
  const taken = new Set([...inputs.map((i) => i.name), ...FUNCTIONS]);
  for (let round = 0; ; round += 1) {
    for (const letter of CHARACTERS.slice(0, 26)) {
      const name = round === 0 ? letter : `${letter}${round}`;
      if (!taken.has(name)) return name;
    }
  }
}

/** What the schema of the plugin would refuse: the card is not filled in yet. */
export function gaps(value: ValueDraft): Gap[] {
  const found: Gap[] = [];
  const check = (field: "name" | "formula", content: string, longest: number) => {
    if (content.trim() === "") found.push({ field, input: null, code: "required" });
    else if (content.length > longest) found.push({ field, input: null, code: "too_long" });
  };
  check("name", value.name, MAX_NAME);
  check("formula", value.formula, MAX_FORMULA);
  value.inputs.forEach((input, row) => {
    if (!INPUT_NAME.test(input.name)) found.push({ field: "inputs", input: row, code: "bad_name" });
    if (input.source === "") found.push({ field: "inputs", input: row, code: "no_source" });
    if (input.replacement.trim() !== "" && parseNumber(input.replacement) === null) {
      found.push({ field: "inputs", input: row, code: "bad_number" });
    }
  });
  return found;
}

export function readersOf(values: ValueDraft[], instance: string, key: string): ValueDraft[] {
  const uid = ownUid(instance, key);
  return values.filter((v) => v.key !== key && v.inputs.some((i) => i.source === uid));
}

/** As the platform judges it: class, unit and counter kind are fixed once the value is saved and
 * the platform has created it (`known`: every entity, also one that is gone). A saved value it
 * never created can still be corrected. */
export function isLocked(
  key: string,
  instance: string,
  stored: ReadonlySet<string>,
  known: ReadonlySet<string>,
): boolean {
  return stored.has(key) && known.has(ownUid(instance, key));
}

/** A changed calculation of a saved counter can show as a jump in its history. */
export function needsJumpWarning(value: ValueDraft, before: ValueDraft | undefined, locked: boolean): boolean {
  if (!locked || !before || before.value_behavior === "measurement") return false;
  const calculation = (v: ValueDraft) =>
    JSON.stringify([v.formula, v.inputs.map((i) => [i.name, i.source, parseNumber(i.replacement)])]);
  return calculation(value) !== calculation(before);
}

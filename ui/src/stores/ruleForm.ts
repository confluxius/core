import { textsOf } from "../guards";
import { trimUnderscores } from "../idText";
import type { EntityRecord } from "./devices";
import type { AutomationRule } from "../api/types";

/**
 * The form of a rule as the editor shows it, and the way there and back. A rule the editor
 * cannot show without losing something gives `null`: it is then never opened for editing.
 */

export const COMPARES = ["above", "below", "equals"] as const;
export type Compare = (typeof COMPARES)[number];

export type FormTrigger =
  | { kind: "time"; at: string; days: string[] }
  | { kind: "sun"; event: "sunrise" | "sunset"; offset: number }
  | { kind: "value"; entity: string; op: Compare; limit: string; forMinutes: number };

export type FormCond =
  | { kind: "value"; entity: string; op: Compare; limit: string; negate: boolean }
  | { kind: "between"; from: string; to: string; negate: boolean }
  | { kind: "sun_is"; is: "day" | "night"; negate: boolean };

/** Switch an output. Without `kind`: the actions of rules made before messages existed. */
export interface FormOutputAction {
  kind?: "output";
  device: string;
  output: string;
  do: string;
  value: number | null;
}

/** A message to a person over ntfy or Telegram; an empty title is the name of the rule. */
export interface FormNotifyAction {
  kind: "notify";
  title: string;
  text: string;
}

/** A message to the broker of an MQTT resource. */
export interface FormMqttAction {
  kind: "mqtt";
  resource: string;
  topic: string;
  payload: string;
  retain: boolean;
  qos: 0 | 1;
}

export type FormAction = FormOutputAction | FormNotifyAction | FormMqttAction;

export const isOutputAction = (a: FormAction): a is FormOutputAction => a.kind === undefined || a.kind === "output";

export interface RuleForm {
  name: string;
  enabled: boolean;
  minInterval: number;
  triggers: FormTrigger[];
  conditions: FormCond[];
  actions: FormAction[];
}

type Obj = Record<string, unknown>;

export function emptyForm(): RuleForm {
  return { name: "", enabled: true, minInterval: 60, triggers: [], conditions: [], actions: [] };
}

const isObj = (value: unknown): value is Obj =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Whether the object has exactly the given keys, the optional ones may be missing. */
function keys(value: Obj, required: string[], optional: string[] = []): boolean {
  const names = Object.keys(value);
  return (
    required.every((k) => names.includes(k)) &&
    names.every((k) => required.includes(k) || optional.includes(k))
  );
}

/** Whether a text is a number as a person writes it (decimal comma, spaces, 5.0 included). */
function looksNumeric(text: string): boolean {
  return text.trim() !== "" && Number.isFinite(Number(text.trim().replace(",", ".")));
}

/** The comparison of a value: one of above, below, equals; null when it is anything else. */
function compareOf(body: Obj, extra: string[]): { op: Compare; limit: string } | null {
  const ops = (["above", "below", "equals"] as const).filter((op) => op in body);
  const [op] = ops;
  if (ops.length !== 1 || op === undefined || !keys(body, ["entity", op], extra)) return null;
  const limit = body[op];
  // a whole number the browser cannot hold exactly would be written back changed
  if (typeof limit === "number" && Number.isInteger(limit) && !Number.isSafeInteger(limit)) return null;
  if (op === "equals") {
    if (typeof limit === "number") return { op, limit: String(limit) };
    // a text that looks like a number would come back as a number: not the same rule
    return typeof limit === "string" && !looksNumeric(limit) ? { op, limit } : null;
  }
  return typeof limit === "number" ? { op, limit: String(limit) } : null;
}

/** Whether a limit can be used: a number above and below, anything but nothing for equals. */
export function limitValid(op: Compare, limit: string): boolean {
  if (limit.trim() === "") return false;
  return op === "equals" || Number.isFinite(Number(limit));
}

function limitOf(op: Compare, limit: string): number | string {
  if (op === "equals" && !looksNumeric(limit)) return limit;
  return Number(limit.trim().replace(",", "."));
}

/** The kind and body of an object with exactly one key, or null for anything else. */
function onlyEntry(node: unknown): [string, unknown] | null {
  if (!isObj(node)) return null;
  const entries = Object.entries(node);
  const [entry] = entries;
  return entries.length === 1 && entry !== undefined ? entry : null;
}

function timeTrigger(body: Obj): FormTrigger | null {
  if (!keys(body, ["at"], ["days"]) || typeof body.at !== "string") return null;
  const raw = body.days ?? [];
  const days = textsOf(raw);
  if (!Array.isArray(raw) || days.length !== raw.length) return null;
  return { kind: "time", at: body.at, days };
}

function sunTrigger(body: Obj): FormTrigger | null {
  if (!keys(body, ["event"], ["offset_minutes"])) return null;
  if (body.event !== "sunrise" && body.event !== "sunset") return null;
  const offset = body.offset_minutes ?? 0;
  return typeof offset === "number" ? { kind: "sun", event: body.event, offset } : null;
}

function valueTrigger(body: Obj): FormTrigger | null {
  const found = compareOf(body, ["for_minutes"]);
  const minutes = body.for_minutes ?? 0;
  if (!found || typeof minutes !== "number") return null;
  return { kind: "value", entity: String(body.entity), ...found, forMinutes: minutes };
}

function triggerOf(node: unknown): FormTrigger | null {
  const entry = onlyEntry(node);
  if (entry === null) return null;
  const [kind, body] = entry;
  if (!isObj(body)) return null;
  if (kind === "time") return timeTrigger(body);
  if (kind === "sun") return sunTrigger(body);
  if (kind === "value") return valueTrigger(body);
  return null;
}

function leafOf(node: unknown, negate: boolean): FormCond | null {
  const entry = onlyEntry(node);
  if (entry === null) return null;
  const [kind, body] = entry;
  if (!isObj(body)) return null;
  if (kind === "value") {
    const found = compareOf(body, []);
    return found ? { kind: "value", entity: String(body.entity), ...found, negate } : null;
  }
  if (kind === "time_between") {
    if (!keys(body, ["from", "to"]) || typeof body.from !== "string" || typeof body.to !== "string") {
      return null;
    }
    return { kind: "between", from: body.from, to: body.to, negate };
  }
  if (kind === "sun") {
    if (!keys(body, ["is"]) || (body.is !== "day" && body.is !== "night")) return null;
    return { kind: "sun_is", is: body.is, negate };
  }
  return null;
}

function conditionOf(node: unknown): FormCond | null {
  if (isObj(node) && keys(node, ["not"])) return leafOf(node.not, true);
  return leafOf(node, false);
}

function conditionsOf(node: unknown): FormCond[] | null {
  if (node === undefined || node === null) return [];
  if (isObj(node) && keys(node, ["all"])) {
    if (!Array.isArray(node.all)) return null;
    const items = node.all.map(conditionOf);
    return items.every((i): i is FormCond => i !== null) ? items : null;
  }
  const one = conditionOf(node);
  return one ? [one] : null;
}

function notifyOf(body: Obj): FormNotifyAction | null {
  if (!keys(body, ["text"], ["title"])) return null;
  const title = body.title ?? "";
  if (typeof body.text !== "string" || typeof title !== "string") return null;
  return { kind: "notify", title, text: body.text };
}

function mqttOf(body: Obj): FormMqttAction | null {
  if (!keys(body, ["resource", "topic"], ["payload", "retain", "qos"])) return null;
  const { resource, topic } = body;
  const payload = body.payload ?? "";
  const retain = body.retain ?? false;
  const qos = body.qos ?? 0;
  if (typeof resource !== "string" || typeof topic !== "string" || typeof payload !== "string") return null;
  if (typeof retain !== "boolean" || (qos !== 0 && qos !== 1)) return null;
  return { kind: "mqtt", resource, topic, payload, retain, qos };
}

const ACTION_KINDS: Record<string, (body: Obj) => FormAction | null> = {
  output: outputOf,
  notify: notifyOf,
  mqtt: mqttOf,
};

function actionOf(node: unknown): FormAction | null {
  if (!isObj(node)) return null;
  const [kind, ...more] = Object.keys(node);
  const parse = kind === undefined ? undefined : ACTION_KINDS[kind];
  const body = kind === undefined ? undefined : node[kind];
  return more.length === 0 && parse && isObj(body) ? parse(body) : null;
}

function outputOf(body: Obj): FormOutputAction | null {
  if (!keys(body, ["device", "output", "do"], ["value"])) return null;
  if (typeof body.device !== "string" || typeof body.output !== "string" || typeof body.do !== "string") {
    return null;
  }
  const value = body.value;
  if (value !== undefined && typeof value !== "number") return null;
  return { device: body.device, output: body.output, do: body.do, value: value ?? null };
}

/** The form of a rule, or null when the editor cannot show it without losing something. */
export function fromRule(rule: AutomationRule): RuleForm | null {
  const raw: Obj = { ...rule };
  if (!keys(raw, ["id", "name", "trigger", "action"], ["enabled", "min_interval_seconds", "condition"])) {
    return null;
  }
  if (!Array.isArray(rule.trigger) || !Array.isArray(rule.action)) return null;
  const triggers = rule.trigger.map(triggerOf);
  const actions = rule.action.map(actionOf);
  const conditions = conditionsOf(rule.condition);
  if (
    !triggers.every((x): x is FormTrigger => x !== null) ||
    !actions.every((x): x is FormAction => x !== null) ||
    conditions === null
  ) {
    return null;
  }
  return {
    name: rule.name,
    enabled: rule.enabled !== false,
    minInterval: rule.min_interval_seconds ?? 60,
    triggers,
    conditions,
    actions,
  };
}

export function triggerBody(trigger: FormTrigger): Record<string, Obj> {
  if (trigger.kind === "time") {
    return { time: trigger.days.length > 0 ? { at: trigger.at, days: trigger.days } : { at: trigger.at } };
  }
  if (trigger.kind === "sun") return { sun: { event: trigger.event, offset_minutes: trigger.offset } };
  const body: Obj = { entity: trigger.entity, [trigger.op]: limitOf(trigger.op, trigger.limit) };
  if (trigger.forMinutes > 0) body.for_minutes = trigger.forMinutes;
  return { value: body };
}

function leaf(cond: FormCond): Obj {
  let node: Obj;
  if (cond.kind === "value") {
    node = { value: { entity: cond.entity, [cond.op]: limitOf(cond.op, cond.limit) } };
  } else if (cond.kind === "between") {
    node = { time_between: { from: cond.from, to: cond.to } };
  } else {
    node = { sun: { is: cond.is } };
  }
  return cond.negate ? { not: node } : node;
}

export function actionBody(a: FormAction): Record<string, Obj> {
  if (a.kind === "notify") return { notify: { ...(a.title.trim() ? { title: a.title.trim() } : {}), text: a.text } };
  if (a.kind === "mqtt") {
    return {
      mqtt: {
        resource: a.resource,
        topic: a.topic.trim(),
        ...(a.payload ? { payload: a.payload } : {}),
        ...(a.retain ? { retain: true } : {}),
        ...(a.qos ? { qos: a.qos } : {}),
      },
    };
  }
  return { output: { device: a.device, output: a.output, do: a.do, ...(a.value === null ? {} : { value: a.value }) } };
}

/** The rule of a form; the condition key is left out when there is no condition. */
export function toRule(form: RuleForm, id: string): AutomationRule {
  const rule: AutomationRule = {
    id,
    name: form.name,
    enabled: form.enabled,
    min_interval_seconds: form.minInterval,
    trigger: form.triggers.map(triggerBody),
    action: form.actions.map(actionBody),
  };
  const [single] = form.conditions;
  if (form.conditions.length === 1 && single !== undefined) rule.condition = leaf(single);
  else if (form.conditions.length > 1) rule.condition = { all: form.conditions.map(leaf) };
  return rule;
}

const MAX_ID = 64;
const RESERVED = "neu";

/** An id for a new rule from its name: lower case, digits and `_`, one that is not taken. */
export function ruleId(name: string, taken: string[]): string {
  const plain = name
    .toLowerCase()
    .replaceAll("ä", "ae")
    .replaceAll("ö", "oe")
    .replaceAll("ü", "ue")
    .replaceAll("ß", "ss")
    .replaceAll(/[^a-z0-9]+/g, "_");
  const stem = trimUnderscores(trimUnderscores(plain).slice(0, MAX_ID - 8)) || "regel";
  // "neu" is the address of the new-rule page: a rule of that id could never be opened
  const blocked = new Set([...taken, RESERVED]);
  if (!blocked.has(stem)) return stem;
  for (let n = 2; ; n++) {
    const candidate = `${stem}_${n}`;
    if (!blocked.has(candidate)) return candidate;
  }
}

/** Values that have no order: above and below say nothing about them. */
const EQUAL_ONLY = new Set(["text", "select"]);

const unordered = (id: string, entities: EntityRecord[]): boolean =>
  EQUAL_ONLY.has(entities.find((item) => item.entity_id === id)?.entity_type ?? "");

/** The comparisons offered for a value; a stored one that does not fit stays to be seen. */
export function compareOps(id: string, entities: EntityRecord[], current: Compare): Compare[] {
  const all: Compare[] = ["above", "below", "equals"];
  return unordered(id, entities) ? all.filter((op) => op === "equals" || op === current) : all;
}

/** What changes when a value is picked. */
export function pickedEntity(id: string, entities: EntityRecord[]): { entity: string; op?: Compare } {
  return unordered(id, entities) ? { entity: id, op: "equals" } : { entity: id };
}

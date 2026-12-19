import { textsOf } from "../guards";
import type { AutomationRule, OutputItem } from "../api/types";
import type { FormAction, FormCond, FormOutputAction, FormTrigger } from "./ruleForm";
import { triggerBody } from "./ruleForm";
import type { DeviceRecord, EntityRecord } from "./devices";
import { outputName, valueControlOf, valueInWords } from "./outputView";
import { deviceName, valueUnit, withDevice } from "./ruleNames";
import { t } from "../text";

const DAYS = new Set(["mo", "di", "mi", "do", "fr", "sa", "so"]);
const KNOWN_RESULTS = new Set(["ok", "partial", "failed", "skipped"]);
/** Every reason a rule was not run or an action not accepted that the engine names. */
export const KNOWN_SKIPS = [
  "disabled",
  "control_off",
  "incomplete",
  "too_soon",
  "running",
  "condition_false",
  "value_unavailable",
  "internal_error",
  "submit_failed",
  "output_unknown",
  "broker_unknown",
  "notifications_off",
  "message_failed",
  "message_too_soon",
  "broker_unavailable",
  "mqtt_topic_invalid",
];

function offset(minutes: number): string {
  if (!minutes) return "";
  return minutes > 0 ? ` +${minutes} min` : ` −${Math.abs(minutes)} min`;
}

/** How a value of a rule is called; without names it is the id. */
export type NameOf = (entity: string) => string;
const asWritten: NameOf = (entity) => entity;
/** How a code a value is compared with is called; without texts it is the code. The rule keeps the code. */
export type ValueOf = (entity: string, code: string) => string;
const asCode: ValueOf = (_entity, code) => code;
/** The unit of a value of a rule; without one, nothing. */
export type UnitOf = (entity: string) => string;
const noUnit: UnitOf = () => "";

/** A limit a number is compared with, with the unit of its value: "1000 W". */
function limitText(limit: string, unit: string): string {
  return unit && limit !== "" ? `${limit} ${unit}` : limit;
}

function one(trigger: Record<string, Record<string, unknown>>, nameOf: NameOf, valueOf: ValueOf, unitOf: UnitOf): string {
  const [kind, body] = Object.entries(trigger)[0] ?? ["", {}];
  if (kind === "sun") {
    const event = body.event === "sunrise" ? "sunrise" : "sunset";
    return t(`automation.trigger.${event}`, { offset: offset(Number(body.offset_minutes ?? 0)) });
  }
  if (kind === "time") {
    const days = textsOf(body.days).filter((d) => DAYS.has(d));
    if (days.length === 0) return t("automation.trigger.time", { at: String(body.at) });
    const names = days.map((d) => t(`automation.day.${d}`)).join(", ");
    return t("automation.trigger.time_days", { at: String(body.at), days: names });
  }
  if (kind === "value") return valueTrigger(body, nameOf, valueOf, unitOf);
  return t("automation.trigger.unknown");
}

function valueTrigger(body: Record<string, unknown>, nameOf: NameOf, valueOf: ValueOf, unitOf: UnitOf): string {
  let key = "equals";
  if ("above" in body) key = "above";
  else if ("below" in body) key = "below";
  const entity = String(body.entity);
  const limit = key === "equals" ? valueOf(entity, String(body[key])) : limitText(String(body[key]), unitOf(entity));
  const text = t(`automation.trigger.value_${key}`, { entity: nameOf(entity), limit });
  const minutes = Number(body.for_minutes ?? 0);
  return minutes > 0 ? `${text}${t("automation.trigger.for", { minutes })}` : text;
}

/** What fires a rule, in words. */
export function summary(
  rule: AutomationRule,
  nameOf: NameOf = asWritten,
  valueOf: ValueOf = asCode,
  unitOf: UnitOf = noUnit,
): string {
  return rule.trigger.map((trigger) => one(trigger, nameOf, valueOf, unitOf)).join("; ");
}

export function resultText(result: string | null): string {
  if (result === null) return t("automation.result.none");
  return KNOWN_RESULTS.has(result) ? t(`automation.result.${result}`) : result;
}

/** The colour of the dot of a result: ok, warn, bad, or idle for a rule that never ran. */
export function resultTone(result: string | null): "ok" | "warn" | "bad" | "idle" {
  if (result === "ok") return "ok";
  if (result === "partial" || result === "skipped") return "warn";
  return result === null ? "idle" : "bad";
}

/** The reason in words; what is not known is shown as it is, no reason as nothing. */
export function reasonText(reason: string | null): string {
  if (reason === null || reason === "") return "";
  if (KNOWN_SKIPS.includes(reason)) return t(`automation.skip.${reason}`);
  const command = t(`command.reason.${reason}`);
  return command.startsWith("command.reason.") ? reason : command;
}

/** The label of the limit field: with the unit of the value, unless a text is compared. */
export function limitLabel(entity: string, op: string, entities: EntityRecord[]): string {
  const unit = op === "equals" ? "" : valueUnit(entity, entities);
  return unit ? t("automations.editor.field.limit_unit", { unit }) : t("automations.editor.field.limit");
}

/** One trigger of the form, in words. */
export function formTriggerText(
  trigger: FormTrigger,
  nameOf: NameOf = asWritten,
  valueOf: ValueOf = asCode,
  unitOf: UnitOf = noUnit,
): string {
  if (trigger.kind === "value" && trigger.entity === "") return t("automation.value.none");
  return one(triggerBody(trigger), nameOf, valueOf, unitOf);
}

/** One condition of the form, in words. */
export function conditionText(
  cond: FormCond,
  nameOf: NameOf = asWritten,
  valueOf: ValueOf = asCode,
  unitOf: UnitOf = noUnit,
): string {
  let text: string;
  if (cond.kind === "value" && cond.entity === "") {
    text = t("automation.value.none");
  } else if (cond.kind === "value") {
    const limit = cond.op === "equals" ? valueOf(cond.entity, cond.limit) : limitText(cond.limit, unitOf(cond.entity));
    text = t(`automation.cond.value_${cond.op}`, { entity: nameOf(cond.entity), limit });
  } else if (cond.kind === "between") {
    text = t("automation.cond.between", { from: cond.from, to: cond.to });
  } else {
    text = t(`automation.cond.${cond.is}`);
  }
  return cond.negate ? t("automation.cond.not", { text }) : text;
}

/** How an output is called in the lists: the name that was given, else the name of its value, else its key. */
export function outputLabel(output: OutputItem, entities: EntityRecord[] = []): string {
  return outputName(output, entities);
}

/** The value an action sets, in words: the text of its state, else the number with its unit. */
function setText(action: FormOutputAction, output: OutputItem | undefined, entities: EntityRecord[]): string {
  if (action.value === null) return "";
  const control = output ? valueControlOf(output, entities, null) : null;
  return control ? valueInWords(control, String(action.value)) : String(action.value);
}

/** One action, in words; an output that is gone is named as unknown. */
/** A text cut to a length that fits on a card. */
function short(text: string, most = 60): string {
  const plain = text.replaceAll(/\s+/g, " ").trim();
  return plain.length > most ? `${plain.slice(0, most - 1)}…` : plain;
}

export function actionText(
  action: FormAction,
  outputs: OutputItem[],
  devices: DeviceRecord[] = [],
  entities: EntityRecord[] = [],
): string {
  if (action.kind === "notify") {
    return action.text.trim() ? t("automation.notify.text", { text: short(action.text) }) : t("automation.notify.none");
  }
  if (action.kind === "mqtt") {
    return action.topic.trim()
      ? t("automation.mqtt.text", { topic: short(action.topic, 50), broker: action.resource })
      : t("automation.mqtt.none");
  }
  const found = outputs.find((o) => o.device_uid === action.device && o.key === action.output);
  let name = t(action.device ? "automation.output.unknown" : "automation.output.choose");
  if (found) name = withDevice(outputLabel(found, entities), deviceName(found.device_uid, devices));
  if (!action.do) return t("automation.do.none", { name });
  if (action.do === "set") return t("automation.do.set", { name, value: setText(action, found, entities) });
  return t(`automation.do.${action.do}`, { name, value: action.value ?? "" });
}

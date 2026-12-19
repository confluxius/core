<script setup lang="ts">
import type { EntityRecord } from "../../stores/devices";
import { fieldValue } from "../../eventTarget";
import { isOneOf } from "../../guards";
import { COMPARES, compareOps, pickedEntity, type FormTrigger } from "../../stores/ruleForm";
import { limitLabel } from "../../stores/automationText";
import { t } from "../../text";
import EntityPicker from "./EntityPicker.vue";

/** The fields of one trigger. It never changes what it is given: every edit is a new object. */
const props = defineProps<{ modelValue: FormTrigger; hasLocation: boolean; entities: EntityRecord[] }>();
const emit = defineEmits<{ "update:modelValue": [value: FormTrigger] }>();

const DAYS = ["mo", "di", "mi", "do", "fr", "sa", "so"];

function clamp(text: string, low: number, high: number): number {
  const n = Math.trunc(Number(text));
  return Number.isFinite(n) ? Math.min(high, Math.max(low, n)) : low;
}

/** Above and below take a number only; a comma counts as the decimal point. */
function numeric(text: string): string {
  return text.replace(",", ".").replaceAll(/[^0-9.eE+-]/g, "");
}

type Of<K extends FormTrigger["kind"]> = Extract<FormTrigger, { kind: K }>;
const SUN_EVENTS = ["sunrise", "sunset"] as const;

/** A change applies only to the kind of trigger it belongs to. */
function changeTime(patch: Partial<Of<"time">>): void {
  const now = props.modelValue;
  if (now.kind === "time") emit("update:modelValue", { ...now, ...patch });
}

function changeSun(patch: Partial<Of<"sun">>): void {
  const now = props.modelValue;
  if (now.kind === "sun") emit("update:modelValue", { ...now, ...patch });
}

function changeValue(patch: Partial<Of<"value">>): void {
  const now = props.modelValue;
  if (now.kind === "value") emit("update:modelValue", { ...now, ...patch });
}

function sunEvent(text: string): void {
  if (isOneOf(SUN_EVENTS, text)) changeSun({ event: text });
}

function toggleDay(day: string): void {
  if (props.modelValue.kind !== "time") return;
  const days = props.modelValue.days;
  changeTime({ days: days.includes(day) ? days.filter((d) => d !== day) : [...days, day] });
}

function limit(text: string): void {
  if (props.modelValue.kind !== "value") return;
  changeValue({ limit: props.modelValue.op === "equals" ? text : numeric(text) });
}

function operator(op: string): void {
  if (props.modelValue.kind !== "value" || !isOneOf(COMPARES, op)) return;
  changeValue({ op, limit: op === "equals" ? props.modelValue.limit : numeric(props.modelValue.limit) });
}
</script>

<template>
  <div class="fields">
    <template v-if="modelValue.kind === 'time'">
      <label class="field">
        <span>{{ t("automations.editor.field.at") }}</span>
        <input type="time" :value="modelValue.at" data-test="trigger-at" @input="changeTime({ at: fieldValue($event) })" />
      </label>
      <div class="field">
        <span>{{ t("automations.editor.field.days") }}</span>
        <div class="days">
          <button
            v-for="day in DAYS"
            :key="day"
            type="button"
            class="btn day"
            :class="{ on: modelValue.days.includes(day) }"
            :aria-pressed="modelValue.days.includes(day)"
            :data-test="`day-${day}`"
            @click="toggleDay(day)"
          >
            {{ t(`automation.day.${day}`) }}
          </button>
        </div>
        <span class="dim">{{ t("automations.editor.field.days_help") }}</span>
      </div>
    </template>

    <template v-else-if="modelValue.kind === 'sun'">
      <label class="field">
        <span>{{ t("automations.editor.field.event") }}</span>
        <select :value="modelValue.event" data-test="trigger-event" @change="sunEvent(fieldValue($event))">
          <option value="sunrise">{{ t("automations.editor.field.sunrise") }}</option>
          <option value="sunset">{{ t("automations.editor.field.sunset") }}</option>
        </select>
      </label>
      <label class="field">
        <span>{{ t("automations.editor.field.offset") }}</span>
        <input
          type="number"
          min="-180"
          max="180"
          :value="modelValue.offset"
          data-test="trigger-offset"
          @input="changeSun({ offset: clamp(fieldValue($event), -180, 180) })"
        />
      </label>
      <p v-if="!hasLocation" class="note warn" data-test="no-location">{{ t("automations.editor.field.no_location") }}</p>
    </template>

    <template v-else>
      <div class="field">
        <span>{{ t("automations.editor.field.entity") }}</span>
        <EntityPicker :model-value="modelValue.entity" :entities="entities" @update:model-value="changeValue(pickedEntity($event, entities))" />
      </div>
      <label class="field">
        <span>{{ t("automations.editor.field.op") }}</span>
        <select :value="modelValue.op" data-test="trigger-op" @change="operator(fieldValue($event))">
          <option v-for="op in compareOps(modelValue.entity, entities, modelValue.op)" :key="op" :value="op">{{ t(`automations.editor.field.trigger_op.${op}`) }}</option>
        </select>
      </label>
      <label class="field">
        <span>{{ limitLabel(modelValue.entity, modelValue.op, entities) }}</span>
        <input
          type="text"
          :inputmode="modelValue.op === 'equals' ? 'text' : 'decimal'"
          :value="modelValue.limit"
          data-test="trigger-limit"
          @input="limit(fieldValue($event))"
        />
      </label>
      <label class="field">
        <span>{{ t("automations.editor.field.for") }}</span>
        <input
          type="number"
          min="0"
          max="1440"
          :value="modelValue.forMinutes"
          data-test="trigger-for"
          @input="changeValue({ forMinutes: clamp(fieldValue($event), 0, 1440) })"
        />
      </label>
    </template>
  </div>
</template>

<style scoped>
.fields {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.days {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.day.on {
  background: var(--accent, #e08a2e);
  color: #111;
}
.dim {
  font-size: 12.5px;
  color: var(--fg-dim);
}
</style>

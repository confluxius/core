<script setup lang="ts">
import type { EntityRecord } from "../../stores/devices";
import { checkedOf, fieldValue } from "../../eventTarget";
import { isOneOf } from "../../guards";
import { COMPARES, compareOps, pickedEntity, type FormCond } from "../../stores/ruleForm";
import { limitLabel } from "../../stores/automationText";
import { t } from "../../text";
import EntityPicker from "./EntityPicker.vue";

/** The fields of one condition and its "not" switch; every edit is a new object. */
const props = defineProps<{ modelValue: FormCond; entities: EntityRecord[] }>();
const emit = defineEmits<{ "update:modelValue": [value: FormCond] }>();

type Of<K extends FormCond["kind"]> = Extract<FormCond, { kind: K }>;
const DAY_OR_NIGHT = ["day", "night"] as const;

/** A change applies only to the kind of condition it belongs to; "not" belongs to all. */
function changeValue(patch: Partial<Of<"value">>): void {
  const now = props.modelValue;
  if (now.kind === "value") emit("update:modelValue", { ...now, ...patch });
}

function changeBetween(patch: Partial<Of<"between">>): void {
  const now = props.modelValue;
  if (now.kind === "between") emit("update:modelValue", { ...now, ...patch });
}

function sunIs(text: string): void {
  const now = props.modelValue;
  if (now.kind === "sun_is" && isOneOf(DAY_OR_NIGHT, text)) emit("update:modelValue", { ...now, is: text });
}

function negate(on: boolean): void {
  emit("update:modelValue", { ...props.modelValue, negate: on });
}

function numeric(text: string): string {
  return text.replace(",", ".").replaceAll(/[^0-9.eE+-]/g, "");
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
    <template v-if="modelValue.kind === 'value'">
      <div class="field">
        <span>{{ t("automations.editor.field.entity") }}</span>
        <EntityPicker :model-value="modelValue.entity" :entities="entities" @update:model-value="changeValue(pickedEntity($event, entities))" />
      </div>
      <label class="field">
        <span>{{ t("automations.editor.field.op") }}</span>
        <select :value="modelValue.op" data-test="cond-op" @change="operator(fieldValue($event))">
          <option v-for="op in compareOps(modelValue.entity, entities, modelValue.op)" :key="op" :value="op">{{ t(`automations.editor.field.cond_op.${op}`) }}</option>
        </select>
      </label>
      <label class="field">
        <span>{{ limitLabel(modelValue.entity, modelValue.op, entities) }}</span>
        <input
          type="text"
          :inputmode="modelValue.op === 'equals' ? 'text' : 'decimal'"
          :value="modelValue.limit"
          data-test="cond-limit"
          @input="limit(fieldValue($event))"
        />
      </label>
    </template>

    <template v-else-if="modelValue.kind === 'between'">
      <label class="field">
        <span>{{ t("automations.editor.field.from") }}</span>
        <input type="time" :value="modelValue.from" data-test="cond-from" @input="changeBetween({ from: fieldValue($event) })" />
      </label>
      <label class="field">
        <span>{{ t("automations.editor.field.to") }}</span>
        <input type="time" :value="modelValue.to" data-test="cond-to" @input="changeBetween({ to: fieldValue($event) })" />
      </label>
    </template>

    <label v-else class="field">
      <span>{{ t("automations.editor.field.is") }}</span>
      <select :value="modelValue.is" data-test="cond-is" @change="sunIs(fieldValue($event))">
        <option value="day">{{ t("automations.editor.field.day") }}</option>
        <option value="night">{{ t("automations.editor.field.night") }}</option>
      </select>
    </label>

    <label class="inline">
      <input type="checkbox" :checked="modelValue.negate" data-test="negate" @change="negate(checkedOf($event))" />
      {{ t("automations.editor.field.negate") }}
    </label>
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
.inline {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  gap: 6px;
}
.inline input {
  width: auto;
  flex: none;
}
</style>

<script setup lang="ts">
import type { EntityRecord } from "../../stores/devices";
import { compareOps, pickedEntity, type Compare, type FormCond } from "../../stores/ruleForm";
import { t } from "../../text";
import EntityPicker from "./EntityPicker.vue";

/** The fields of one condition and its "not" switch; every edit is a new object. */
const props = defineProps<{ modelValue: FormCond; entities: EntityRecord[] }>();
const emit = defineEmits<{ "update:modelValue": [value: FormCond] }>();


function change(patch: Record<string, unknown>): void {
  emit("update:modelValue", { ...props.modelValue, ...patch } as FormCond);
}

function numeric(text: string): string {
  return text.replace(",", ".").replace(/[^0-9.eE+-]/g, "");
}

function limit(text: string): void {
  if (props.modelValue.kind !== "value") return;
  change({ limit: props.modelValue.op === "equals" ? text : numeric(text) });
}

function operator(op: Compare): void {
  if (props.modelValue.kind !== "value") return;
  change({ op, limit: op === "equals" ? props.modelValue.limit : numeric(props.modelValue.limit) });
}
</script>

<template>
  <div class="fields">
    <template v-if="modelValue.kind === 'value'">
      <div class="field">
        <span>{{ t("automations.editor.field.entity") }}</span>
        <EntityPicker :model-value="modelValue.entity" :entities="entities" @update:model-value="change(pickedEntity($event, entities))" />
      </div>
      <label class="field">
        <span>{{ t("automations.editor.field.op") }}</span>
        <select :value="modelValue.op" data-test="cond-op" @change="operator(($event.target as HTMLSelectElement).value as Compare)">
          <option v-for="op in compareOps(modelValue.entity, entities, modelValue.op)" :key="op" :value="op">{{ t(`automations.editor.field.cond_op.${op}`) }}</option>
        </select>
      </label>
      <label class="field">
        <span>{{ t("automations.editor.field.limit") }}</span>
        <input
          type="text"
          :inputmode="modelValue.op === 'equals' ? 'text' : 'decimal'"
          :value="modelValue.limit"
          data-test="cond-limit"
          @input="limit(($event.target as HTMLInputElement).value)"
        />
      </label>
    </template>

    <template v-else-if="modelValue.kind === 'between'">
      <label class="field">
        <span>{{ t("automations.editor.field.from") }}</span>
        <input type="time" :value="modelValue.from" data-test="cond-from" @input="change({ from: ($event.target as HTMLInputElement).value })" />
      </label>
      <label class="field">
        <span>{{ t("automations.editor.field.to") }}</span>
        <input type="time" :value="modelValue.to" data-test="cond-to" @input="change({ to: ($event.target as HTMLInputElement).value })" />
      </label>
    </template>

    <label v-else class="field">
      <span>{{ t("automations.editor.field.is") }}</span>
      <select :value="modelValue.is" data-test="cond-is" @change="change({ is: ($event.target as HTMLSelectElement).value })">
        <option value="day">{{ t("automations.editor.field.day") }}</option>
        <option value="night">{{ t("automations.editor.field.night") }}</option>
      </select>
    </label>

    <label class="inline">
      <input type="checkbox" :checked="modelValue.negate" data-test="negate" @change="change({ negate: ($event.target as HTMLInputElement).checked })" />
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

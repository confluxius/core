<script setup lang="ts">
import { isOneOf } from "../guards";
import { checkedOf, fieldValue } from "../eventTarget";
import { ATTACHED, type Attached } from "../api/types";
import { withAttached, type OutputDraft } from "../stores/outputDraft";
import { t } from "../text";

const props = defineProps<{
  drafts: OutputDraft[];
  readonly: boolean;
  where?: string;
  errors?: Record<string, string>;
}>();
const emit = defineEmits<{ "update:drafts": [OutputDraft[]] }>();

function change(index: number, next: OutputDraft): void {
  emit("update:drafts", props.drafts.map((d, i) => (i === index ? next : d)));
}

function unknownKind(d: OutputDraft): boolean {
  return d.kind === null;
}

function lockedAll(d: OutputDraft): boolean {
  return props.readonly || unknownKind(d) || !d.editable;
}

function attachedValue(event: Event): Attached | null {
  const value = fieldValue(event);
  return isOneOf(ATTACHED, value) ? value : null;
}
</script>

<template>
  <div class="outputs" data-test="output-settings">
    <p v-if="readonly && where" class="note" data-test="output-where">{{ where }}</p>
    <fieldset v-for="(d, index) in drafts" :key="`${d.deviceKey}/${d.key}`" class="output">
      <legend>{{ d.title }}</legend>
      <p v-if="d.withdrawn" class="note bad" data-test="output-withdrawn">{{ t("outputs.withdrawn") }}</p>
      <p v-if="unknownKind(d)" class="note">{{ t("outputs.unknown") }}</p>
      <div class="field" :class="{ wide: d.choices.length === 1 }">
        <label :for="`out-name-${d.key}`">{{ t("outputs.name") }}</label>
        <input
          :id="`out-name-${d.key}`"
          :value="d.name"
          :placeholder="d.title"
          maxlength="80"
          autocomplete="off"
          :disabled="lockedAll(d)"
          :data-test="`output-name-${d.key}`"
          @input="change(index, { ...d, name: fieldValue($event) })"
        />
      </div>
      <div v-if="d.choices.length !== 1" class="field">
        <label :for="`out-attached-${d.key}`">{{ t("outputs.attached") }}</label>
        <select
          :id="`out-attached-${d.key}`"
          :value="d.attached ?? ''"
          :disabled="lockedAll(d)"
          :data-test="`output-attached-${d.key}`"
          @change="change(index, withAttached(d, attachedValue($event)))"
        >
          <option value="">{{ t("outputs.attached.choose") }}</option>
          <option v-for="choice in d.choices" :key="choice" :value="choice">{{ t(`outputs.attached.${choice}`) }}</option>
        </select>
      </div>
      <div class="checks">
      <div class="field">
        <label class="check">
          <input
            type="checkbox"
            :checked="d.allowed"
            :disabled="props.readonly || !d.editable || (!unknownKind(d) && d.attached === null) || (unknownKind(d) && !d.allowed)"
            :data-test="`output-allow-${d.key}`"
            @change="change(index, { ...d, allowed: checkedOf($event) })"
          />
          {{ t("outputs.allow") }}
        </label>
        <span v-if="d.attached === null && !unknownKind(d)" class="help">{{ t("outputs.attached_first") }}</span>
      </div>
      <div class="field">
        <label class="check">
          <input
            type="checkbox"
            :checked="d.confirm"
            :disabled="lockedAll(d)"
            :data-test="`output-confirm-${d.key}`"
            @change="change(index, { ...d, confirm: checkedOf($event) })"
          />
          {{ t("outputs.confirm") }}
        </label>
      </div>
      </div>
      <p v-if="errors?.[d.key]" class="note bad" role="alert" :data-test="`output-error-${d.key}`">{{ errors[d.key] }}</p>
    </fieldset>
  </div>
</template>

<style scoped>
.outputs {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.output {
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 8px 12px 10px;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 16px;
}
.output > legend {
  font-weight: 600;
}
.output > .note,
.output > .help {
  grid-column: 1 / -1;
}
.output > .wide,
.output > .checks {
  grid-column: 1 / -1;
}
/* both ticks in one row below the name and what is attached */
.checks {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 24px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.check {
  display: flex;
  flex-direction: row;
  justify-content: flex-start;
  gap: 8px;
  align-items: center;
  white-space: nowrap;
  font-size: 14px;
  font-weight: 400;
  cursor: pointer;
}
/* the global rule gives every input the full width; a checkbox keeps its own size, at the left */
.check input[type="checkbox"] {
  width: 1.1rem;
  height: 1.1rem;
  flex: none;
  margin: 0;
  padding: 0;
}
.note {
  margin: 0;
  font-size: 12.5px;
}
.note.bad {
  color: var(--bad, inherit);
}
@media (max-width: 760px) {
  .output {
    grid-template-columns: 1fr;
  }
}
</style>

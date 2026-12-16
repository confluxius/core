<script setup lang="ts">
import { checkedOf, fieldValue } from "../../eventTarget";
import { computed, useId } from "vue";
import type { Choice } from "../../api/types";
import type { EntityRecord } from "../../stores/devices";
import { pointRows } from "../../stores/exportSelection";
import { t } from "../../text";

/** What one target gets of one device: a choice and, for single values, the boxes to tick. */
const props = defineProps<{
  id: string;
  label: string;
  detail?: string;
  /** The values of the device. */
  own: EntityRecord[];
  modelValue: Choice;
  /** What is stored: its values stay offered after they were unticked. */
  before?: Choice;
  disabled?: boolean;
}>();
const emit = defineEmits<{ "update:modelValue": [choice: Choice] }>();
const control = useId();

const mode = computed(() => (typeof props.modelValue === "string" ? props.modelValue : "some"));
const ticked = computed(() => (typeof props.modelValue === "string" ? [] : props.modelValue));
const rows = computed(() => pointRows(props.own, props.modelValue, props.before));

function choose(event: Event): void {
  const next = fieldValue(event);
  if (next === "all" || next === "none") emit("update:modelValue", next);
  // from all values nothing disappears unseen; from nothing nothing is added unseen
  else emit("update:modelValue", mode.value === "all" ? rows.value.filter((r) => r.present).map((r) => r.point) : []);
}

function tick(point: string, event: Event): void {
  const on = checkedOf(event);
  emit(
    "update:modelValue",
    rows.value.map((r) => r.point).filter((p) => (p === point ? on : ticked.value.includes(p))),
  );
}
</script>

<template>
  <div class="choice">
    <div class="head">
      <label :for="control" class="name">
        <b>{{ label }}</b>
        <span v-if="detail" class="dim">{{ detail }}</span>
      </label>
      <select :id="control" :value="mode" :disabled="disabled" :data-test="`choice-${id}`" @change="choose">
        <option value="all">{{ t("exports.choice.all") }}</option>
        <option value="some">{{ t("exports.choice.some") }}</option>
        <option value="none">{{ t("exports.choice.none") }}</option>
      </select>
    </div>
    <details v-if="mode === 'some'" class="points" :data-test="`points-${id}`">
      <summary>{{ t("exports.choice.count", { chosen: ticked.length, total: rows.length }) }}</summary>
      <ul>
        <li v-for="row in rows" :key="row.point">
          <label>
            <input
              type="checkbox"
              :checked="ticked.includes(row.point)"
              :disabled="disabled"
              :data-test="`point-${id}-${row.point}`"
              @change="tick(row.point, $event)"
            />
            <span>{{ row.label }}</span>
            <span v-if="!row.present" class="dim">{{ t("exports.choice.missing") }}</span>
          </label>
        </li>
      </ul>
    </details>
    <p v-if="mode === 'some' && ticked.length === 0" class="help">{{ t("exports.choice.empty") }}</p>
  </div>
</template>

<style scoped>
.head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 15rem);
  gap: 6px 14px;
  align-items: center;
}
.name {
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow-wrap: anywhere;
}
.dim {
  font-size: 12.5px;
  color: var(--fg-dim);
  font-weight: 400;
}
.points {
  margin-top: 4px;
}
.points summary {
  cursor: pointer;
  font-size: 13px;
}
.points ul {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  display: grid;
  gap: 4px;
}
.points label {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  font-weight: 400;
  overflow-wrap: anywhere;
}
.points input {
  width: 1.1rem;
  height: 1.1rem;
  min-width: 0;
  padding: 0;
  margin: 0;
}
.help {
  margin: 4px 0 0;
}
@media (max-width: 480px) {
  .head {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>

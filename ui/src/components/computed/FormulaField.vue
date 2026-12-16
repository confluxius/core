<script setup lang="ts">
import { fieldValue } from "../../eventTarget";
import { nextTick, ref } from "vue";
import { t } from "../../text";

/** The one line formula, with buttons that put names and functions where the cursor is. */
const props = defineProps<{ modelValue: string; names: string[]; id: string; invalid: boolean }>();
const emit = defineEmits<{ "update:modelValue": [formula: string] }>();

/** What a button inserts, and where the cursor then stands in it. */
const FUNCTIONS: [string, string, number][] = [
  ["min", "min(, )", 4],
  ["max", "max(, )", 4],
  ["abs", "abs()", 4],
  ["round", "round(, 0)", 6],
  ["sum", "sum(, )", 4],
  ["if", "if( > 0, , 0)", 3],
];
const field = ref<HTMLInputElement | null>(null);

async function insert(text: string, cursor = text.length): Promise<void> {
  const element = field.value;
  if (!element) return;
  const from = element.selectionStart ?? props.modelValue.length;
  const to = element.selectionEnd ?? from;
  emit("update:modelValue", props.modelValue.slice(0, from) + text + props.modelValue.slice(to));
  await nextTick();
  element.focus();
  element.setSelectionRange(from + cursor, from + cursor);
}
</script>

<template>
  <div class="field">
    <label :for="id">{{ t("computed.card.formula") }}</label>
    <input
      :id="id"
      ref="field"
      class="data"
      :value="modelValue"
      autocomplete="off"
      autocapitalize="off"
      spellcheck="false"
      maxlength="200"
      :aria-invalid="invalid ? 'true' : undefined"
      data-test="value-formula"
      @input="emit('update:modelValue', fieldValue($event))"
    />
    <div class="inserts" role="group" :aria-label="t('computed.formula.insert')">
      <button v-for="name in names" :key="`n-${name}`" class="btn small data name" type="button" :data-test="`insert-${name}`" @mousedown.prevent @click="insert(name)">
        {{ name }}
      </button>
      <button v-for="[name, text, cursor] in FUNCTIONS" :key="name" class="btn small data" type="button" :data-test="`insert-${name}`" @mousedown.prevent @click="insert(text, cursor)">
        {{ name }}()
      </button>
    </div>
    <details class="help" data-test="formula-help">
      <summary>{{ t("computed.formula.help") }}</summary>
      <p>{{ t("computed.formula.help.operators") }}</p>
      <dl>
        <dt><code>min(a, b)</code></dt>
        <dd>{{ t("computed.formula.help.min") }}</dd>
        <dt><code>max(a, 0)</code></dt>
        <dd>{{ t("computed.formula.help.max") }}</dd>
        <dt><code>abs(a)</code></dt>
        <dd>{{ t("computed.formula.help.abs") }}</dd>
        <dt><code>round(a, 1)</code></dt>
        <dd>{{ t("computed.formula.help.round") }}</dd>
        <dt><code>sum(a, b)</code></dt>
        <dd>{{ t("computed.formula.help.sum") }}</dd>
        <dt><code>if(a > 0, a, 0)</code></dt>
        <dd>{{ t("computed.formula.help.if") }}</dd>
      </dl>
    </details>
  </div>
</template>

<style scoped>
.inserts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.data {
  font-family: var(--font-data);
}
.name {
  font-weight: 700;
}
summary {
  cursor: pointer;
}
code {
  color: inherit;
}
dl {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 4px 12px;
  margin: 0;
}
dd {
  margin: 0;
}
</style>

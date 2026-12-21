<script setup lang="ts">
import { fieldValue } from "../../eventTarget";
import { computed, ref } from "vue";
import type { EntityRecord } from "../../stores/devices";
import { valueLabel } from "../../stores/ruleNames";
import { t } from "../../text";

/** A value of the platform by name or id: a search field with a short list under it. */
const props = defineProps<{ modelValue: string; entities: EntityRecord[] }>();
const emit = defineEmits<{ "update:modelValue": [value: string] }>();

const MAX = 8;
const root = ref<HTMLElement | null>(null);
const query = ref("");
const editing = ref(false);

const known = computed(() => props.entities.find((e) => e.entity_id === props.modelValue));
const shown = computed(() => {
  if (editing.value) return query.value;
  return known.value ? valueLabel(known.value) : props.modelValue;
});
const options = computed(() => {
  const needle = query.value.trim().toLowerCase();
  return props.entities
    .filter((e) => needle === "" || valueLabel(e).toLowerCase().includes(needle) || e.entity_id.toLowerCase().includes(needle))
    .slice(0, MAX);
});

function typed(event: Event): void {
  query.value = fieldValue(event);
  editing.value = true;
}

/** Leaving the picker drops what was typed but not picked. */
function leave(event: FocusEvent): void {
  const next = event.relatedTarget;
  if (!(next instanceof Node) || !root.value?.contains(next)) editing.value = false;
}

/** Esc closes a visible list and counts as handled, so nothing else (the help panel) reacts; with no list it passes on. */
function dismiss(event: KeyboardEvent): void {
  const listShown = editing.value && options.value.length > 0;
  editing.value = false;
  if (listShown) event.preventDefault();
}

function pick(entity: EntityRecord): void {
  emit("update:modelValue", entity.entity_id);
  editing.value = false;
}
</script>

<template>
  <div ref="root" class="picker" @focusout="leave">
    <input
      type="text"
      :value="shown"
      :placeholder="t('automations.editor.field.entity_search')"
      autocomplete="off"
      :aria-label="t('automations.editor.field.entity')"
      data-test="entity-search"
      @input="typed"
      @keydown.esc="dismiss"
    />
    <span v-if="modelValue !== '' && !known" class="warn" data-test="entity-unknown">
      {{ t("automations.editor.field.entity_unknown") }}
    </span>
    <ul v-if="editing && options.length > 0" class="options">
      <li v-for="e in options" :key="e.entity_id">
        <button type="button" :data-test="`entity-option-${e.entity_id}`" @click="pick(e)">
          {{ valueLabel(e) }} <span class="dim">{{ e.entity_id }}</span>
        </button>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.picker {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.warn {
  font-size: 12.5px;
  color: var(--warn);
}
.dim {
  font-size: 12px;
  color: var(--fg-dim);
}
.options {
  list-style: none;
  margin: 0;
  padding: 4px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-2);
}
.options button {
  width: 100%;
  text-align: left;
  padding: 6px 8px;
  border: 0;
  background: transparent;
  color: inherit;
  cursor: pointer;
  overflow-wrap: anywhere;
}
.options button:hover {
  background: var(--line);
}
</style>

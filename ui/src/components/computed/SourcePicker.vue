<script setup lang="ts">
import { computed, nextTick, ref } from "vue";
import { matches, type SourceOption } from "../../stores/computedSources";
import { t } from "../../text";
import { shownNumber } from "./numbers";

/** Choose the value an input reads, from a list that can be searched. */
const props = defineProps<{ modelValue: string; options: SourceOption[]; label: string; id: string }>();
const emit = defineEmits<{ "update:modelValue": [uid: string] }>();

// a platform can have thousands of values; the search narrows what is not shown
const SHOWN = 50;
const open = ref(false);
const query = ref("");
const search = ref<HTMLInputElement | null>(null);
const button = ref<HTMLButtonElement | null>(null);

const chosen = computed(() => props.options.find((o) => o.uid === props.modelValue));
const found = computed(() => props.options.filter((o) => matches(o, query.value)));

function title(option: SourceOption): string {
  return `${option.device} · ${option.name || t("computed.value.unnamed")}`;
}
async function toggle(): Promise<void> {
  open.value = !open.value;
  query.value = "";
  if (open.value) {
    await nextTick();
    search.value?.focus();
  }
}
async function close(): Promise<void> {
  open.value = false;
  await nextTick();
  button.value?.focus();
}
function choose(uid: string): void {
  emit("update:modelValue", uid);
  void close();
}
</script>

<template>
  <div class="picker" @keydown.esc.stop.prevent="close">
    <button
      :id="id"
      ref="button"
      class="btn chosen"
      :class="{ gone: modelValue && !chosen }"
      type="button"
      :aria-expanded="open ? 'true' : 'false'"
      :aria-label="`${label}: ${chosen ? title(chosen) : modelValue ? t('computed.source.gone') : t('computed.source.choose')}`"
      :data-test="`source-button-${id.split('-').pop()}`"
      @click="toggle"
    >
      {{ chosen ? title(chosen) : modelValue ? t("computed.source.gone") : t("computed.source.choose") }}
    </button>
    <div v-if="open" class="list">
      <input
        ref="search"
        v-model="query"
        type="search"
        autocomplete="off"
        :placeholder="t('computed.source.search')"
        :aria-label="t('computed.source.search')"
        :data-test="`source-search-${id.split('-').pop()}`"
        @keydown.enter.prevent
      />
      <ul>
        <li v-for="option in found.slice(0, SHOWN)" :key="option.uid">
          <button type="button" :data-test="`source-option-${option.uid}`" @click="choose(option.uid)">
            <span class="title">{{ title(option) }}</span>
            <span class="now">{{ option.value === null ? t("computed.source.no_value") : shownNumber(option.value, option.unit) }}</span>
          </button>
        </li>
      </ul>
      <p v-if="found.length === 0" class="help">{{ t("computed.source.none") }}</p>
      <p v-else-if="found.length > SHOWN" class="help">{{ t("computed.source.more", { count: found.length - SHOWN }) }}</p>
    </div>
  </div>
</template>

<style scoped>
.picker {
  min-width: 0;
}
.chosen {
  width: 100%;
  text-align: left;
  overflow-wrap: anywhere;
}
.gone {
  border-color: var(--bad);
  color: var(--bad);
}
.list {
  margin-top: 4px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-2);
  padding: 8px;
}
.list ul {
  max-height: 16rem;
  overflow-y: auto;
  margin: 6px 0 0;
  padding: 0;
  list-style: none;
}
.list li button {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 2px 12px;
  width: 100%;
  min-height: 2.5rem;
  align-items: center;
  border: 0;
  border-top: 1px solid var(--line);
  background: transparent;
  padding: 6px 4px;
  text-align: left;
  cursor: pointer;
}
.title {
  overflow-wrap: anywhere;
}
.now {
  font: 13px var(--font-data);
  color: var(--fg-dim);
}
</style>

<script lang="ts">
import { ref } from "vue";

const SHOWN_MS = 10_000;

/** The id copied last, over all lists: only that one says "copied", and not for ever. */
const marked = ref<{ id: string; ok: boolean } | null>(null);
let timer: ReturnType<typeof setTimeout> | undefined;

function mark(next: { id: string; ok: boolean } | null): void {
  clearTimeout(timer);
  marked.value = next;
  if (next) timer = setTimeout(() => (marked.value = null), SHOWN_MS);
}
</script>

<script setup lang="ts">
import { computed, onBeforeUnmount } from "vue";
import { copyText } from "../clipboard";
import { useDevices } from "../stores/devices";
import { listValues } from "../stores/display";
import { t } from "../text";
import { shownValue } from "./shownValue";

/** All values of a device with the ids the outside world knows them by. */
const props = defineProps<{ deviceUid: string }>();
const devices = useDevices();
const open = ref(false);
const own = computed(() => devices.entitiesOf(props.deviceUid));
const any = computed(() => own.value.some((e) => !e.orphaned));
// only while open: every new value would otherwise be worked through for every device
const rows = computed(() => (open.value ? listValues(own.value, devices.states, t) : []));

/** Takes away the message if it is about a value of this device. */
function forget(): void {
  if (own.value.some((e) => e.entity_id === marked.value?.id)) mark(null);
}

function toggle(event: Event): void {
  open.value = (event.target as HTMLDetailsElement).open;
  if (!open.value) forget();
}

async function copy(id: string): Promise<void> {
  mark(null);
  mark({ id, ok: await copyText(id) });
}

function said(id: string): string {
  if (marked.value?.id !== id) return "";
  return t(marked.value.ok ? "devices.ids.copied" : "devices.ids.copy_failed");
}

onBeforeUnmount(forget);
</script>

<template>
  <details v-if="any" class="ids" :data-test="`ids-${deviceUid}`" @toggle="toggle">
    <summary>{{ t("devices.ids.title") }}</summary>
    <template v-if="open">
      <p class="help" data-test="ids-help">{{ t("devices.ids.help") }}</p>
      <ul>
        <li v-for="row in rows" :key="row.uid" :data-test="`id-row-${row.entityId}`">
          <span class="name">{{ row.name }}</span>
          <span class="figure">{{ row.value ? shownValue(row.value) : "–" }}</span>
          <span class="id">
            <code>{{ row.entityId }}</code>
            <button
              class="btn"
              type="button"
              :aria-label="t('devices.ids.copy.for', { id: row.entityId })"
              :data-test="`copy-${row.entityId}`"
              @click="copy(row.entityId)"
            >
              {{ t("devices.ids.copy") }}
            </button>
          </span>
          <span class="said" role="status" :data-test="`copy-status-${row.entityId}`">{{ said(row.entityId) }}</span>
        </li>
      </ul>
    </template>
  </details>
</template>

<style scoped>
/* in the row of the device: under everything else, over its whole width */
.ids {
  grid-column: 1 / -1;
  order: 2;
  min-width: 0;
  font-size: 13px;
}
summary {
  cursor: pointer;
  color: var(--fg-dim);
}
.help {
  margin: 6px 0;
}
ul {
  list-style: none;
  margin: 0;
  padding: 0;
}
li {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 8rem minmax(0, 2.4fr);
  gap: 2px 12px;
  align-items: center;
  padding: 6px 0;
  border-top: 1px solid var(--line);
}
.name {
  min-width: 0;
  overflow-wrap: anywhere;
}
.figure {
  font-family: var(--font-data);
  text-align: right;
  overflow-wrap: anywhere;
}
/* the id begins in one line with the others, the button ends at the right edge */
.id {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  align-items: center;
  min-width: 0;
}
code {
  font-family: var(--font-data);
  font-size: 12.5px;
  min-width: 0;
  overflow-wrap: anywhere;
  user-select: all;
  color: inherit;
}
.btn {
  flex: none;
  font-size: 12.5px;
  padding: 2px 10px;
}
.said {
  grid-column: 3;
  text-align: right;
  font-size: 12px;
  color: var(--fg-dim);
}
.said:empty {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
}
/* phone: the id gets a line of its own under name and value */
@media (max-width: 760px) {
  li {
    grid-template-columns: minmax(0, 1fr) auto;
  }
  .id,
  .said {
    grid-column: 1 / -1;
  }
}
</style>

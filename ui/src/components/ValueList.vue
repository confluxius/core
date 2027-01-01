<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { RouterLink } from "vue-router";
import { copyText } from "../clipboard";
import { readingLink } from "../energyAddress";
import { mark, marked } from "./copiedMark";
import { useDevices } from "../stores/devices";
import { listValues } from "../stores/display";
import { t } from "../text";
import { shownValue } from "./shownValue";

/** All values of a device with the ids the outside world knows them by, in a box like the edit
 * dialogs; the button "All values" of the device opens and closes it. */
const props = defineProps<{ deviceUid: string; deviceName: string; open: boolean }>();
const emit = defineEmits<{ close: [] }>();
const devices = useDevices();
const box = ref<HTMLElement | null>(null);
const own = computed(() => devices.entitiesOf(props.deviceUid));
const any = computed(() => own.value.some((e) => !e.orphaned));
// only while open: every new value would otherwise be worked through for every device
const rows = computed(() => (props.open ? listValues(own.value, devices.states, t) : []));

/** Takes away the message if it is about a value of this device. */
function forget(): void {
  if (own.value.some((e) => e.entity_id === marked.value?.id)) mark(null);
}

watch(
  () => props.open,
  async (open) => {
    if (!open) {
      forget();
      return;
    }
    await nextTick();
    box.value?.focus();
  },
);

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
  <section
    v-if="any && open"
    ref="box"
    class="ids"
    tabindex="-1"
    :aria-label="t('devices.ids.heading', { name: deviceName })"
    :data-test="`ids-${deviceUid}`"
    @keydown.esc.prevent="emit('close')"
  >
    <p class="title"><b>{{ t("devices.ids.heading", { name: deviceName }) }}</b></p>
    <p class="help" data-test="ids-help">{{ t("devices.ids.help") }}</p>
    <ul>
      <li v-for="row in rows" :key="row.uid" :data-test="`id-row-${row.entityId}`">
        <span class="name">
          <RouterLink :to="readingLink(row.entityId)" :aria-label="t('readings.open.for', { name: row.name })" :data-test="`course-${row.entityId}`">{{ row.name }}</RouterLink>
        </span>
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
    <div class="buttons">
      <button class="btn" type="button" :data-test="`ids-close-${deviceUid}`" @click="emit('close')">
        {{ t("devices.ids.close") }}
      </button>
    </div>
  </section>
</template>

<style scoped>
/* in the row of the device: under everything else, over its whole width, framed like the
   edit dialogs */
.ids {
  grid-column: 1 / -1;
  order: 2;
  min-width: 0;
  font-size: 13px;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px 14px;
  background: var(--surface);
}
.ids:focus-visible {
  outline: 2px solid var(--accent, currentColor);
}
.title {
  margin: 0;
  font-size: 14px;
}
.buttons {
  display: flex;
  margin-top: 10px;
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
.name a {
  color: inherit;
  text-decoration: underline dotted;
  text-underline-offset: 2px;
}
.name a:hover,
.name a:focus-visible {
  text-decoration-style: solid;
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
li .btn {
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

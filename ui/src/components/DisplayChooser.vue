<script setup lang="ts">
import { checkedOf } from "../eventTarget";
import { computed } from "vue";
import { useDevices, type DeviceView } from "../stores/devices";
import { t } from "../text";
import { pointText } from "./pointText";

/** Which values the row of a device shows, and in which order; the owner keeps and saves it. */
const props = defineProps<{ device: DeviceView; selection: string[]; reset: boolean }>();
const emit = defineEmits<{ "update:selection": [selection: string[]]; "update:reset": [reset: boolean] }>();

const MAX_DISPLAY = 12;
const devices = useDevices();

const available = computed(() => props.device.display?.available ?? []);
/** The chosen values first, in their order, then the others the device offers. */
const displayRows = computed(() => [
  ...props.selection,
  ...available.value.filter((token) => !props.selection.includes(token)),
]);
const displayFull = computed(() => props.selection.length >= MAX_DISPLAY);
function displayName(token: string): string {
  if (token === "sum:power") return t("devices.edit.display.sum");
  const entities = devices.entitiesOf(props.device.uid);
  return entities.find((e) => e.point === token)?.name_text || pointText(entities, token);
}
function toggleDisplay(token: string, on: boolean): void {
  if (on && !props.selection.includes(token) && !displayFull.value) emit("update:selection", [...props.selection, token]);
  if (!on) emit("update:selection", props.selection.filter((x) => x !== token));
}
function moveDisplay(token: string, by: -1 | 1): void {
  const list = [...props.selection];
  const at = list.indexOf(token);
  const to = at + by;
  if (at < 0 || to < 0 || to >= list.length) return;
  const [first, second] = [list[at], list[to]];
  if (first === undefined || second === undefined) return;
  list[at] = second;
  list[to] = first;
  emit("update:selection", list);
}
</script>

<template>
  <details v-if="device.display && available.length > 0" class="roles" :open="device.display.source === 'config'" data-test="display">
    <summary>{{ t("devices.edit.display") }}</summary>
    <p class="help">{{ t("devices.edit.display.help") }}</p>
    <p v-if="displayFull" class="help" data-test="display-max">{{ t("devices.edit.display.max", { max: MAX_DISPLAY }) }}</p>
    <p v-if="reset" class="note" data-test="display-reset-note">{{ t("devices.edit.display.reset.note") }}</p>
    <ul class="display-list">
      <template v-for="(token, index) in displayRows" :key="token">
      <li v-if="index === 0 && selection.length > 0" class="group" data-test="display-group-shown">
        {{ t("devices.edit.display.group.shown") }}
      </li>
      <li v-if="index === selection.length" class="group" data-test="display-group-more">
        {{ t("devices.edit.display.group.more") }}
      </li>
      <li class="row" :data-test="`display-row-${token}`">
        <input
          :id="`disp-${device.uid}-${token}`"
          type="checkbox"
          :checked="selection.includes(token)"
          :disabled="reset || (!selection.includes(token) && displayFull)"
          :data-test="`display-check-${token}`"
          @change="toggleDisplay(token, checkedOf($event))"
        />
        <label :for="`disp-${device.uid}-${token}`">{{ displayName(token) }}</label>
        <template v-if="selection.includes(token)">
          <button
            class="btn"
            type="button"
            :disabled="reset || selection.indexOf(token) === 0"
            :aria-label="t('devices.edit.display.up', { name: displayName(token) })"
            :data-test="`display-up-${token}`"
            @click="moveDisplay(token, -1)"
          >
            <span aria-hidden="true">↑</span>
          </button>
          <button
            class="btn"
            type="button"
            :disabled="reset || selection.indexOf(token) === selection.length - 1"
            :aria-label="t('devices.edit.display.down', { name: displayName(token) })"
            :data-test="`display-down-${token}`"
            @click="moveDisplay(token, 1)"
          >
            <span aria-hidden="true">↓</span>
          </button>
        </template>
      </li>
      </template>
    </ul>
    <button
      v-if="device.display.source === 'config'"
      class="btn"
      type="button"
      :disabled="reset"
      data-test="display-reset"
      @click="emit('update:reset', true)"
    >
      {{ t("devices.edit.display.reset") }}
    </button>
  </details>
</template>

<style scoped>
.btn {
  font-size: 13px;
  padding: 3px 10px;
}
.display-list {
  list-style: none;
  margin: 8px 0;
  padding: 0;
}
.display-list .group {
  margin: 12px 0 2px;
  padding-bottom: 3px;
  border-bottom: 1px solid var(--line);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--fg-dim);
}
.display-list .group:first-child {
  margin-top: 0;
}
/* checkbox column of fixed width, the name takes the rest, the buttons sit at the right end */
.display-list .row {
  display: grid;
  grid-template-columns: 2rem minmax(0, 1fr) auto auto;
  align-items: center;
  column-gap: 6px;
  min-height: 2.25rem;
}
.display-list .row input[type="checkbox"] {
  width: 1.1rem;
  height: 1.1rem;
  min-width: 0;
  padding: 0;
  margin: 0 0 0 0.45rem;
}
.display-list .row label {
  display: block;
  min-width: 0;
  padding: 6px 0;
  font-size: 14px;
  font-weight: 400;
  overflow-wrap: anywhere;
  cursor: pointer;
}
.display-list .row .btn {
  min-width: 2.25rem;
  min-height: 2rem;
  padding: 0;
}
</style>

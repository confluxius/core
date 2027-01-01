<script setup lang="ts">
import { computed, nextTick, useId, useTemplateRef } from "vue";
import { checkedOf, fieldValue } from "../../eventTarget";
import { firstReading, fits, MAX_READINGS } from "../../readings";
import type { EntityRecord } from "../../stores/devices";
import { entityName } from "../../stores/display";
import type { ReadingDevice } from "../../stores/readings";
import { t } from "../../text";

/** Chooses a device and its values: those that fit together as a list to tick, all others to
 * change to. */
const props = defineProps<{ devices: ReadingDevice[]; chosen: string[] }>();
const emit = defineEmits<{ choose: [ids: string[]] }>();
const select = useId();
const values = useTemplateRef<HTMLFieldSetElement>("values");

const device = computed(() => props.devices.find((d) => d.entities.some((e) => props.chosen.includes(e.entity_id))) ?? null);
const own = computed(() => device.value?.entities ?? []);
const picked = computed(() => own.value.filter((e) => props.chosen.includes(e.entity_id)));
const isPicked = (e: EntityRecord): boolean => props.chosen.includes(e.entity_id);
/** Without the ones chosen already: whether a value fits does not depend on how many there are. */
const together = computed(() => own.value.filter((e) => isPicked(e) || fits(picked.value.slice(0, 1), e) === "ok"));
const others = computed(() => own.value.filter((e) => !together.value.includes(e)));
const full = computed(() => picked.value.length >= MAX_READINGS);
const locked = (e: EntityRecord): boolean => (isPicked(e) ? picked.value.length === 1 : full.value);

function change(event: Event): void {
  const found = props.devices.find((d) => d.uid === fieldValue(event));
  const first = found === undefined ? null : firstReading(found.entities);
  if (first !== null) emit("choose", [first.entity_id]);
}
function toggle(entity: EntityRecord, on: boolean): void {
  // in the order of the device, so the same choice always has the same address
  emit("choose", own.value.filter((e) => (e === entity ? on : isPicked(e))).map((e) => e.entity_id));
}
/** The button that was pressed goes away; the keyboard stays with the values. */
async function changeTo(entity: EntityRecord): Promise<void> {
  emit("choose", [entity.entity_id]);
  await nextTick();
  values.value?.focus();
}
</script>

<template>
  <div class="picker">
    <div class="field">
      <label :for="select">{{ t("readings.device") }}</label>
      <select :id="select" :value="device?.uid ?? ''" data-test="reading-device" @change="change">
        <option v-if="device === null" value="" disabled>–</option>
        <option v-for="one in devices" :key="one.uid" :value="one.uid">{{ one.name }}</option>
      </select>
    </div>
    <fieldset v-if="device" ref="values" class="values" tabindex="-1">
      <legend>{{ t("readings.values") }}</legend>
      <p v-if="full" class="help" data-test="readings-full">{{ t("readings.full", { max: MAX_READINGS }) }}</p>
      <p v-else-if="together.length > 1" class="help">{{ t("readings.values.help", { max: MAX_READINGS }) }}</p>
      <div class="list">
        <label v-for="one in together" :key="one.entity_id">
          <input
            type="checkbox"
            :checked="isPicked(one)"
            :disabled="locked(one)"
            :data-test="`reading-${one.entity_id}`"
            @change="toggle(one, checkedOf($event))"
          />
          {{ entityName(one) }}
        </label>
      </div>
      <details v-if="others.length > 0" data-test="reading-others">
        <summary>{{ t("readings.others") }} ({{ others.length }})</summary>
        <p class="help">{{ t("readings.others.help") }}</p>
        <div class="list">
          <button
            v-for="one in others"
            :key="one.entity_id"
            type="button"
            :data-test="`reading-only-${one.entity_id}`"
            @click="changeTo(one)"
          >
            {{ entityName(one) }}<template v-if="one.unit"> ({{ one.unit }})</template>
          </button>
        </div>
      </details>
    </fieldset>
  </div>
</template>

<style scoped>
.picker {
  margin-bottom: 16px;
}
.field {
  max-width: 420px;
}
.values {
  margin: 14px 0 0;
  padding: 10px 16px 14px;
}
.help {
  margin: 4px 0 8px;
}
.values:focus:not(:focus-visible) {
  outline: none;
}
.list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(220px, 100%), 1fr));
  gap: 4px 16px;
  font-size: 13.5px;
}
.list label {
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: inherit;
  font-weight: 400;
  overflow-wrap: anywhere;
}
.list input {
  width: auto;
  flex: none;
  margin: 0;
}
details {
  margin-top: 10px;
}
summary {
  cursor: pointer;
  font-size: 13.5px;
}
.list button {
  border: 0;
  background: none;
  padding: 2px 0;
  font: inherit;
  text-align: left;
  color: var(--accent);
  cursor: pointer;
  overflow-wrap: anywhere;
}
.list button:hover {
  text-decoration: underline;
}
</style>

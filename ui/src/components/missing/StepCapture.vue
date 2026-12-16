<script setup lang="ts">
import { isOneOf } from "../../guards";
import { fieldValue } from "../../eventTarget";
import type { ReadingKind } from "../../api/types";
import { computed } from "vue";
import { emptyReading, isModbus, kindOfUnit, useSubmission } from "../../stores/submission";
import { t } from "../../text";
import BusySpinner from "../BusySpinner.vue";

const props = defineProps<{ again?: boolean }>();
const store = useSubmission();
const MAX_READINGS = 50;
const kinds: ReadingKind[] = ["counter", "power", "other"];
const modbus = computed(() => isModbus(store.connection));

/** The hint in an empty name: with Modbus the first two rows ask for power and a meter reading. */
function namePlaceholder(index: number): string {
  if (modbus.value && index < 2) return t(index === 0 ? "missing.capture.name_power" : "missing.capture.name_counter");
  return t("missing.capture.name");
}

const lead = computed(() => {
  if (props.again) return t(modbus.value ? "missing.capture.again_lead_modbus" : "missing.capture.again_lead");
  return t("missing.capture.lead");
});

function setKind(index: number, event: Event): void {
  const row = store.readings[index];
  const kind = fieldValue(event);
  if (row && isOneOf(kinds, kind)) row.kind = kind;
}
</script>

<template>
  <div class="form-stack">
    <h2>{{ t(again ? "missing.capture.again_title" : "missing.capture.title") }}</h2>
    <p class="help">{{ lead }}</p>
    <p v-if="modbus" class="note" data-test="modbus-readings">{{ t("missing.capture.modbus_readings") }}</p>
    <p v-if="store.taken" class="note" role="status" data-test="taken">{{ t("missing.capture.taken", { count: store.taken }) }}</p>
    <p v-if="store.suspect" class="note" role="alert" data-test="suspect">{{ t("missing.capture.suspect") }}</p>
    <fieldset class="group">
      <legend>{{ t("missing.capture.readings") }}</legend>
      <div v-for="(row, index) in store.readings" :key="index" class="row">
        <input
          v-model="row.name"
          maxlength="300"
          :placeholder="namePlaceholder(index)"
          :aria-label="t('missing.capture.name')"
          :data-test="`reading-name-${index}`"
        />
        <input
          v-model="row.value"
          class="data"
          maxlength="300"
          :placeholder="t('missing.capture.value')"
          :aria-label="t('missing.capture.value')"
          :data-test="`reading-value-${index}`"
        />
        <input
          v-model="row.unit"
          class="data"
          maxlength="300"
          :placeholder="t('missing.capture.unit')"
          :aria-label="t('missing.capture.unit')"
          :data-test="`reading-unit-${index}`"
        />
        <select
          :value="row.kind || kindOfUnit(row.unit)"
          :aria-label="t('missing.capture.kind')"
          :data-test="`reading-kind-${index}`"
          @change="setKind(index, $event)"
        >
          <option v-for="kind in kinds" :key="kind" :value="kind">{{ t(`missing.capture.${kind}`) }}</option>
        </select>
      </div>
      <div class="btn-row">
        <button
          class="btn small"
          type="button"
          :disabled="store.readings.length >= MAX_READINGS"
          data-test="add-reading"
          @click="store.readings.push(emptyReading())"
        >
          {{ t("missing.capture.add_reading") }}
        </button>
      </div>
    </fieldset>
    <div class="field">
      <label for="missing-label">{{ t("missing.capture.label") }}</label>
      <input id="missing-label" v-model="store.label" maxlength="300" data-test="capture-label" />
    </div>
    <p v-if="!store.hasReadings && !modbus" class="help" data-test="no-readings">{{ t("missing.capture.no_readings") }}</p>
    <div v-if="store.askReadings && !store.hasReadings" class="note" role="alert" data-test="ask-readings">
      <p>{{ t("missing.capture.ask_readings") }}</p>
      <div class="btn-row">
        <button class="btn small" type="button" :disabled="store.busy" data-test="capture-without-readings" @click="store.captureWithoutReadings()">
          {{ t("missing.capture.without_readings") }}
        </button>
      </div>
    </div>
    <p v-if="store.problem" class="help" data-test="capture-problem">{{ t(`missing.capture.problem_${store.problem}`) }}</p>
    <p v-if="store.busy" class="help working" role="status">
      <BusySpinner />{{ t("missing.capture.running") }}
    </p>
  </div>
</template>

<style scoped>
.row {
  display: grid;
  gap: 8px;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
}
</style>

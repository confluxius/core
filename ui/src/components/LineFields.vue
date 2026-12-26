<script setup lang="ts">
import { t } from "../text";

/** The settings of a serial line as a group; the slot takes a note below them. The baud rate is the typed text: the parent checks it. */
defineProps<{ idPrefix: string }>();
const baudrate = defineModel<string>("baudrate", { required: true });
/** Left out where nobody has to choose it: the field is not shown then. */
const bytesize = defineModel<number>("bytesize");
const parity = defineModel<string>("parity", { required: true });
const stopbits = defineModel<number>("stopbits", { required: true });
</script>

<template>
  <fieldset class="group">
    <legend>{{ t("line.title") }}</legend>
    <div class="line">
      <div class="field">
        <label :for="`${idPrefix}-baudrate`">{{ t("line.baudrate") }}</label>
        <input :id="`${idPrefix}-baudrate`" v-model="baudrate" class="data" inputmode="numeric" autocomplete="off" data-test="baudrate" />
      </div>
      <div v-if="bytesize !== undefined" class="field">
        <label :for="`${idPrefix}-bytesize`">{{ t("line.bytesize") }}</label>
        <select :id="`${idPrefix}-bytesize`" v-model="bytesize" data-test="bytesize">
          <option :value="7">7</option>
          <option :value="8">8</option>
        </select>
      </div>
      <div class="field">
        <label :for="`${idPrefix}-parity`">{{ t("line.parity") }}</label>
        <select :id="`${idPrefix}-parity`" v-model="parity" data-test="parity">
          <option v-for="value in ['N', 'E', 'O']" :key="value" :value="value">{{ t(`line.parity.${value}`) }}</option>
        </select>
      </div>
      <div class="field">
        <label :for="`${idPrefix}-stopbits`">{{ t("line.stopbits") }}</label>
        <select :id="`${idPrefix}-stopbits`" v-model="stopbits" data-test="stopbits">
          <option :value="1">1</option>
          <option :value="2">2</option>
        </select>
      </div>
    </div>
    <slot />
  </fieldset>
</template>

<style scoped>
.line {
  display: grid;
  gap: 8px;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
}
</style>

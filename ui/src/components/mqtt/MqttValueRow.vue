<script setup lang="ts">
import { fieldValue } from "../../eventTarget";
import { computed } from "vue";
import { valueGap, type MqttValue } from "../../stores/mqttDevice";
import { t } from "../../text";

const props = defineProps<{
  value: MqttValue;
  units: string[];
  showGaps: boolean;
  locked: boolean;
  problem?: string;
}>();
const emit = defineEmits<{ update: [value: MqttValue]; remove: [] }>();

const gap = computed(() => props.showGaps && valueGap(props.value));
const text = fieldValue;

function change(part: Partial<MqttValue>): void {
  emit("update", { ...props.value, ...part });
}

function minutes(typed: string): void {
  const parsed = Math.trunc(Number(typed));
  change({ timeout_minutes: Number.isFinite(parsed) ? Math.min(1440, Math.max(0, parsed)) : 0 });
}
</script>

<template>
  <div class="value">
    <label class="field">
      <span>{{ t("mqtt.value.name") }}</span>
      <input :value="value.name" maxlength="80" data-test="value-name" @input="change({ name: text($event) })" />
    </label>
    <label class="field">
      <span>{{ t("mqtt.value.topic") }}</span>
      <input :value="value.topic" maxlength="256" class="data" data-test="value-topic" @input="change({ topic: text($event) })" />
    </label>
    <label class="field">
      <span>{{ t("mqtt.value.path") }}</span>
      <input :value="value.path" maxlength="256" class="data" data-test="value-path" @input="change({ path: text($event) })" />
    </label>
    <label class="field">
      <span>{{ t("mqtt.value.type") }}</span>
      <select :value="value.type" :disabled="locked" data-test="value-type" @change="change({ type: text($event) === 'text' ? 'text' : 'number' })">
        <option value="number">{{ t("mqtt.value.type.number") }}</option>
        <option value="text">{{ t("mqtt.value.type.text") }}</option>
      </select>
    </label>
    <label v-if="value.type === 'number'" class="field">
      <span>{{ t("mqtt.value.unit") }}</span>
      <select :value="value.unit" :disabled="locked" data-test="value-unit" @change="change({ unit: text($event) })">
        <option value="">{{ t("mqtt.value.unit.none") }}</option>
        <option v-for="unit in units" :key="unit" :value="unit">{{ unit }}</option>
      </select>
    </label>
    <label class="field">
      <span>{{ t("mqtt.value.timeout") }}</span>
      <input type="number" min="0" max="1440" :value="value.timeout_minutes" data-test="value-timeout" @change="minutes(text($event))" />
    </label>
    <div class="end">
      <button class="btn small" type="button" data-test="value-remove" @click="emit('remove')">{{ t("mqtt.value.remove") }}</button>
    </div>
    <p v-if="locked" class="help wide">{{ t("mqtt.value.locked") }}</p>
    <p v-if="gap" class="err wide" role="alert">{{ t("mqtt.value.gap") }}</p>
    <p v-if="problem" class="note bad wide" data-test="value-problem">{{ problem }}</p>
  </div>
</template>

<style scoped>
.value {
  display: grid;
  gap: 8px;
  grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr));
  align-items: end;
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 10px 12px;
}
.wide {
  grid-column: 1 / -1;
  margin: 0;
}
</style>

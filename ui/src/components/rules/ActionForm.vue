<script setup lang="ts">
import { computed } from "vue";
import type { OutputItem, OutputKind } from "../../api/types";
import { outputLabel } from "../../stores/automationText";
import type { DeviceRecord } from "../../stores/devices";
import { isReleased } from "../../stores/outputView";
import type { FormAction } from "../../stores/ruleForm";
import { deviceName } from "../../stores/ruleNames";
import { t } from "../../text";

/** One action: which output, and what it does. Every edit is a new object. */
const props = defineProps<{ modelValue: FormAction; outputs: OutputItem[]; devices?: DeviceRecord[] }>();
const emit = defineEmits<{ "update:modelValue": [value: FormAction] }>();

const DO_BY_KIND: Partial<Record<OutputKind, string[]>> = {
  switch: ["on", "off", "pulse"],
  light: ["on", "off", "level"],
  roller: ["up", "down", "stop", "position"],
};
const WITH_VALUE = ["level", "position"];
const DEFAULT_VALUE = 50;

const choices = computed(() => props.outputs.filter((o) => o.kind !== null && o.kind in DO_BY_KIND && o.device_uid));
const current = computed(() =>
  props.outputs.find((o) => o.device_uid === props.modelValue.device && o.key === props.modelValue.output),
);
const gone = computed(() => props.modelValue.device !== "" && current.value === undefined);
const actions = computed(() => (current.value?.kind ? (DO_BY_KIND[current.value.kind] ?? []) : []));
const withValue = computed(() => WITH_VALUE.includes(props.modelValue.do));
/** The output is there but automations cannot switch it (a plain value, or no kind). */
const unsupported = computed(
  () => current.value !== undefined && !(current.value.kind && current.value.kind in DO_BY_KIND),
);
const notReleased = computed(() => current.value !== undefined && !isReleased(current.value));
const asksFirst = computed(
  () => current.value?.settings.confirm === true && props.modelValue.do !== "stop",
);

function chosen(raw: string): void {
  const [device, ...rest] = raw.split("|");
  const key = rest.join("|");
  const output = props.outputs.find((o) => o.device_uid === device && o.key === key);
  if (!output?.kind) return;
  const allowed = DO_BY_KIND[output.kind] ?? [];
  const keep = allowed.includes(props.modelValue.do);
  const next = keep ? props.modelValue.do : (allowed[0] ?? "");
  emit("update:modelValue", {
    device: device ?? "",
    output: key,
    do: next,
    value: WITH_VALUE.includes(next) ? (props.modelValue.value ?? DEFAULT_VALUE) : null,
  });
}

function action(next: string): void {
  emit("update:modelValue", {
    ...props.modelValue,
    do: next,
    value: WITH_VALUE.includes(next) ? (props.modelValue.value ?? DEFAULT_VALUE) : null,
  });
}

function value(text: string): void {
  if (text.trim() === "") {
    emit("update:modelValue", { ...props.modelValue, value: null });
    return;
  }
  const n = Math.trunc(Number(text));
  const clamped = Number.isFinite(n) ? Math.min(100, Math.max(0, n)) : 0;
  emit("update:modelValue", { ...props.modelValue, value: clamped });
}
</script>

<template>
  <div class="fields">
    <label class="field">
      <span>{{ t("automations.editor.field.output") }}</span>
      <select
        :value="current ? `${current.device_uid}|${current.key}` : ''"
        data-test="action-output"
        @change="chosen(($event.target as HTMLSelectElement).value)"
      >
        <option value="" disabled>{{ t("automation.output.choose") }}</option>
        <option v-for="o in choices" :key="`${o.device_uid}|${o.key}`" :value="`${o.device_uid}|${o.key}`">
          {{ outputLabel(o) }} ({{ deviceName(o.device_uid, devices ?? []) || o.device_key }})
        </option>
      </select>
    </label>
    <p v-if="choices.length === 0" class="note" data-test="action-none">{{ t("automations.editor.field.output_none") }}</p>
    <p v-if="unsupported" class="note warn" data-test="action-unsupported">{{ t("automations.editor.field.output_unsupported") }}</p>
    <p v-if="gone" class="note warn" data-test="action-gone">{{ t("automations.editor.field.output_gone") }}</p>

    <template v-if="current">
      <label class="field">
        <span>{{ t("automations.editor.field.do") }}</span>
        <select :value="modelValue.do" data-test="action-do" @change="action(($event.target as HTMLSelectElement).value)">
          <option value="" disabled>{{ t("automations.editor.field.do_choose") }}</option>
          <option v-for="a in actions" :key="a" :value="a">{{ t(`automations.editor.do.${a}`) }}</option>
        </select>
      </label>
      <label v-if="withValue" class="field">
        <span>{{ t("automations.editor.field.value") }}</span>
        <input
          type="number"
          min="0"
          max="100"
          :value="modelValue.value ?? ''"
          data-test="action-value"
          @input="value(($event.target as HTMLInputElement).value)"
        />
      </label>
      <p v-if="notReleased" class="note warn" data-test="warn-not-released">{{ t("automations.editor.warn.not_released") }}</p>
      <p v-if="asksFirst" class="note warn" data-test="warn-confirm">{{ t("automations.editor.warn.confirm") }}</p>
    </template>
  </div>
</template>

<style scoped>
.fields {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
</style>

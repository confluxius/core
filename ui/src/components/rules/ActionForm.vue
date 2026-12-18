<script setup lang="ts">
import { computed } from "vue";
import type { OutputItem, OutputKind } from "../../api/types";
import { outputLabel } from "../../stores/automationText";
import type { DeviceRecord, EntityRecord } from "../../stores/devices";
import { isReleased, refusalOf, valueControlOf, type ValueControl } from "../../stores/outputView";
import type { FormOutputAction } from "../../stores/ruleForm";
import { deviceName } from "../../stores/ruleNames";
import { t } from "../../text";

/** One action: which output, and what it does. Every edit is a new object. */
const props = defineProps<{
  modelValue: FormOutputAction;
  outputs: OutputItem[];
  devices?: DeviceRecord[];
  entities?: EntityRecord[];
}>();
const emit = defineEmits<{ "update:modelValue": [value: FormOutputAction] }>();

const DO_BY_KIND: Partial<Record<OutputKind, string[]>> = {
  switch: ["on", "off", "pulse"],
  light: ["on", "off", "level"],
  roller: ["up", "down", "stop", "position"],
  value: ["set"],
};
const WITH_VALUE = new Set(["level", "position"]);
const DEFAULT_VALUE = 50;

const controlOf = (o: OutputItem): ValueControl | null => valueControlOf(o, props.entities ?? [], null);
/** The value of an output is set, so it needs the limits the platform reports. */
const operable = (o: OutputItem): boolean =>
  o.kind !== null && o.kind in DO_BY_KIND && (o.kind !== "value" || controlOf(o) !== null);
/** What an action starts with: the ones that need a value get a default, but a setpoint is never preset. */
function startValue(next: string): number | null {
  return WITH_VALUE.has(next) ? (props.modelValue.value ?? DEFAULT_VALUE) : null;
}

const choices = computed(() => props.outputs.filter((o) => operable(o) && o.device_uid));
const control = computed(() => (current.value && props.modelValue.do === "set" ? controlOf(current.value) : null));
const refusal = computed(() => {
  const given = props.modelValue.value;
  return control.value && given !== null ? refusalOf(control.value, String(given)) : null;
});
const current = computed(() =>
  props.outputs.find((o) => o.device_uid === props.modelValue.device && o.key === props.modelValue.output),
);
const gone = computed(() => props.modelValue.device !== "" && current.value === undefined);
const actions = computed(() => (current.value?.kind ? (DO_BY_KIND[current.value.kind] ?? []) : []));
const withValue = computed(() => WITH_VALUE.has(props.modelValue.do));
/** The output is there but automations cannot switch it (a plain value, or no kind). */
const unsupported = computed(() => current.value !== undefined && !operable(current.value));
const notReleased = computed(() => current.value !== undefined && !isReleased(current.value));
const asksFirst = computed(
  () => current.value?.settings.confirm === true && props.modelValue.do !== "stop",
);

/** The text of the select or input an event came from. */
function fieldText(event: Event): string {
  const field = event.target;
  return field instanceof HTMLSelectElement || field instanceof HTMLInputElement ? field.value : "";
}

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
    value: startValue(next),
  });
}

function action(next: string): void {
  emit("update:modelValue", {
    ...props.modelValue,
    do: next,
    value: startValue(next),
  });
}

function setValue(text: string): void {
  const n = Number(text);
  emit("update:modelValue", { ...props.modelValue, value: text.trim() === "" || !Number.isFinite(n) ? null : n });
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
        @change="chosen(fieldText($event))"
      >
        <option value="" disabled>{{ t("automation.output.choose") }}</option>
        <option v-for="o in choices" :key="`${o.device_uid}|${o.key}`" :value="`${o.device_uid}|${o.key}`">
          {{ outputLabel(o, entities ?? []) }} ({{ deviceName(o.device_uid, devices ?? []) || o.device_key }})
        </option>
      </select>
    </label>
    <p v-if="choices.length === 0" class="note" data-test="action-none">{{ t("automations.editor.field.output_none") }}</p>
    <p v-if="unsupported" class="note warn" data-test="action-unsupported">{{ t("automations.editor.field.output_unsupported") }}</p>
    <p v-if="gone" class="note warn" data-test="action-gone">{{ t("automations.editor.field.output_gone") }}</p>

    <template v-if="current">
      <label class="field">
        <span>{{ t("automations.editor.field.do") }}</span>
        <select :value="modelValue.do" data-test="action-do" @change="action(fieldText($event))">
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
          @input="value(fieldText($event))"
        />
      </label>
      <template v-if="control">
        <label class="field">
          <span>{{ t("automations.editor.field.set_value") }}{{ control.unit ? ` (${control.unit})` : "" }}</span>
          <select
            v-if="control.kind === 'choice'"
            :value="modelValue.value === null ? '' : String(modelValue.value)"
            data-test="action-set"
            @change="setValue(fieldText($event))"
          >
            <option v-if="modelValue.value === null" value="" disabled>{{ t("automations.editor.field.set_choose") }}</option>
            <option v-for="o in control.options" :key="o.value" :value="o.value">{{ o.label }}</option>
          </select>
          <input
            v-else
            type="number"
            :min="control.min"
            :max="control.max"
            :step="control.step ?? 'any'"
            :value="modelValue.value ?? ''"
            data-test="action-set"
            @input="setValue(fieldText($event))"
          />
        </label>
        <p v-if="refusal" class="note warn" data-test="action-set-hint">
          {{ t(`outputs.value.hint.${refusal}`, { min: control.min, max: control.max, step: control.step ?? "" }) }}
        </p>
      </template>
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

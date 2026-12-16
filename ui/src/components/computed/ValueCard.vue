<script setup lang="ts">
import { isOneOf } from "../../guards";
import { fieldValue } from "../../eventTarget";
import { computed } from "vue";
import type { CatalogReply } from "../../api/types";
import type { CardResult } from "../../stores/computedCheck";
import {
  gaps, MAX_INPUTS, MAX_NAME, needsJumpWarning, nextInputName,
  type Behavior, type InputDraft, type ValueDraft,
} from "../../stores/computedDraft";
import type { SourceOption } from "../../stores/computedSources";
import { t } from "../../text";
import FindingList from "./FindingList.vue";
import FormulaField from "./FormulaField.vue";
import { shownNumber } from "./numbers";
import SourcePicker from "./SourcePicker.vue";

const props = defineProps<{
  value: ValueDraft;
  /** The value as saved, if it is. */
  before?: ValueDraft;
  open: boolean;
  /** Class, unit and counter kind are fixed. */
  locked: boolean;
  catalog: CatalogReply;
  sources: SourceOption[];
  result?: CardResult;
  /** After a try to save: say what is not filled in. */
  showGaps: boolean;
}>();
const emit = defineEmits<{ "update:value": [value: ValueDraft]; toggle: []; copy: []; remove: [] }>();

const BEHAVIORS: Behavior[] = ["measurement", "total_increasing", "total_resetting"];
/** The fields that show their findings beside them. */
const PLACED = new Set(["name", "measurement_class", "unit", "value_behavior", "formula"]);

const id = (part: string) => `cv-${props.value.key}-${part}`;
function change(patch: Partial<ValueDraft>): void {
  emit("update:value", { ...props.value, ...patch });
}

function classText(key: string): string {
  const text = t(`computed.class.${key}`);
  return text === `computed.class.${key}` ? key : text;
}
function unitText(unit: string): string {
  return unit === "" ? t("computed.card.no_unit") : unit;
}
const invalid = (text: string) => t("computed.card.invalid", { choice: text });

function unitsOf(measurementClass: string): string[] {
  const found = props.catalog.measurement_classes.find((c) => c.key === measurementClass);
  return found?.units ?? ["", ...props.catalog.units];
}
const knownClass = computed(() => props.catalog.measurement_classes.find((c) => c.key === props.value.measurement_class));
const classes = computed(() => {
  const keys = props.catalog.measurement_classes.map((c) => ({ key: c.key, text: classText(c.key) }));
  const current = props.value.measurement_class;
  return knownClass.value ? keys : [...keys, { key: current, text: invalid(classText(current)) }];
});
const units = computed(() => {
  const allowed = unitsOf(props.value.measurement_class);
  const offered = allowed.map((unit) => ({ unit, text: unitText(unit) }));
  const current = props.value.unit;
  return allowed.includes(current) ? offered : [...offered, { unit: current, text: invalid(unitText(current)) }];
});
const counter = computed(() => props.value.value_behavior !== "measurement");
/** Asked only where a counter is possible, or where one is set that is not. */
const showBehavior = computed(() => knownClass.value?.counter === true || counter.value);

function setBehavior(text: string): void {
  if (isOneOf(BEHAVIORS, text)) change({ value_behavior: text });
}

function setClass(measurementClass: string): void {
  const allowed = unitsOf(measurementClass);
  const found = props.catalog.measurement_classes.find((c) => c.key === measurementClass);
  change({
    measurement_class: measurementClass,
    unit: allowed.includes(props.value.unit) ? props.value.unit : (allowed[0] ?? ""),
    value_behavior: found?.counter ? props.value.value_behavior : "measurement",
  });
}
function setInput(row: number, patch: Partial<InputDraft>): void {
  change({ inputs: props.value.inputs.map((input, n) => (n === row ? { ...input, ...patch } : input)) });
}
function addInput(): void {
  change({
    inputs: [...props.value.inputs, { name: nextInputName(props.value.inputs), source: "", replacement: "", rest: {} }],
  });
}
function removeInput(row: number): void {
  change({ inputs: props.value.inputs.filter((_, n) => n !== row) });
}
const names = computed(() => props.value.inputs.map((i) => i.name).filter((name) => name !== ""));

const missing = computed(() => (props.showGaps ? gaps(props.value) : []));
function gapText(field: string, row: number | null = null): string {
  return missing.value
    .filter((g) => g.field === field && g.input === row)
    .map((g) => t(`computed.gap.${g.code}`))
    .join(" ");
}
const findings = computed(() => props.result?.findings ?? []);
const at = (field: string) => findings.value.filter((f) => f.field === field);
const atRow = (row: number) => findings.value.filter((f) => f.field === "inputs" && f.inputRow === row);
/** What has no place of its own on the card. */
const elsewhere = computed(() =>
  findings.value.filter(
    (f) =>
      !PLACED.has(f.field ?? "") &&
      !(f.field === "inputs" && f.inputRow !== null && f.inputRow < props.value.inputs.length) ||
      (f.field === "value_behavior" && !showBehavior.value),
  ),
);
const attention = computed(
  () => missing.value.length > 0 || findings.value.some((f) => f.severity === "error"),
);

function sourceText(name: string): string {
  const input = props.value.inputs.find((i) => i.name === name);
  const option = props.sources.find((o) => o.uid === input?.source);
  return option ? `${option.device} · ${option.name}` : t("computed.preview.input", { name });
}
const previewText = computed(() => {
  const preview = props.result?.preview;
  if (!preview) return t("computed.preview.none");
  if (preview.value !== null) return shownNumber(preview.value, props.value.unit);
  const reason = preview.reason;
  if (!reason) return t("computed.preview.none");
  const sources = reason.names.map(sourceText).join(", ");
  if (reason.code === "waiting" && reason.names.length > 0) {
    return t(reason.names.length === 1 ? "computed.preview.waiting.one" : "computed.preview.waiting.many", { sources });
  }
  if (reason.code === "source_missing" && reason.names.length > 0) {
    return t("computed.preview.source_missing", { sources });
  }
  return reason.message;
});
const incomplete = computed(() => props.result?.preview?.incomplete === true);
const jump = computed(() => needsJumpWarning(props.value, props.before, props.locked));
</script>

<template>
  <section class="value-card" :data-test="`card-${value.key}`">
    <button class="head" type="button" :aria-expanded="open ? 'true' : 'false'" data-test="card-head" @click="emit('toggle')">
      <b>{{ value.name || t("computed.value.unnamed") }}</b>
      <span v-if="!open" class="summary" data-test="card-summary">
        {{ previewText }}<template v-if="incomplete"> · {{ t("devices.value.incomplete") }}</template>
      </span>
      <span v-if="!open && attention" class="attention" data-test="card-attention">{{ t("computed.card.attention") }}</span>
    </button>

    <div v-if="open" class="body">
      <div class="field">
        <label :for="id('name')">{{ t("computed.card.name") }}</label>
        <input
          :id="id('name')"
          :value="value.name"
          :maxlength="MAX_NAME"
          autocomplete="off"
          :aria-invalid="gapText('name') || at('name').length ? 'true' : undefined"
          data-test="value-name"
          @input="change({ name: fieldValue($event) })"
        />
        <span v-if="gapText('name')" class="err" role="alert" data-test="gap-name">{{ gapText("name") }}</span>
        <FindingList v-if="at('name').length" :findings="at('name')" data-test="findings-name" />
      </div>

      <div class="kinds">
        <div class="field">
          <label :for="id('class')">{{ t("computed.card.class") }}</label>
          <select :id="id('class')" :value="value.measurement_class" :disabled="locked" data-test="value-class" @change="setClass(fieldValue($event))">
            <option v-for="choice in classes" :key="choice.key" :value="choice.key">{{ choice.text }}</option>
          </select>
          <FindingList v-if="at('measurement_class').length" :findings="at('measurement_class')" data-test="findings-measurement_class" />
        </div>
        <div class="field">
          <label :for="id('unit')">{{ t("computed.card.unit") }}</label>
          <select :id="id('unit')" :value="value.unit" :disabled="locked" data-test="value-unit" @change="change({ unit: fieldValue($event) })">
            <option v-for="choice in units" :key="choice.unit" :value="choice.unit">{{ choice.text }}</option>
          </select>
          <FindingList v-if="at('unit').length" :findings="at('unit')" data-test="findings-unit" />
        </div>
        <div v-if="showBehavior" class="field">
          <label :for="id('behavior')">{{ t("computed.card.behavior") }}</label>
          <select :id="id('behavior')" :value="value.value_behavior" :disabled="locked" data-test="value-behavior" @change="setBehavior(fieldValue($event))">
            <option v-for="behavior in BEHAVIORS" :key="behavior" :value="behavior">{{ t(`computed.behavior.${behavior}`) }}</option>
          </select>
          <FindingList v-if="at('value_behavior').length" :findings="at('value_behavior')" data-test="findings-value_behavior" />
        </div>
      </div>
      <p v-if="locked" class="help" data-test="value-fixed">{{ t("computed.card.fixed") }}</p>

      <fieldset class="inputs">
        <legend>{{ t("computed.card.inputs") }}</legend>
        <p class="help">{{ t("computed.card.inputs.help") }}</p>
        <div v-for="(input, row) in value.inputs" :key="row" class="input-row">
          <div class="field short">
            <label :for="id(`iname-${row}`)">{{ t("computed.card.input.name") }}</label>
            <input :id="id(`iname-${row}`)" class="data" :value="input.name" maxlength="32" autocomplete="off" autocapitalize="off" spellcheck="false" :data-test="`input-name-${row}`" @input="setInput(row, { name: fieldValue($event) })" />
          </div>
          <div class="field">
            <label :for="id(`source-${row}`)">{{ t("computed.card.input.source") }}</label>
            <SourcePicker :id="id(`source-${row}`)" :model-value="input.source" :options="sources" :label="t('computed.card.input.source')" @update:model-value="setInput(row, { source: $event })" />
          </div>
          <div class="field replacement">
            <label :for="id(`replacement-${row}`)">{{ t("computed.card.input.replacement") }}</label>
            <input :id="id(`replacement-${row}`)" :value="input.replacement" :disabled="counter" inputmode="decimal" autocomplete="off" :data-test="`input-replacement-${row}`" @input="setInput(row, { replacement: fieldValue($event) })" />
            <button v-if="counter && input.replacement !== ''" class="btn small" type="button" :data-test="`input-replacement-remove-${row}`" @click="setInput(row, { replacement: '' })">
              {{ t("computed.card.input.replacement.remove") }}
            </button>
          </div>
          <button class="btn small remove" type="button" :aria-label="t('computed.card.input.remove.for', { name: input.name })" :data-test="`input-remove-${row}`" @click="removeInput(row)">
            {{ t("computed.card.input.remove") }}
          </button>
          <span v-if="gapText('inputs', row)" class="err below" role="alert" :data-test="`gap-input-${row}`">{{ gapText("inputs", row) }}</span>
          <FindingList v-if="atRow(row).length" class="below" :findings="atRow(row)" :data-test="`findings-input-${row}`" />
        </div>
        <p v-if="counter" class="help">{{ t("computed.card.input.replacement.counter") }}</p>
        <button class="btn small" type="button" :disabled="value.inputs.length >= MAX_INPUTS" data-test="input-add" @click="addInput">
          {{ t("computed.card.input.add") }}
        </button>
      </fieldset>

      <FormulaField :id="id('formula')" :model-value="value.formula" :names="names" :invalid="!!gapText('formula') || at('formula').some((f) => f.severity === 'error')" @update:model-value="change({ formula: $event })" />
      <span v-if="gapText('formula')" class="err" role="alert" data-test="gap-formula">{{ gapText("formula") }}</span>
      <FindingList v-if="at('formula').length" :findings="at('formula')" data-test="findings-formula" />

      <p class="preview" role="status" data-test="value-preview">
        <span class="label">{{ t("computed.preview.title") }}</span>
        {{ previewText }}
        <span v-if="incomplete" class="partial" :title="t('devices.value.incomplete.help')">{{ t("devices.value.incomplete") }}</span>
      </p>
      <p v-if="jump" class="note" data-test="value-jump">{{ t("computed.card.jump") }}</p>
      <FindingList v-if="elsewhere.length" :findings="elsewhere" data-test="findings-card" />

      <div class="buttons">
        <button class="btn small" type="button" data-test="value-copy" @click="emit('copy')">{{ t("computed.card.copy") }}</button>
        <button class="btn small" type="button" data-test="value-remove" @click="emit('remove')">{{ t("computed.card.remove") }}</button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.value-card {
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-2);
}
.head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 14px;
  width: 100%;
  min-height: 3rem;
  padding: 12px 16px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.head b {
  overflow-wrap: anywhere;
}
.summary {
  font: 13px var(--font-data);
  color: var(--fg-dim);
  overflow-wrap: anywhere;
}
.attention {
  font-size: 12.5px;
  color: var(--bad);
  font-weight: 600;
}
.body {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 0 16px 16px;
}
.kinds {
  display: grid;
  gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr));
  align-items: start;
}
.inputs {
  margin: 0;
  padding: 10px 12px 12px;
}
.input-row {
  display: grid;
  grid-template-columns: 6rem minmax(0, 1fr) 9rem auto;
  gap: 8px 10px;
  align-items: start;
  padding: 10px 0;
  border-top: 1px solid var(--line);
}
.input-row .remove {
  align-self: end;
}
.below {
  grid-column: 1 / -1;
}
.preview {
  margin: 0;
  font: 600 16px var(--font-data);
  overflow-wrap: anywhere;
}
.preview .label {
  display: block;
  font: 600 12px var(--font-ui);
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--fg-dim);
}
.partial {
  font: 400 12px var(--font-ui);
  color: var(--warn);
  margin-left: 8px;
}
.note {
  margin: 0;
}
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

/* phone: the parts of an input stand under each other */
@media (max-width: 760px) {
  .input-row {
    grid-template-columns: minmax(0, 1fr);
  }
  .input-row .remove {
    justify-self: start;
  }
}
</style>

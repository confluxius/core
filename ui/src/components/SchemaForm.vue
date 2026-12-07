<script setup lang="ts">
import { computed, nextTick, ref } from "vue";
import type { SetupField } from "../api/types";
import { language, t } from "../text";
import { valueOf as valueFor, visibleFields } from "./fieldVisibility";
import { looksLikeThousands, numberProblem, rangeChoices } from "./numberFields";

const props = defineProps<{
  fields: SetupField[];
  modelValue: Record<string, unknown>;
  errors?: Record<string, string>;
  /** Names of the secret fields that hold a value. When given (the dialog of an existing device),
   *  a secret field shows "set" / "not set" and a button to change it instead of an input. */
  secretsSet?: string[];
}>();
const emit = defineEmits<{ "update:modelValue": [value: Record<string, unknown>] }>();

const visible = computed(() => visibleFields(props.fields, props.modelValue));
/** The secret fields whose input is open. */
const changing = ref<string[]>([]);
const root = ref<HTMLElement | null>(null);

function valueOf(name: string): unknown {
  return valueFor(props.fields, props.modelValue, name);
}

function withStatus(field: SetupField): boolean {
  return field.secret && props.secretsSet !== undefined;
}
/** The input of the secret opens: the keyboard goes there at once. */
async function changeSecret(field: SetupField): Promise<void> {
  if (!changing.value.includes(field.name)) changing.value = [...changing.value, field.name];
  await nextTick();
  root.value?.querySelector<HTMLInputElement>(`#sf-${field.name}`)?.focus();
}
/** Whether the field shows a control with the id `sf-<name>` (a secret with a status does not). */
function hasControl(field: SetupField): boolean {
  return !withStatus(field) || changing.value.includes(field.name);
}
function discardSecret(field: SetupField): void {
  changing.value = changing.value.filter((name) => name !== field.name);
  set(field.name, undefined);
}

/** The text as typed, per field: "7," already means 7, and writing "7" back would eat the comma. */
const drafts = ref<Record<string, string>>({});

function isNumber(field: SetupField): boolean {
  return field.kind === "integer" || field.kind === "number";
}

/** What the list of a whole number with few values shows: the entry, or else the default. */
function picked(field: SetupField): string {
  return String(valueOf(field.name) ?? "");
}

/** A value outside the range stays in the list: nothing is replaced unseen. */
function listed(field: SetupField, choices: number[]): string[] {
  const all = choices.map(String);
  const now = picked(field);
  return now !== "" && !all.includes(now) ? [...all, now] : all;
}

/** An entry as the plugin explains it. */
function entryText(field: SetupField, entry: string): string {
  return field.choice_labels?.[entry] || entry;
}

/** Whether "nothing" is a choice: without a default there has to be a way to say it. */
function mayBeEmpty(field: SetupField): boolean {
  return field.default === null && (!field.required || picked(field) === "");
}

function shown(field: SetupField): string {
  const value = props.modelValue[field.name];
  const draft = drafts.value[field.name];
  // both kinds of numbers: writing "1" back for a typed "1," would turn "1,7" into 17
  if (isNumber(field) && draft !== undefined && typed(field, draft) === value) return draft;
  return value === undefined || value === null ? "" : String(value);
}

function set(name: string, value: unknown): void {
  const next = { ...props.modelValue };
  if (value === undefined) delete next[name];
  else next[name] = value;
  emit("update:modelValue", next);
}

/** A number as typed: `1,5` is 1.5; empty is no value; text that is no number stays as typed. */
function typed(field: SetupField, text: string): unknown {
  const trimmed = text.trim();
  if (trimmed === "") return undefined;
  if (field.kind === "string" || field.kind === "choice") return text;
  const parsed = Number(trimmed.replace(",", "."));
  if (!Number.isFinite(parsed)) return text;
  // "5.000" is no 5: in a whole number field a dot or comma that leaves a whole number stays text
  if (field.kind === "integer" && /[.,]/.test(trimmed) && Number.isInteger(parsed)) return text;
  // not cut to a whole number: the hint says it, and the platform refuses it
  return parsed;
}

function onInput(field: SetupField, event: Event): void {
  const text = (event.target as HTMLInputElement | HTMLSelectElement).value;
  drafts.value[field.name] = text;
  set(field.name, typed(field, text));
}

function onCheck(field: SetupField, event: Event): void {
  set(field.name, (event.target as HTMLInputElement).checked);
}

/** What the platform found at the field. */
function found(field: SetupField): string | undefined {
  return props.errors?.[field.name];
}

/** A number as the hints name it: the language's decimal sign, no grouping. */
function written(value: number): string {
  return new Intl.NumberFormat(language.value, { useGrouping: false, maximumFractionDigits: 6 }).format(value);
}

/** How a typed "5.000" was read, in German. Only said: `48.208` is how a latitude is typed. */
function readAs(field: SetupField): string | undefined {
  const draft = drafts.value[field.name];
  const value = props.modelValue[field.name];
  if (language.value !== "de" || field.kind !== "number" || error(field)) return undefined;
  if (draft === undefined || typeof value !== "number" || typed(field, draft) !== value) return undefined;
  return looksLikeThousands(draft) ? t("form.number.read_as", { value: written(value) }) : undefined;
}

/** What is wrong with the number as it stands. */
function hint(field: SetupField): string | undefined {
  const problem = numberProblem(field, props.modelValue[field.name]);
  if (!problem) return undefined;
  return t(
    problem.key,
    Object.fromEntries(Object.entries(problem.params).map(([name, bound]) => [name, written(bound)])),
  );
}

function error(field: SetupField): string | undefined {
  return found(field) ?? hint(field);
}

function describedBy(field: SetupField): string | undefined {
  const ids = [
    field.help ? `sf-help-${field.name}` : "",
    error(field) ? `sf-error-${field.name}` : "",
    readAs(field) ? `sf-read-${field.name}` : "",
  ];
  return ids.filter(Boolean).join(" ") || undefined;
}
</script>

<template>
  <div ref="root" class="schema-form">
    <div v-for="field in visible" :key="field.name" class="field" :class="{ check: field.kind === 'boolean' }">
      <label :id="`sf-label-${field.name}`" :for="hasControl(field) ? `sf-${field.name}` : undefined">
        {{ field.label || field.name }}
        <span v-if="field.required" class="req" data-test="required" :title="t('wizard.required')">*</span>
      </label>
      <select
        v-if="field.kind === 'choice'"
        :id="`sf-${field.name}`"
        :value="shown(field)"
        :aria-required="field.required ? 'true' : undefined"
        :aria-invalid="error(field) ? 'true' : undefined"
        :aria-describedby="describedBy(field)"
        @change="onInput(field, $event)"
      >
        <option v-for="choice in field.choices" :key="choice" :value="choice">{{ entryText(field, choice) }}</option>
      </select>
      <select
        v-else-if="rangeChoices(field)"
        :id="`sf-${field.name}`"
        :value="picked(field)"
        :aria-required="field.required ? 'true' : undefined"
        :aria-invalid="error(field) ? 'true' : undefined"
        :aria-describedby="describedBy(field)"
        @change="onInput(field, $event)"
      >
        <option v-if="mayBeEmpty(field)" value="">–</option>
        <option v-for="choice in listed(field, rangeChoices(field) ?? [])" :key="choice" :value="choice">
          {{ entryText(field, choice) }}
        </option>
      </select>
      <input
        v-else-if="field.kind === 'boolean'"
        :id="`sf-${field.name}`"
        type="checkbox"
        :checked="valueOf(field.name) === true"
        :aria-invalid="error(field) ? 'true' : undefined"
        @change="onCheck(field, $event)"
      />
      <div
        v-else-if="withStatus(field) && !changing.includes(field.name)"
        class="secret"
        role="group"
        :aria-labelledby="`sf-label-${field.name}`"
      >
        <span :data-test="`secret-state-${field.name}`">
          {{ secretsSet?.includes(field.name) ? t("devices.edit.secret.set") : t("devices.edit.secret.unset") }}
        </span>
        <button
          class="btn"
          type="button"
          :aria-label="t('devices.edit.secret.change.for', { name: field.label || field.name })"
          :data-test="`secret-change-${field.name}`"
          @click="changeSecret(field)"
        >
          {{ t("devices.edit.secret.change") }}
        </button>
      </div>
      <input
        v-else
        :id="`sf-${field.name}`"
        :type="field.secret ? 'password' : 'text'"
        :inputmode="field.kind === 'number' ? 'decimal' : field.kind === 'integer' ? 'numeric' : undefined"
        :value="shown(field)"
        autocomplete="off"
        :aria-required="field.required ? 'true' : undefined"
        :aria-invalid="error(field) ? 'true' : undefined"
        :aria-describedby="describedBy(field)"
        @input="onInput(field, $event)"
      />
      <button
        v-if="withStatus(field) && changing.includes(field.name)"
        class="btn"
        type="button"
        :data-test="`secret-discard-${field.name}`"
        @click="discardSecret(field)"
      >
        {{ t("devices.edit.secret.discard") }}
      </button>
      <span v-if="field.help" :id="`sf-help-${field.name}`" class="help" :data-test="`help-${field.name}`">{{ field.help }}</span>
      <span
        v-if="found(field)"
        :id="`sf-error-${field.name}`"
        class="err"
        role="alert"
        :data-test="`error-${field.name}`"
      >{{ found(field) }}</span>
      <!-- there before it has anything to say: otherwise the first hint is often not read out -->
      <span v-if="isNumber(field)" class="live" role="status" :data-test="`live-${field.name}`">
        <span
          v-if="!found(field) && hint(field)"
          :id="`sf-error-${field.name}`"
          class="err"
          :data-test="`error-${field.name}`"
        >{{ hint(field) }}</span>
        <span
          v-else-if="readAs(field)"
          :id="`sf-read-${field.name}`"
          class="help"
          :data-test="`read-as-${field.name}`"
        >{{ readAs(field) }}</span>
      </span>
    </div>
  </div>
</template>

<style scoped>
.schema-form {
  display: grid;
  gap: 14px;
  grid-template-columns: minmax(0, 1fr);
}
.req {
  color: var(--bad);
  margin-left: 2px;
}
.err {
  color: var(--bad);
  font-size: 12.5px;
}
/* empty, it takes no room and no gap, and stays a live region */
.live:empty {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
}
.secret {
  display: flex;
  gap: 10px;
  align-items: center;
}
/* yes or no in one line, the box before its name; help and findings below, over the whole width */
.field.check {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  column-gap: 8px;
}
.field.check > * {
  grid-column: 1 / -1;
}
.field.check > input {
  grid-area: 1 / 1;
  width: 1.1rem;
  height: 1.1rem;
  min-width: 0;
  min-height: 0;
  padding: 0;
  margin: 0;
}
.field.check > label {
  grid-area: 1 / 2;
  cursor: pointer;
}
</style>

<script setup lang="ts">
import { issuesOf } from "../guards";
import { asText } from "../asText";
import { computed, nextTick, ref } from "vue";
import { RouterLink, useRouter } from "vue-router";
import { ApiError } from "../api/client";
import type { Choice, ExportsReply, ExportTarget, OutputsReply, SetupField } from "../api/types";
import { useDevices, type DeviceView } from "../stores/devices";
import { exportError } from "../stores/exportErrors";
import { readWithExports } from "../stores/exportPair";
import { deviceChange, holdsChange, settlePicks } from "../stores/exportSelection";
import { draftOf, outputsChange, type OutputDraft } from "../stores/outputDraft";
import { useSession } from "../stores/session";
import { t, translateIssue } from "../text";
import BusySpinner from "./BusySpinner.vue";
import DisplayChooser from "./DisplayChooser.vue";
import SendTo from "./exports/SendTo.vue";
import { visibleFields } from "./fieldVisibility";
import OutputSettings from "./OutputSettings.vue";
import RestartButton from "./RestartButton.vue";
import RoleChooser from "./RoleChooser.vue";
import { rolePoints } from "./roles";
import SchemaForm from "./SchemaForm.vue";

const props = defineProps<{ device: DeviceView }>();

interface Details {
  id: string;
  display?: Record<string, string[]>;
  /** The configuration version the details were read at: the base of a change. */
  revision: number | null;
  plugin: string;
  title?: string;
  address: string | number | null;
  entities: Record<string, { role?: string }>;
  /** The stored settings without any secret, and the names of the secret fields that hold one. */
  settings?: Record<string, unknown>;
  secrets_set?: string[];
}
interface Reply {
  restart_required?: boolean;
  revision?: number;
}

/** The kinds SchemaForm can show; a field of another kind (a group, a list) is left out. */
const SETTING_KINDS = new Set(["string", "integer", "number", "boolean", "choice"]);

const devices = useDevices();
const session = useSession();
const router = useRouter();
const mode = ref<"none" | "remove" | "edit" | "sendto" | "outputs">("none");
/** The targets the dialog offers; null: they could not be read for the version of the dialog. */
const sendTargets = ref<ExportTarget[] | null>(null);
const sendRevision = ref<number | null>(null);
const sendPicks = ref<Record<string, Choice>>({});
const busy = ref(false);
const failure = ref<string | null>(null);
const details = ref<Details | null>(null);
const address = ref("");
const title = ref("");
const roles = ref<Record<string, string>>({});
const initialRoles = ref<Record<string, string>>({});
const selection = ref<string[]>([]);
const resetDisplay = ref(false);
const restartNeeded = ref(false);
// The settings of the plugin. Kept only while the dialog is open: a typed secret lives here and
// nowhere else, and is dropped when the dialog closes or the change was saved.
const formFields = ref<SetupField[]>([]);
const settingsValue = ref<Record<string, unknown>>({});
const initialSettings = ref<Record<string, unknown>>({});
const secretsSet = ref<string[]>([]);
const settingErrors = ref<Record<string, string>>({});
const dialog = ref<HTMLElement | null>(null);
// The release of the outputs ("Schalten"). Only an operator reads and changes them; null: not read.
const outputDrafts = ref<OutputDraft[] | null>(null);
const outputBase = ref<OutputDraft[]>([]);
const outputErrors = ref<Record<string, string>>({});
const outputsUnreadable = ref(false);

const isOperator = computed(() => session.role === "operator");
/** The outputs of a device from the configuration file: shown, never changed here. */
const yamlOutputs = computed(() => devices.outputsOf(props.device.uid).map((o) => draftOf(o, devices.entitiesOf(props.device.uid))));
const canViewOutputs = computed(
  () => isOperator.value && !props.device.editable && Boolean(props.device.instance) && yamlOutputs.value.length > 0,
);

const instance = computed(() => props.device.instance ?? "");
const points = computed(() => rolePoints(devices.entitiesOf(props.device.uid)));

function sameList(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((x, i) => x === b[i]);
}

function explain(caught: unknown): string {
  if (!(caught instanceof ApiError)) throw caught;
  if (caught.code === "stale_revision") return t("devices.action.error.stale");
  if (caught.code === "stop_failed") return t("devices.action.error.stop_failed");
  if (caught.code === "start_failed") {
    return t(caught.body.rolled_back === true ? "devices.action.error.rolled_back" : "devices.action.error.restart_needed");
  }
  const key = `devices.action.error.${caught.code}`;
  const text = t(key);
  return text === key ? t("devices.action.error.other") : text;
}

const readExports = () => session.api.get<ExportsReply>("/api/v1/exports");
const exportsChange = () => deviceChange(sendTargets.value ?? [], props.device.uid, sendPicks.value);

function read(): Promise<Details> {
  return session.api.get<Details>(`/api/v1/integrations/${encodeURIComponent(instance.value)}`);
}

function clearSettings(): void {
  formFields.value = [];
  settingsValue.value = {};
  initialSettings.value = {};
  secretsSet.value = [];
  settingErrors.value = {};
}

/** The form of the plugin and the values it starts with: what is stored, else the default of the
 * field. A form that cannot be read leaves the dialog without the section. */
async function loadSettings(found: Details): Promise<void> {
  clearSettings();
  try {
    const fields = (await devices.formOf(found.plugin)).filter((f) => SETTING_KINDS.has(f.kind));
    const values: Record<string, unknown> = {};
    for (const f of fields) {
      if (!f.secret && f.default !== null && f.default !== undefined) values[f.name] = f.default;
    }
    Object.assign(values, found.settings ?? {});
    formFields.value = fields;
    settingsValue.value = values;
    initialSettings.value = { ...values };
    secretsSet.value = found.secrets_set ?? [];
  } catch {
    clearSettings();
  }
}

/** The fields to send: only what changed and is still shown. A secret goes only as typed text, an
 * emptied optional field as null. Null when a required field was emptied (the error shows there). */
function settingsChanges(): Record<string, unknown> | null {
  const changed: Record<string, unknown> = {};
  const errors: Record<string, string> = {};
  for (const field of visibleFields(formFields.value, settingsValue.value)) {
    const now = settingsValue.value[field.name];
    if (field.secret) {
      if (typeof now === "string" && now !== "") changed[field.name] = now;
      continue;
    }
    if (now === initialSettings.value[field.name]) continue;
    if (now !== undefined) changed[field.name] = now;
    else if (field.required) errors[field.name] = t("wizard.required");
    else changed[field.name] = null;
  }
  settingErrors.value = errors;
  return Object.keys(errors).length > 0 ? null : changed;
}

/** Problems the platform names with a path `…settings.<field>` go to the field. */
function placeIssues(caught: unknown): void {
  if (!(caught instanceof ApiError) || caught.code !== "invalid" || !Array.isArray(caught.body.issues)) return;
  const errors: Record<string, string> = {};
  const shown = visibleFields(formFields.value, settingsValue.value);
  const elsewhere: string[] = [];
  for (const issue of issuesOf(caught.body)) {
    const at = issue.path.indexOf("settings");
    const name = at >= 0 ? issue.path[at + 1] : undefined;
    const text = issue.code || issue.message ? translateIssue(issue).message : t("devices.action.error.invalid");
    if (typeof name === "string" && shown.some((f) => f.name === name)) errors[name] = text;
    else elsewhere.push(text); // a field that is not shown: the text goes into the message of the dialog
  }
  settingErrors.value = errors;
  if (elsewhere.length > 0) failure.value = [failure.value, ...elsewhere].filter(Boolean).join(" ");
}

function close(): void {
  mode.value = "none";
  failure.value = null;
  outputDrafts.value = null;
  outputErrors.value = {};
  clearSettings();
  sendTargets.value = null;
  sendPicks.value = {};
}

/** The dialog gets the focus when it opens, so the keyboard and Escape work at once. */
async function focusDialog(): Promise<void> {
  await nextTick();
  dialog.value?.focus();
}

async function askRemove(): Promise<void> {
  failure.value = null;
  busy.value = true;
  try {
    details.value = await read(); // the revision the question is asked at
    mode.value = "remove";
    await focusDialog();
  } catch (error) {
    failure.value = explain(error);
    mode.value = "remove";
  } finally {
    busy.value = false;
  }
}

/** The releases of this device; a failure leaves the section out and says so. */
async function loadOutputs(): Promise<void> {
  outputDrafts.value = null;
  outputBase.value = [];
  outputErrors.value = {};
  outputsUnreadable.value = false;
  if (!isOperator.value) return;
  try {
    const found = await session.api.get<OutputsReply>(
      `/api/v1/outputs?device=${encodeURIComponent(props.device.uid)}`,
    );
    const drafts = found.items.map((o) => draftOf(o, devices.entitiesOf(props.device.uid)));
    outputDrafts.value = drafts;
    outputBase.value = drafts.map((d) => ({ ...d }));
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
    outputsUnreadable.value = true;
  }
}

async function openOutputs(): Promise<void> {
  failure.value = null;
  outputDrafts.value = yamlOutputs.value;
  mode.value = "outputs";
  await focusDialog();
}

async function openEdit(): Promise<void> {
  // computed values are edited on a page of their own
  if (props.device.integration === "computed" && instance.value) {
    await router.push({ name: "computed-edit", params: { instance: instance.value } });
    return;
  }
  failure.value = null;
  busy.value = true;
  try {
    const pair = await readWithExports(read, readExports);
    const found = pair.details;
    sendTargets.value = pair.exports?.items ?? null;
    sendPicks.value = {};
    details.value = found;
    address.value = found.address === null ? "" : String(found.address);
    title.value = found.title ?? "";
    roles.value = Object.fromEntries(
      points.value.map((p) => [
        p,
        found.entities[p]?.role ?? devices.entitiesOf(props.device.uid).find((e) => e.point === p)?.role ?? "none",
      ]),
    );
    initialRoles.value = { ...roles.value };
    selection.value = [...(props.device.display?.points ?? [])];
    resetDisplay.value = false;
    await loadSettings(found);
    await loadOutputs();
    mode.value = "edit";
    await focusDialog();
  } catch (error) {
    mode.value = "edit";
    details.value = null;
    failure.value = explain(error);
  } finally {
    busy.value = false;
  }
}

/** The changed address; the text key of why it cannot be sent, else "". */
function addressChange(found: Details, changes: Record<string, unknown>): string {
  const original = found.address;
  if (original === null || address.value === String(original)) return "";
  const text = address.value.trim();
  if (text === "") return "devices.edit.address.empty";
  // the version keeps the type it had: a number stays a number
  changes.address = typeof original === "number" && /^\d+$/.test(text) ? Number(text) : text;
  return "";
}

function rolesChange(found: Details, changes: Record<string, unknown>): void {
  const changed = points.value.filter((p) => initialRoles.value[p] !== roles.value[p]);
  if (changed.length > 0) {
    changes.entities = { ...found.entities, ...Object.fromEntries(changed.map((p) => [p, { role: roles.value[p] }])) };
  }
}

/** The changed display; the text key of why it cannot be sent, else "". */
function displayChange(changes: Record<string, unknown>): string {
  const key = props.device.device_key;
  const display = props.device.display;
  if (!key || !display) return "";
  if (resetDisplay.value) {
    changes.display = { [key]: null };
    return "";
  }
  if (sameList(selection.value, display.points)) return "";
  if (selection.value.length === 0) return "devices.edit.display.empty";
  changes.display = { [key]: selection.value };
  return "";
}

/** The changed settings; the text key of why they cannot be sent, else "". */
function settingsChange(changes: Record<string, unknown>): string {
  if (formFields.value.length === 0) return "";
  const settings = settingsChanges();
  if (settings === null) return "devices.edit.settings.required";
  if (Object.keys(settings).length > 0) changes.settings = settings;
  return "";
}

/** What the dialog changes; a string is the text key of why it cannot be sent. */
function changesOf(found: Details): Record<string, unknown> | string {
  const changes: Record<string, unknown> = {};
  const newTitle = title.value.trim();
  if (newTitle !== (found.title ?? "")) changes.title = newTitle;
  const refused = addressChange(found, changes);
  if (refused) return refused;
  rolesChange(found, changes);
  const problem = displayChange(changes) || settingsChange(changes);
  if (problem) return problem;
  const exported = exportsChange();
  if (exported) changes.exports = exported;
  return changes;
}

async function save(): Promise<void> {
  const found = details.value;
  if (!found || busy.value) return;
  const changes = changesOf(found);
  if (typeof changes === "string") {
    failure.value = t(changes);
    return;
  }
  const released = outputDrafts.value ? outputsChange(outputBase.value, outputDrafts.value) : null;
  if (Object.keys(changes).length === 0 && !released) {
    close();
    return;
  }
  if (released) {
    await saveWithOutputs(released, changes);
    return;
  }
  await run(() =>
    session.api.send<Reply>("PATCH", `/api/v1/integrations/${encodeURIComponent(instance.value)}`, {
      base_revision: details.value?.revision ?? null,
      changes,
    }),
  );
}

/** The releases go first, as a change of their own; the rest follows on the version they made. */
async function saveWithOutputs(
  released: NonNullable<ReturnType<typeof outputsChange>>,
  changes: Record<string, unknown>,
): Promise<void> {
  if (!details.value) return;
  busy.value = true;
  failure.value = null;
  outputErrors.value = {};
  let first: Reply;
  try {
    first = await session.api.send<Reply>("PATCH", `/api/v1/integrations/${encodeURIComponent(instance.value)}`, {
      base_revision: details.value.revision ?? null,
      changes: { outputs: released },
    });
  } catch (error) {
    failure.value = explain(error);
    placeOutputIssues(error);
    busy.value = false;
    return;
  }
  // what was sent is saved: a second try must neither send it again nor use the old version
  if (outputDrafts.value) outputBase.value = outputDrafts.value.map((d) => ({ ...d }));
  if (typeof first?.revision === "number") details.value = { ...details.value, revision: first.revision };
  try {
    if (Object.keys(changes).length === 0) {
      await run(async () => first);
      return;
    }
    await run(
      () =>
        session.api.send<Reply>("PATCH", `/api/v1/integrations/${encodeURIComponent(instance.value)}`, {
          base_revision: details.value?.revision ?? null,
          changes,
        }),
      (text) => t("devices.edit.outputs_saved_rest_failed", { reason: text }),
    );
  } finally {
    busy.value = false;
  }
}

/** A problem the platform names as `changes.outputs.<device>.<output>…` is shown at the output. */
function placeOutputIssues(caught: unknown): void {
  if (!(caught instanceof ApiError)) return;
  const parts = asText(caught.params.name).split(".");
  if (parts[0] === "changes" && parts[1] === "outputs" && parts[3]) {
    outputErrors.value = { [parts[3]]: failure.value ?? "" };
  }
}

async function remove(): Promise<void> {
  if (busy.value) return;
  await run(() =>
    session.api.send<Reply>("DELETE", `/api/v1/integrations/${encodeURIComponent(instance.value)}`, {
      base_revision: details.value?.revision ?? null,
    }),
  );
}

/** For a device that cannot be changed here: where its data goes is stored at the targets. */
async function openSendTo(): Promise<void> {
  failure.value = null;
  sendPicks.value = {};
  sendTargets.value = null;
  busy.value = true;
  try {
    const found = await readExports();
    sendTargets.value = found.items;
    sendRevision.value = found.revision;
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
    failure.value = exportError(error).join(" ");
  } finally {
    busy.value = false;
  }
  mode.value = "sendto";
  await focusDialog();
}

async function saveSendTo(): Promise<void> {
  if (busy.value) return;
  const change = exportsChange();
  if (!change) {
    close();
    return;
  }
  busy.value = true;
  failure.value = null;
  try {
    const reply = await session.api.send<Reply>("PUT", "/api/v1/exports/selection", {
      base_revision: sendRevision.value,
      targets: change,
    });
    if (reply?.restart_required === true) restartNeeded.value = true;
    close();
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
    const said = exportError(error).join(" ");
    try {
      const found = await readExports();
      sendPicks.value = settlePicks(sendPicks.value, props.device.uid, sendTargets.value ?? [], found.items);
      sendTargets.value = found.items;
      sendRevision.value = found.revision;
      // the platform may have it although it did not say so; a pick that only fell away with
      // its target is not saved
      if (holdsChange(found.items, change)) {
        close();
        return;
      }
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
    }
    failure.value = said;
  } finally {
    busy.value = false;
  }
}

async function run(action: () => Promise<Reply>, wrap: (text: string) => string = (text) => text): Promise<void> {
  busy.value = true;
  failure.value = null;
  try {
    const reply = await action();
    if (reply?.restart_required === true) restartNeeded.value = true;
    mode.value = "none";
    clearSettings();
    outputDrafts.value = null;
    await devices.loadAll();
  } catch (error) {
    // the platform names `changes.exports` for a wrong shape and `targets.<id>…` for the rest
    const aboutExports =
      error instanceof ApiError && /^(changes\.exports|targets\.)/.test(asText(error.params.name));
    failure.value = wrap(aboutExports ? exportError(error).join(" ") : explain(error));
    placeIssues(error);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="actions">
    <template v-if="device.editable && !session.readOnly">
      <button
        class="btn"
        type="button"
        :disabled="busy"
        :aria-label="t('devices.edit.for', { name: device.name })"
        :data-test="`edit-${device.uid}`"
        @click="openEdit"
      >
        {{ t("devices.edit") }}
      </button>
      <button
        v-if="device.integration === 'mqtt_device' && instance"
        class="btn small"
        type="button"
        :data-test="`values-${device.uid}`"
        @click="router.push({ name: 'mqtt-edit', params: { instance } })"
      >
        {{ t("mqtt.device.values") }}
      </button>
      <button
        class="btn"
        type="button"
        :disabled="busy"
        :aria-label="t('devices.remove.for', { name: device.name })"
        :data-test="`remove-${device.uid}`"
        @click="askRemove"
      >
        {{ t("devices.remove") }}
      </button>
    </template>
    <template v-else-if="device.editable" />
    <span v-else-if="!device.instance" class="locked" :data-test="`unknown-${device.uid}`" :title="t('devices.unknown.help')">
      {{ t("devices.unknown") }}
    </span>
    <span v-else class="locked" :data-test="`locked-${device.uid}`" :title="t('devices.locked.help')">
      <span aria-hidden="true">🔒</span> {{ t("devices.locked") }}
    </span>
    <button
      v-if="!device.editable && !session.readOnly"
      class="btn"
      type="button"
      :disabled="busy"
      :aria-label="t('exports.sendto.for', { name: device.name })"
      :data-test="`sendto-${device.uid}`"
      @click="openSendTo"
    >
      {{ t("exports.sendto") }}
    </button>
    <button
      v-if="canViewOutputs"
      class="btn"
      type="button"
      :disabled="busy"
      :aria-label="t('outputs.open.for', { name: device.name })"
      :data-test="`outputs-${device.uid}`"
      @click="openOutputs"
    >
      {{ t("outputs.open") }}
    </button>
    <slot />
    <BusySpinner v-if="busy && mode === 'none'" small />
  </div>

  <div v-if="restartNeeded" class="dialog" role="status" data-test="restart-needed">
    <p>{{ t("devices.restart_needed") }}</p>
    <RestartButton />
  </div>

  <div
    v-if="mode === 'remove'"
    ref="dialog"
    class="dialog danger-question"
    tabindex="-1"
    role="alertdialog"
    :aria-label="t('devices.remove.title', { name: device.name })"
    data-test="remove-confirm"
    @keydown.esc="close"
  >
    <p>
      <b>{{ t("devices.remove.title", { name: device.name }) }}</b><br />
      {{ t("devices.remove.text") }}
    </p>
    <p v-if="failure" class="note bad" role="alert" data-test="action-error">{{ failure }}</p>
    <div class="buttons">
      <button class="btn danger" type="button" :disabled="busy || !details" data-test="confirm-remove" @click="remove">
        {{ t("devices.remove.confirm") }}
      </button>
      <button class="btn" type="button" :disabled="busy" data-test="cancel-remove" @click="close">{{ t("devices.cancel") }}</button>
      <BusySpinner v-if="busy" small />
    </div>
  </div>

  <div
    v-if="mode === 'sendto'"
    ref="dialog"
    class="dialog"
    tabindex="-1"
    role="dialog"
    :aria-label="t('exports.sendto.for', { name: device.name })"
    data-test="sendto"
    @keydown.esc="close"
  >
    <p><b>{{ t("exports.sendto.for", { name: device.name }) }}</b></p>
    <p v-if="failure" class="note bad" role="alert" data-test="action-error">{{ failure }}</p>
    <SendTo v-if="sendTargets" v-model:picks="sendPicks" bare :device-uid="device.uid" :targets="sendTargets" />
    <div class="buttons">
      <button
        v-if="sendTargets?.some((x) => x.editable)"
        class="btn primary"
        type="button"
        :disabled="busy"
        data-test="save-sendto"
        @click="saveSendTo"
      >
        {{ t("exports.save") }}
      </button>
      <button class="btn" type="button" :disabled="busy" data-test="cancel-sendto" @click="close">{{ t("devices.cancel") }}</button>
      <BusySpinner v-if="busy" small />
    </div>
  </div>

  <div
    v-if="mode === 'outputs'"
    ref="dialog"
    class="dialog"
    tabindex="-1"
    role="dialog"
    :aria-label="t('outputs.open.for', { name: device.name })"
    data-test="outputs-view"
    @keydown.esc="close"
  >
    <p><b>{{ t("outputs.title") }}: {{ device.name }}</b></p>
    <OutputSettings
      v-if="outputDrafts"
      :drafts="outputDrafts"
      readonly
      :where="t('outputs.yaml_where', { instance: device.instance ?? '', device_key: device.device_key })"
    />
    <div class="buttons">
      <button class="btn" type="button" data-test="close-outputs" @click="close">{{ t("outputs.close") }}</button>
    </div>
  </div>

  <form
    v-if="mode === 'edit'"
    ref="dialog"
    class="dialog"
    tabindex="-1"
    :aria-label="t('devices.edit.title', { name: device.name })"
    @keydown.esc="close"
    @submit.prevent="save"
  >
    <p><b>{{ t("devices.edit.title", { name: device.name }) }}</b></p>
    <p v-if="failure" class="note bad" role="alert" data-test="action-error">{{ failure }}</p>
    <template v-if="details">
      <div class="field">
        <label :for="`title-${device.uid}`">{{ t("devices.edit.name") }}</label>
        <input :id="`title-${device.uid}`" v-model="title" maxlength="80" data-test="edit-title" autocomplete="off" />
        <span class="help">{{ t("devices.edit.name.help") }}</span>
      </div>
      <div v-if="details.address !== null" class="field">
        <label :for="`addr-${device.uid}`">{{ t("devices.edit.address") }}</label>
        <input :id="`addr-${device.uid}`" v-model="address" data-test="edit-address" autocomplete="off" />
        <span class="help">{{ t("devices.edit.address.help") }}</span>
      </div>
      <RoleChooser v-model:roles="roles" :device-uid="device.uid" :points="points" :initial="initialRoles" />
      <DisplayChooser v-model:selection="selection" v-model:reset="resetDisplay" :device="device" />
      <fieldset v-if="outputDrafts?.length" class="settings" data-test="output-section">
        <legend>{{ t("outputs.title") }}</legend>
        <p class="help">{{ t("outputs.hint") }}</p>
        <OutputSettings v-model:drafts="outputDrafts" :readonly="false" :errors="outputErrors" />
      </fieldset>
      <p v-else-if="outputsUnreadable" class="note bad" data-test="outputs-unreadable">{{ t("outputs.unreadable") }}</p>
      <fieldset v-if="formFields.length > 0" class="settings" data-test="settings">
        <legend>{{ t("devices.edit.settings") }}</legend>
        <p class="help">{{ t("devices.edit.settings.hint") }}</p>
        <SchemaForm v-model="settingsValue" :fields="formFields" :errors="settingErrors" :secrets-set="secretsSet" />
      </fieldset>
      <SendTo
        v-if="sendTargets"
        v-model:picks="sendPicks"
        :device-uid="device.uid"
        :targets="sendTargets"
      />
      <p v-else class="help" data-test="send-unavailable">{{ t("exports.sendto.unavailable") }}</p>
      <p class="help">{{ t("devices.edit.help") }}</p>
    </template>
    <p v-if="device.instance" class="help">
      <RouterLink :to="{ name: 'logs', query: { q: device.instance } }" data-test="edit-logs-link">{{ t("devices.edit.logs") }}</RouterLink>
    </p>
    <div class="buttons">
      <button v-if="details" class="btn primary" type="button" :disabled="busy" data-test="save-edit" @click="save">
        {{ t("devices.edit.save") }}
      </button>
      <button class="btn" type="button" :disabled="busy" data-test="cancel-edit" @click="close">{{ t("devices.cancel") }}</button>
      <BusySpinner v-if="busy" small />
    </div>
  </form>
</template>

<style scoped>
/* one bar for all buttons of the device, under the whole row */
.actions {
  grid-column: 1 / -1;
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
.btn,
.actions :deep(.btn) {
  font-size: 13px;
  padding: 3px 10px;
}
.locked {
  font-size: 12.5px;
  color: var(--fg-dim);
}
.dialog {
  grid-column: 1 / -1;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px 14px;
  background: var(--surface);
}
.dialog:focus-visible {
  outline: 2px solid var(--accent, currentColor);
}
.buttons {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-top: 10px;
}
.field {
  margin-top: 10px;
}
.settings {
  margin-top: 14px;
}
</style>

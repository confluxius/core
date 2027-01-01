<script setup lang="ts">
import { issuesOf } from "../guards";
import { asText } from "../asText";
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { RouterLink, useRouter, type Router } from "vue-router";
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
import ComputedEditor from "./computed/ComputedEditor.vue";
import { useComputedEditor } from "../stores/computedEditor";
import SendTo from "./exports/SendTo.vue";
import { visibleFields } from "./fieldVisibility";
import OutputSettings from "./OutputSettings.vue";
import RestartButton from "./RestartButton.vue";
import { changedEntities, rolePoints } from "./roles";
import SchemaForm from "./SchemaForm.vue";
import ValuesTable from "./ValuesTable.vue";

const props = defineProps<{
  device: DeviceView;
  /** Whether the list "All values" of the device is open; the page keeps it. */
  valuesOpen?: boolean;
}>();
/** `toggle-values`: open or close the box "All values"; `opened`: a box of this component opened,
 * so the box "All values" closes (one box at a time). */
const emit = defineEmits<{ "toggle-values": []; opened: [] }>();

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
const mode = ref<"none" | "remove" | "edit" | "sendto" | "outputs" | "computed">("none");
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
/** What the edit dialog changes: the device as a whole, or its values. */
const tab = ref<"device" | "values">("device");
/** The names people gave the values, by entity id ("" for the name of the profile). */
const names = ref<Record<string, string>>({});
const initialNames = ref<Record<string, string>>({});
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
const editTitle = computed(() =>
  t(tab.value === "values" ? "devices.edit.values.title" : "devices.edit.device.title", { name: props.device.name }),
);
/** A battery group has a page of its own for its settings. */
const isGroup = computed(() => props.device.integration === "battery_group");
const isComputed = computed(() => props.device.integration === "computed");
/** The editor of computed values: "Edit device" of a computed device opens it under the device. */
const computedEditor = useComputedEditor();
/** The editor shows this device: there is one editor, another device may have taken it over. */
const ownsEditor = computed(() => mode.value === "computed" && computedEditor.instance === instance.value);
/** Whether the device has values to name, show or give a role; else there is no "Edit values". */
/** Whether the device has values of its own to list under "All values". */
const ownValues = computed(() => devices.entitiesOf(props.device.uid).some((e) => !e.orphaned));
const hasValues = computed(
  () => devices.entitiesOf(props.device.uid).some((e) => !e.orphaned) || (props.device.display?.available.length ?? 0) > 0,
);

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
  if (isGroup.value) return; // its settings belong together and are changed on their own page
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
  if (mode.value === "computed" && ownsEditor.value) computedEditor.discard();
  pendingSwitch.value = null;
  mode.value = "none";
  failure.value = null;
  outputDrafts.value = null;
  outputErrors.value = {};
  clearSettings();
  sendTargets.value = null;
  sendPicks.value = {};
}

/** Whether the open edit dialog holds changes not saved yet. */
const dirty = computed(() => {
  if (mode.value === "computed") return ownsEditor.value && computedEditor.dirty;
  const found = details.value;
  if (mode.value !== "edit" || !found) return false;
  const changes = changesOf(found);
  if (typeof changes === "string" || Object.keys(changes).length > 0) return true;
  if (namesChange().length > 0) return true;
  return !!(outputDrafts.value && outputsChange(outputBase.value, outputDrafts.value));
});
/** Where a button wants to go while the edit dialog holds unsaved changes; the dialog asks first. */
const pendingSwitch = ref<(() => void | Promise<void>) | null>(null);
const keepEditing = ref<HTMLButtonElement | null>(null);

/** One box at a time: another box of the device opens only after unsaved changes are given up. */
async function switchTo(next: () => void | Promise<void>): Promise<void> {
  if (dirty.value) {
    pendingSwitch.value = next;
    await nextTick();
    keepEditing.value?.focus();
    return;
  }
  await next();
}
async function discardAndSwitch(): Promise<void> {
  const next = pendingSwitch.value;
  close();
  if (next) await next();
}
function stayInDialog(): void {
  pendingSwitch.value = null;
  void focusDialog();
}
function editPart(part: "device" | "values"): void {
  if ((mode.value === "edit" && tab.value === part) || (part === "device" && ownsEditor.value)) {
    void focusDialog();
    return;
  }
  void switchTo(() => (part === "device" && isComputed.value ? openComputed() : openEdit(part)));
}

/** "Edit device" of a computed device: its editor (name, values with formulas, send to). */
async function openComputed(): Promise<void> {
  emit("opened");
  close();
  failure.value = null;
  mode.value = "computed";
  await computedEditor.load(instance.value);
  await focusDialog();
}
async function computedSaved(): Promise<void> {
  close();
  await devices.loadAll();
}
// another device took the editor over: this box closes
watch(
  () => computedEditor.instance,
  (now) => {
    if (mode.value === "computed" && now !== instance.value) mode.value = "none";
  },
);
// Leaving the page with unsaved changes asks first, in the dialog, as switching boxes does; a
// reload or closing the tab gets the question of the browser. Without a session nothing is asked.
// Some views mount the actions without a router: then only the browser is asked.
const pageRouter: Router | undefined = router;
const removeGuard =
  pageRouter?.beforeEach((to, from) => {
    if (!dirty.value || to.path === from.path || !session.token) return true;
    void switchTo(() => {
      void router.push(to.fullPath);
    });
    return false;
  }) ?? (() => undefined);
function holdUnload(event: BeforeUnloadEvent): void {
  if (dirty.value && session.token) event.preventDefault();
}
window.addEventListener("beforeunload", holdUnload);
onBeforeUnmount(() => {
  removeGuard();
  window.removeEventListener("beforeunload", holdUnload);
  if (ownsEditor.value) computedEditor.discard();
});
function toggleValues(): void {
  if (props.valuesOpen) {
    emit("toggle-values");
    return;
  }
  void switchTo(() => {
    close();
    emit("toggle-values");
  });
}

/** The dialog gets the focus when it opens, so the keyboard and Escape work at once. */
async function focusDialog(): Promise<void> {
  await nextTick();
  dialog.value?.focus();
}

/** The device belongs to no setup that is known: it can only be taken off the list, by itself. */
const alone = computed(() => !props.device.instance);

async function askRemove(): Promise<void> {
  emit("opened");
  failure.value = null;
  if (alone.value) {
    mode.value = "remove";
    await focusDialog();
    return;
  }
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
  emit("opened");
  failure.value = null;
  outputDrafts.value = yamlOutputs.value;
  mode.value = "outputs";
  await focusDialog();
}

async function openEdit(part: "device" | "values"): Promise<void> {
  emit("opened");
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
    names.value = Object.fromEntries(
      devices.entitiesOf(props.device.uid).filter((e) => !e.orphaned).map((e) => [e.entity_id, e.name ?? ""]),
    );
    initialNames.value = { ...names.value };
    selection.value = [...(props.device.display?.points ?? [])];
    resetDisplay.value = false;
    tab.value = part;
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
    changes.entities = changedEntities(found.entities, Object.fromEntries(changed.map((p) => [p, roles.value[p] ?? "none"])));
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

/** The values whose name changed; they are saved one by one, without a restart of the device. */
function namesChange(): [string, string][] {
  return Object.entries(names.value)
    .map(([id, name]): [string, string] => [id, name.trim()])
    .filter(([id, name]) => name !== (initialNames.value[id] ?? "").trim());
}

/** Saves the changed names; false (with the reason shown) if one was refused. */
async function saveNames(renamed: [string, string][]): Promise<boolean> {
  busy.value = true;
  failure.value = null;
  try {
    for (const [id, name] of renamed) {
      await session.api.send("PUT", `/api/v1/entities/${encodeURIComponent(id)}/name`, { name: name || null });
      // saved: a second try must not send it again
      initialNames.value = { ...initialNames.value, [id]: name };
    }
    return true;
  } catch (error) {
    failure.value = explain(error);
    return false;
  } finally {
    busy.value = false;
  }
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
  const renamed = namesChange();
  if (renamed.length > 0 && !(await saveNames(renamed))) return;
  if (Object.keys(changes).length === 0 && !released) {
    close();
    if (renamed.length > 0) await devices.loadAll();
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
  if (alone.value) {
    await run(() => session.api.send<Reply>("DELETE", `/api/v1/devices/${encodeURIComponent(props.device.uid)}`));
    return;
  }
  await run(() =>
    session.api.send<Reply>("DELETE", `/api/v1/integrations/${encodeURIComponent(instance.value)}`, {
      base_revision: details.value?.revision ?? null,
    }),
  );
}

/** For a device that cannot be changed here: where its data goes is stored at the targets. */
async function openSendTo(): Promise<void> {
  emit("opened");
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
        :aria-label="t('devices.edit.device.for', { name: device.name })"
        :data-test="`edit-${device.uid}`"
        @click="editPart('device')"
      >
        {{ t("devices.edit.device") }}
      </button>
      <button
        v-if="hasValues"
        class="btn"
        type="button"
        :disabled="busy"
        :aria-label="t('devices.edit.values.for', { name: device.name })"
        :data-test="`values-edit-${device.uid}`"
        @click="editPart('values')"
      >
        {{ t("devices.edit.values") }}
      </button>
      <button
        v-if="device.integration === 'mqtt_device' && instance"
        class="btn small"
        type="button"
        :data-test="`values-${device.uid}`"
        @click="router.push({ name: 'mqtt-edit', params: { instance } })"
      >
        {{ t("mqtt.device.topics") }}
      </button>
      <button
        v-if="isGroup && instance"
        class="btn small"
        type="button"
        :data-test="`group-edit-${device.uid}`"
        @click="router.push({ name: 'battery-group-edit', params: { instance } })"
      >
        {{ t("battery.device.edit") }}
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
      v-if="isGroup && instance"
      class="btn"
      type="button"
      :data-test="`group-view-${device.uid}`"
      @click="router.push({ name: 'battery-group', params: { instance } })"
    >
      {{ t("battery.device.view") }}
    </button>
    <button
      v-if="ownValues"
      class="btn"
      type="button"
      :aria-expanded="valuesOpen ? 'true' : 'false'"
      :aria-label="t('devices.ids.open.for', { name: device.name })"
      :data-test="`all-values-${device.uid}`"
      @click="toggleValues"
    >
      {{ t("devices.ids.open") }}
    </button>
    <button
      v-if="(device.editable || alone) && !session.readOnly"
      class="btn"
      type="button"
      :disabled="busy"
      :aria-label="t('devices.remove.for', { name: device.name })"
      :data-test="`remove-${device.uid}`"
      @click="switchTo(askRemove)"
    >
      {{ t("devices.remove") }}
    </button>
    <button
      v-if="!device.editable && !session.readOnly"
      class="btn"
      type="button"
      :disabled="busy"
      :aria-label="t('exports.sendto.for', { name: device.name })"
      :data-test="`sendto-${device.uid}`"
      @click="switchTo(openSendTo)"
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
      @click="switchTo(openOutputs)"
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
    v-if="ownsEditor"
    ref="dialog"
    class="computed-box"
    tabindex="-1"
    :aria-label="t('devices.edit.device.title', { name: device.name })"
  >
    <ComputedEditor inline @close="close" @saved="computedSaved">
      <template #bar>
        <div v-if="pendingSwitch" class="discard" role="alert" data-test="discard-question">
          <span>{{ t("devices.edit.discard.question") }}</span>
          <button class="btn" type="button" data-test="discard-yes" @click="discardAndSwitch">{{ t("devices.edit.discard.yes") }}</button>
          <button ref="keepEditing" class="btn primary" type="button" data-test="discard-no" @click="stayInDialog">
            {{ t("devices.edit.discard.no") }}
          </button>
        </div>
      </template>
    </ComputedEditor>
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
      {{ t(alone ? "devices.remove.text_alone" : "devices.remove.text") }}
    </p>
    <p v-if="failure" class="note bad" role="alert" data-test="action-error">{{ failure }}</p>
    <div class="buttons">
      <button class="btn danger" type="button" :disabled="busy || (!alone && !details)" data-test="confirm-remove" @click="remove">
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
    :aria-label="editTitle"
    @keydown.esc="close"
    @submit.prevent="save"
  >
    <p><b>{{ editTitle }}</b></p>
    <p v-if="failure" class="note bad" role="alert" data-test="action-error">{{ failure }}</p>
    <template v-if="details">
      <div v-if="tab === 'device'" data-test="panel-device">
      <fieldset class="settings general" data-test="general">
      <legend>{{ t("devices.edit.general") }}</legend>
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
      </fieldset>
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
      </div>
      <div v-else data-test="panel-values">
        <ValuesTable
          v-model:names="names"
          v-model:roles="roles"
          v-model:selection="selection"
          v-model:reset="resetDisplay"
          :device="device"
          :role-points="points"
        />
      </div>
    </template>
    <p v-if="device.instance" class="help log-link">
      <RouterLink :to="{ name: 'logs', query: { q: device.instance } }" data-test="edit-logs-link">{{ t("devices.edit.logs") }}</RouterLink>
    </p>
    <div class="buttons">
      <div v-if="pendingSwitch" class="discard" role="alert" data-test="discard-question">
        <span>{{ t("devices.edit.discard.question") }}</span>
        <button class="btn" type="button" data-test="discard-yes" @click="discardAndSwitch">{{ t("devices.edit.discard.yes") }}</button>
        <button ref="keepEditing" class="btn primary" type="button" data-test="discard-no" @click="stayInDialog">
          {{ t("devices.edit.discard.no") }}
        </button>
      </div>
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
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-top: 10px;
}
.computed-box {
  grid-column: 1 / -1;
  min-width: 0;
}
.computed-box:focus-visible {
  outline: 2px solid var(--accent, currentColor);
  border-radius: 8px;
}
/* the question before unsaved changes are given up: a line of its own above Save and Cancel */
.discard {
  flex-basis: 100%;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--accent-soft);
  border-left: 4px solid var(--warn);
  font-size: 13.5px;
}
.discard span {
  margin-right: 4px;
}
/* in the edit dialog the buttons stay at the lower edge of the window while the form scrolls */
form.dialog > .buttons {
  position: sticky;
  bottom: 0;
  z-index: 1;
  margin: 10px -14px -12px;
  padding: 10px 14px;
  background: var(--surface);
  border-top: 1px solid var(--line);
  border-radius: 0 0 8px 8px;
}
.field {
  margin-top: 10px;
}
.settings {
  margin-top: 14px;
}
/* the first box of "Edit device"; its first field needs no gap above */
.general {
  margin-top: 10px;
}
/* the link to the log keeps its distance from what the dialog ends with (a box, a button) */
.log-link {
  margin-top: 14px;
}
.general > .field:first-of-type {
  margin-top: 0;
}
</style>

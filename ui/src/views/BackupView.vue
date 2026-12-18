<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { ApiError } from "../api/client";
import type { BackupSettingsChange } from "../api/types";
import BackupCopy from "../components/BackupCopy.vue";
import BusySpinner from "../components/BusySpinner.vue";
import RestartButton from "../components/RestartButton.vue";
import { useBackups } from "../stores/backups";
import { useSession } from "../stores/session";
import { language, t, translateError, translateIssue } from "../text";

/** How often the page asks again while a backup is running. */
const POLL_MS = 2000;
/** The kinds of failure that have a sentence of their own; any other is shown as its keyword. */
const REASONS = new Set(["no_space", "io_failed", "source_damaged", "target_missing", "target_unusable"]);

const backups = useBackups();
const session = useSession();
const doc = computed(() => backups.doc);

const form = reactive({ enabled: true, time: "", keep: "", target: "" });
const loadFailed = ref(false);
const starting = ref(false);
const saving = ref(false);
const fetching = ref<string | null>(null);
const failure = ref("");
const listFailure = ref("");
const saveFailure = ref("");
const issues = ref<string[]>([]);
const stale = ref(false);
const saved = ref(false);
let timer: ReturnType<typeof setTimeout> | null = null;
let gone = false;

const canEdit = computed(() => !session.readOnly && doc.value?.settings_editable === true);
const canStart = computed(
  () =>
    doc.value !== null &&
    !doc.value.running &&
    !["target_unusable", "key_unreadable", "waiting_for_password"].includes(doc.value.state),
);

function date(iso: string): string {
  return new Date(iso).toLocaleString(language.value, { dateStyle: "medium", timeStyle: "short" });
}

function size(bytes: number): string {
  const number = new Intl.NumberFormat(language.value, { maximumFractionDigits: 1 });
  if (bytes < 1024 * 1024) return `${number.format(bytes / 1024)} kB`;
  return `${number.format(bytes / (1024 * 1024))} MB`;
}

const sentence = computed(() => {
  const now = doc.value;
  if (now === null) return "";
  if (now.state === "failed") {
    const kind = now.last_error ?? "";
    const reason = REASONS.has(kind) ? t(`backup.reason.${kind}`) : kind;
    return t("backup.state.failed", { reason });
  }
  if (now.state === "ok") {
    if (now.last_success === null) return t("backup.state.none");
    return t("backup.state.ok", { date: date(now.last_success) });
  }
  return t(`backup.state.${now.state}`);
});

const tone = computed(() => {
  switch (doc.value?.state) {
    case "ok":
      return "ok";
    case "failed":
    case "target_unusable":
    case "key_unreadable":
      return "bad";
    default:
      return "warn";
  }
});

function fill(): void {
  const settings = doc.value?.settings;
  if (!settings) return;
  form.enabled = settings.enabled;
  form.time = settings.time;
  form.keep = String(settings.keep);
  form.target = settings.target;
}

function schedule(): void {
  if (timer) clearTimeout(timer);
  timer = null;
  if (gone || !(doc.value?.running || doc.value?.remote?.running)) return;
  timer = setTimeout(poll, POLL_MS);
}

async function poll(): Promise<void> {
  try {
    await backups.load();
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
  }
  schedule();
}

async function load(): Promise<void> {
  loadFailed.value = false;
  try {
    await backups.load();
    fill();
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
    loadFailed.value = true;
  }
  schedule();
}

onMounted(load);
onBeforeUnmount(() => {
  gone = true;
  if (timer) clearTimeout(timer);
});

async function start(): Promise<void> {
  starting.value = true;
  failure.value = "";
  try {
    await backups.start();
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
    failure.value = translateError(error);
  } finally {
    starting.value = false;
  }
  await poll();
}

async function download(name: string): Promise<void> {
  fetching.value = name;
  listFailure.value = "";
  try {
    await backups.download(name);
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
    listFailure.value = translateError(error);
  } finally {
    fetching.value = null;
  }
}

/** Only what differs from what is shown: nothing else is written into the configuration. */
function changed(): BackupSettingsChange {
  const shown = doc.value;
  if (!shown) return {};
  const before = shown.settings;
  const keep = /^\d+$/.test(form.keep.trim()) ? Number(form.keep.trim()) : form.keep;
  const target = form.target.trim();
  const change: BackupSettingsChange = {};
  if (form.enabled !== before.enabled) change.enabled = form.enabled;
  if (form.time !== before.time) change.time = form.time;
  if (keep !== before.keep) change.keep = keep;
  if (target !== before.target) change.target = target;
  return change;
}

async function submit(): Promise<void> {
  if (doc.value === null || !canEdit.value) return;
  const values = changed();
  saveFailure.value = "";
  issues.value = [];
  stale.value = false;
  saved.value = false;
  if (Object.keys(values).length === 0) return;
  saving.value = true;
  try {
    const outcome = await backups.save(values);
    if (outcome.ok) {
      saved.value = true;
      await load();
    } else if (outcome.kind === "stale") {
      await load();
      stale.value = true;
    } else if (outcome.issues.length) {
      issues.value = outcome.issues.map((issue) => translateIssue(issue).message);
    } else {
      saveFailure.value = translateError(outcome.error);
    }
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <div class="narrow">
    <h1>{{ t("backup.title") }}</h1>
    <p class="lead">{{ t("backup.lead") }}</p>

    <p v-if="loadFailed" class="err" role="alert">
      {{ t("backup.load_failed") }}
      <button class="btn small" type="button" @click="load">{{ t("master.retry") }}</button>
    </p>

    <template v-else-if="doc">
      <fieldset data-test="backup-state">
        <legend>{{ t("backup.state_group") }}</legend>
        <p class="state" role="status">
          <span class="dot" :class="tone" aria-hidden="true" />
          <span data-test="sentence">{{ sentence }}</span>
        </p>
        <p v-if="doc.running" class="help" data-test="running"><BusySpinner small /> {{ t("backup.running") }}</p>
        <p v-if="doc.next_run && doc.state !== 'target_unusable'" class="help" data-test="next">
          {{ t("backup.next", { date: date(doc.next_run) }) }}
        </p>
        <div v-if="doc.owner" class="help" data-test="owner">
          <p>{{ t("backup.owner", { name: doc.owner.name }) }}</p>
          <p>{{ t("backup.owner_warning") }}</p>
        </div>
        <p v-if="doc.same_device" class="note warn" data-test="same-device">{{ t("backup.same_device") }}</p>
        <p v-else-if="doc.target_kind === 'network' || doc.target_kind === 'other_device'" class="help" data-test="target-kind">
          {{ t(`backup.target_kind.${doc.target_kind}`) }}
        </p>
        <p v-if="failure" class="err" role="alert" data-test="start-failure">{{ failure }}</p>
        <button
          v-if="!session.readOnly"
          class="btn primary"
          type="button"
          data-test="start"
          :disabled="!canStart || starting"
          @click="start"
        >
          {{ t("backup.start") }}
        </button>
      </fieldset>

      <fieldset data-test="backup-files">
        <legend>{{ t("backup.files") }}</legend>
        <p v-if="listFailure" class="err" role="alert" data-test="list-failure">{{ listFailure }}</p>
        <p v-if="!doc.items.length" class="help" data-test="empty">{{ t("backup.empty") }}</p>
        <table v-else class="table">
          <thead>
            <tr>
              <th scope="col">{{ t("backup.created") }}</th>
              <th scope="col">{{ t("backup.size") }}</th>
              <th v-if="!session.readOnly" scope="col"><span class="hidden">{{ t("backup.download") }}</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in doc.items" :key="item.name" data-test="file">
              <td :title="item.name">{{ date(item.created) }}</td>
              <td class="data">{{ size(item.size) }}</td>
              <td v-if="!session.readOnly" class="end">
                <button
                  class="btn small"
                  type="button"
                  data-test="download"
                  :disabled="fetching !== null"
                  @click="download(item.name)"
                >
                  <BusySpinner v-if="fetching === item.name" small />{{ t("backup.download") }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </fieldset>

      <BackupCopy
        v-if="doc.remote"
        :remote="doc.remote"
        :can-edit="canEdit"
        :read-only="session.readOnly"
        @changed="poll"
      />

      <form novalidate @submit.prevent="submit">
        <fieldset data-test="backup-settings">
          <legend>{{ t("backup.settings") }}</legend>
          <p v-if="saved" class="note" role="status" data-test="saved">{{ t("backup.saved") }}</p>
          <RestartButton v-if="!session.readOnly && (saved || doc.restart_required)" />
          <p v-if="stale" class="note warn" role="alert" data-test="stale">{{ t("backup.stale") }}</p>
          <p v-if="saveFailure" class="err" role="alert" data-test="save-failure">{{ saveFailure }}</p>
          <ul v-if="issues.length" class="err" role="alert" data-test="issues">
            <li v-for="(text, index) in issues" :key="index">{{ text }}</li>
          </ul>
          <p v-if="!doc.settings_editable" class="help" data-test="yaml">{{ t("backup.yaml") }}</p>
          <div class="row">
            <label class="check">
              <input id="backup-enabled" v-model="form.enabled" type="checkbox" :disabled="!canEdit" />
              {{ t("backup.enabled") }}
            </label>
            <div class="field">
              <label for="backup-time">{{ t("backup.time") }}</label>
              <input id="backup-time" v-model="form.time" class="data" type="time" :disabled="!canEdit" />
            </div>
            <div class="field">
              <label for="backup-keep">{{ t("backup.keep") }}</label>
              <input id="backup-keep" v-model="form.keep" class="data" inputmode="numeric" :disabled="!canEdit" />
              <span class="help">{{ t("backup.keep_help") }}</span>
            </div>
            <div class="field wide">
              <label for="backup-target">{{ t("backup.target") }}</label>
              <input
                id="backup-target"
                v-model="form.target"
                class="data"
                :placeholder="t('backup.target_standard')"
                :disabled="!canEdit"
              />
              <span class="help">{{ t("backup.target_help") }}</span>
              <span v-if="doc.folder" class="help path" data-test="folder">{{ t("backup.folder", { folder: doc.folder }) }}</span>
            </div>
          </div>
        </fieldset>
        <p v-if="session.readOnly" class="note" data-test="read-only-note">{{ t("access.read_only") }}</p>
        <div v-if="canEdit" class="bar">
          <span />
          <button class="btn primary" type="submit" data-test="save" :disabled="saving">
            <BusySpinner v-if="saving" small />{{ t("backup.save") }}
          </button>
        </div>
      </form>
    </template>
  </div>
</template>

<style scoped>
.narrow {
  max-width: 780px;
}
.state {
  display: flex;
  align-items: baseline;
  gap: 8px;
}
.dot {
  flex: none;
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: var(--ok);
}
.dot.warn {
  background: var(--warn);
}
.dot.bad {
  background: var(--bad);
}
.row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px 18px;
}
.check {
  display: flex;
  align-items: center;
  gap: 8px;
  grid-column: 1 / -1;
}
.check input {
  width: auto;
}
.path {
  overflow-wrap: anywhere;
}
.bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  justify-content: space-between;
}
.end {
  text-align: right;
}
.hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
}
@media (max-width: 760px) {
  .row {
    grid-template-columns: minmax(0, 1fr);
  }
  .bar .btn {
    width: 100%;
  }
}
</style>

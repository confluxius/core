<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { ApiError } from "../api/client";
import type { BackupRemote, BackupRemoteSettings } from "../api/types";
import { copyText } from "../clipboard";
import { useBackups } from "../stores/backups";
import { language, t, translateError } from "../text";
import { FIELD_HELP } from "../help/topics";
import BusySpinner from "./BusySpinner.vue";
import HelpLink from "./HelpLink.vue";

const props = defineProps<{ remote: BackupRemote; canEdit: boolean; readOnly: boolean }>();
const emit = defineEmits<{ changed: [] }>();

const backups = useBackups();
/** As the form starts: without a saved server with the password, the simpler login. */
const initial = (from: BackupRemoteSettings): BackupRemoteSettings => ({ ...from, auth: from.host ? from.auth : "password" });
const form = reactive<BackupRemoteSettings>(initial(props.remote.settings));
/** Only what is typed: a saved password never comes to the page. */
const password = ref("");
/** The key the server showed at a test, until it is confirmed or the server changes. */
const scanned = ref<{ host_key: string; fingerprint: string; changed: boolean } | null>(null);
const busy = ref<"test" | "save" | "copy" | null>(null);
const failure = ref("");
const tested = ref(false);
const saved = ref(false);
const copied = ref(false);

const KEYS: readonly (keyof BackupRemoteSettings)[] = ["enabled", "host", "port", "user", "folder", "host_key", "auth"];
const LOGINS = ["password", "key"] as const;

/** The new password to send; none with the login by key. */
const typed = computed(() => (form.auth === "password" ? password.value : ""));

const dirty = computed(() => {
  const before = initial(props.remote.settings);
  return typed.value !== "" || KEYS.some((key) => String(form[key]).trim() !== String(before[key]));
});

/** What was saved elsewhere comes in, unless something is typed here. */
watch(
  () => props.remote.settings,
  (now) => {
    if (busy.value === null && !dirty.value) Object.assign(form, initial(now));
  },
);

/** The confirmed key belongs to one server: another name or port needs a new check. */
watch(
  () => [form.host, form.port],
  () => {
    const before = props.remote.settings;
    if (form.host.trim() !== before.host || Number(form.port) !== before.port) form.host_key = "";
    else form.host_key = before.host_key;
    scanned.value = null;
    tested.value = false;
  },
);

const port = computed(() => (/^\d+$/.test(String(form.port).trim()) ? Number(form.port) : 0));
/** The saved password is for one server and user only; the platform sends it nowhere else. */
const sameLogin = computed(() => {
  const before = props.remote.settings;
  return form.host.trim() === before.host && port.value === before.port && form.user.trim() === before.user;
});
const missing = computed(() => form.auth === "password" && !typed.value && !(props.remote.password_set && sameLogin.value));
const again = computed(() => missing.value && props.remote.password_set);
/** Saved as switched on, but the password is not there any more, as after a restore. */
const lost = computed(() => {
  const { enabled, auth } = props.remote.settings;
  return missing.value && enabled && auth === "password" && !props.remote.password_set;
});
const confirmed = computed(() => (form.host_key === props.remote.settings.host_key ? props.remote.fingerprint : null));
const target = computed(() => {
  const device = props.remote.device_folder?.split("/").pop() ?? "";
  let folder = form.folder.trim();
  while (folder.endsWith("/")) folder = folder.slice(0, -1);
  return folder ? `${folder}/${device}` : device;
});

function date(iso: string): string {
  return new Date(iso).toLocaleString(language.value, { dateStyle: "medium", timeStyle: "short" });
}

function problem(code: string | null): string {
  if (code === null) return "";
  const text = t(`error.${code}`);
  return text === `error.${code}` ? code : text;
}

function settings(): Omit<BackupRemoteSettings, "enabled"> & { password?: string } {
  return {
    host: form.host.trim(),
    port: port.value,
    user: form.user.trim(),
    folder: form.folder.trim(),
    host_key: form.host_key,
    auth: form.auth,
    ...(typed.value ? { password: typed.value } : {}),
  };
}

async function run(kind: "test" | "save" | "copy", work: () => Promise<void>): Promise<void> {
  busy.value = kind;
  failure.value = "";
  tested.value = false;
  saved.value = false;
  try {
    await work();
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
    failure.value = translateError(error);
  } finally {
    busy.value = null;
  }
}

/** Ask the server for its key and show it. Nothing of the login goes out for that. */
async function ask(changed: boolean): Promise<void> {
  const [host, at] = [form.host.trim(), port.value];
  const found = await backups.scan(host, at);
  if (form.host.trim() === host && port.value === at) scanned.value = { ...found, changed };
}

/** Test the connection. A server that is not confirmed yet, or shows another key than the
 * confirmed one, is asked about first. */
const test = () =>
  run("test", async () => {
    scanned.value = null;
    if (!form.host_key) return ask(false);
    try {
      await backups.test(settings());
    } catch (error) {
      if (error instanceof ApiError && error.code === "copy_host_key_changed") return ask(true);
      throw error;
    }
    tested.value = true;
  });

async function confirm(): Promise<void> {
  if (!scanned.value) return;
  form.host_key = scanned.value.host_key;
  await test();
}

const save = () =>
  run("save", async () => {
    const outcome = await backups.save({ remote: { enabled: form.enabled, ...settings() } });
    if (outcome.ok) {
      saved.value = true;
      password.value = "";
      emit("changed");
    } else if (outcome.kind === "stale") {
      emit("changed");
      failure.value = t("backup.stale");
    } else {
      failure.value = translateError(outcome.error);
    }
  });

const copyNow = () =>
  run("copy", async () => {
    await backups.copyNow();
    emit("changed");
  });

async function copyKey(): Promise<void> {
  if (props.remote.public_key) copied.value = await copyText(props.remote.public_key);
}
</script>

<template>
  <fieldset data-test="backup-copy">
    <legend>{{ t("backup.copy.title") }}</legend>
    <p class="help">{{ t("backup.copy.lead") }}</p>
    <p v-if="!remote.available" class="note" data-test="copy-unavailable">{{ t("backup.copy.unavailable") }}</p>
    <template v-else>
      <p v-if="remote.running" class="help" data-test="copy-running"><BusySpinner small /> {{ t("backup.copy.running") }}</p>
      <p v-else-if="remote.last_error" class="err" data-test="copy-error">
        {{ t("backup.copy.failed", { reason: problem(remote.last_error) }) }}
      </p>
      <p v-else-if="remote.last_copy" class="help" data-test="copy-last">
        {{ t("backup.copy.last", { date: date(remote.last_copy) }) }}
      </p>
      <p v-else-if="remote.active" class="help" data-test="copy-none">{{ t("backup.copy.none") }}</p>

      <template v-if="!readOnly">
        <label class="check">
          <input v-model="form.enabled" type="checkbox" data-test="copy-enabled" :disabled="!canEdit" />
          {{ t("backup.copy.enabled") }}
        </label>
        <div class="row">
          <div class="field">
            <label for="copy-host">{{ t("backup.copy.host") }}</label>
            <input id="copy-host" v-model="form.host" class="data" autocomplete="off" spellcheck="false" :disabled="!canEdit" />
          </div>
          <div class="field">
            <label for="copy-port">{{ t("backup.copy.port") }}</label>
            <input id="copy-port" v-model="form.port" class="data" inputmode="numeric" :disabled="!canEdit" />
          </div>
          <div class="field">
            <label for="copy-user">{{ t("backup.copy.user") }}</label>
            <input id="copy-user" v-model="form.user" class="data" autocomplete="off" spellcheck="false" :disabled="!canEdit" />
          </div>
          <div class="field">
            <label for="copy-folder">{{ t("backup.copy.folder") }}</label>
            <input id="copy-folder" v-model="form.folder" class="data" spellcheck="false" :disabled="!canEdit" />
            <span class="help">{{ t("backup.copy.folder_help") }}</span>
            <span v-if="target" class="help path" data-test="copy-target">{{ t("backup.copy.target", { folder: target }) }}</span>
          </div>
        </div>

        <div class="login" role="radiogroup" :aria-label="t('backup.copy.auth')">
          <span>{{ t("backup.copy.auth") }}</span>
          <label v-for="way in LOGINS" :key="way" class="check">
            <input v-model="form.auth" type="radio" name="copy-auth" :value="way" :disabled="!canEdit" :data-test="`copy-auth-${way}`" />
            {{ t(`backup.copy.auth_${way}`) }}
          </label>
        </div>
        <div v-if="form.auth === 'password'" class="field">
          <label for="copy-password">{{ t("backup.copy.password") }}</label>
          <input
            id="copy-password"
            v-model="password"
            class="data"
            type="password"
            autocomplete="new-password"
            spellcheck="false"
            aria-describedby="copy-password-help"
            :disabled="!canEdit"
          />
          <span v-if="lost" class="err" data-test="copy-password-lost">{{ t("backup.copy.password_lost") }}</span>
          <span v-if="again" id="copy-password-help" class="help" data-test="copy-password-again">
            {{ t("backup.copy.password_again") }}
          </span>
          <span v-else id="copy-password-help" class="help" data-test="copy-password-help">
            <template v-if="remote.password_set">{{ t("backup.copy.password_keep") }}{{ " " }}</template>{{ t("backup.copy.password_help") }}
            <HelpLink :topic="FIELD_HELP.backup" />
          </span>
        </div>
        <div v-else-if="remote.public_key" class="key">
          <label for="copy-key">{{ t("backup.copy.key") }}</label>
          <textarea id="copy-key" class="data" rows="3" readonly :value="remote.public_key" data-test="copy-key" />
          <span class="help">{{ t("backup.copy.key_help") }} <HelpLink :topic="FIELD_HELP.backup" /></span>
          <div>
            <button class="btn small" type="button" data-test="copy-key-button" @click="copyKey">
              {{ t("backup.copy.key_copy") }}
            </button>
            <output v-if="copied" class="help"> {{ t("backup.copy.key_copied") }}</output>
          </div>
        </div>

        <div class="trust">
          <div v-if="scanned" class="note warn" role="alert" data-test="copy-scanned">
            <p v-if="scanned.changed" class="err">{{ t("backup.copy.changed") }}</p>
            <p class="path">{{ t("backup.copy.scanned", { fingerprint: scanned.fingerprint }) }}</p>
            <p>{{ t("backup.copy.scanned_help") }} <HelpLink :topic="FIELD_HELP.backupFingerprint" /></p>
            <button class="btn small primary" type="button" data-test="copy-confirm" :disabled="busy !== null" @click="confirm">
              {{ t("backup.copy.confirm") }}
            </button>
          </div>
          <p v-else-if="confirmed" class="help path" data-test="copy-fingerprint">
            {{ t("backup.copy.confirmed", { fingerprint: confirmed }) }}
          </p>
          <p v-else-if="form.host_key" class="help" data-test="copy-confirmed-new">{{ t("backup.copy.confirmed_new") }}</p>
          <p v-else class="help" data-test="copy-unconfirmed">{{ t("backup.copy.unconfirmed") }}</p>
        </div>

        <p v-if="failure" class="err" role="alert" data-test="copy-failure">{{ failure }}</p>
        <output v-if="tested" class="note" data-test="copy-tested">{{ t("backup.copy.tested") }}</output>
        <output v-if="saved" class="note" data-test="copy-saved">{{ t("backup.copy.saved") }}</output>

        <div v-if="canEdit" class="bar">
          <button
            class="btn"
            type="button"
            data-test="copy-test"
            :disabled="busy !== null || !form.host.trim() || !form.user.trim() || missing"
            @click="test"
          >
            <BusySpinner v-if="busy === 'test'" small />{{ t("backup.copy.test") }}
          </button>
          <button
            class="btn"
            type="button"
            data-test="copy-now"
            :disabled="busy !== null || !remote.active || dirty || remote.running"
            @click="copyNow"
          >
            <BusySpinner v-if="busy === 'copy'" small />{{ t("backup.copy.now") }}
          </button>
          <button class="btn primary" type="button" data-test="copy-save" :disabled="busy !== null || !dirty || (form.enabled && again)" @click="save">
            <BusySpinner v-if="busy === 'save'" small />{{ t("backup.copy.save") }}
          </button>
        </div>
      </template>
    </template>
  </fieldset>
</template>

<style scoped>
.row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px 18px;
  margin: 12px 0;
}
.check {
  display: flex;
  align-items: center;
  gap: 8px;
}
.check input {
  width: auto;
}
.login {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
  margin: 12px 0;
}
.key {
  display: grid;
  gap: 6px;
  margin: 12px 0;
}
.key textarea {
  resize: none;
  font-size: 0.85em;
  overflow-wrap: anywhere;
}
.trust {
  margin: 12px 0;
}
.path {
  overflow-wrap: anywhere;
}
.bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  justify-content: flex-end;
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

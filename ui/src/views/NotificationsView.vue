<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type { ApiError } from "../api/client";
import type { NotificationChannel } from "../api/types";
import { copyText } from "../clipboard";
import BusySpinner from "../components/BusySpinner.vue";
import ConfirmDialog from "../components/ConfirmDialog.vue";
import HelpLink from "../components/HelpLink.vue";
import NotificationDevices from "../components/NotificationDevices.vue";
import TelegramTarget from "../components/TelegramTarget.vue";
import { issuesOf } from "../guards";
import { FIELD_HELP } from "../help/topics";
import {
  chatComplete,
  draftOf,
  newTopic,
  nightComplete,
  sameServer,
  settingsKey,
  trialOf,
} from "../stores/notificationDraft";
import type { NotificationDraft } from "../stores/notificationDraft";
import { useNotifications } from "../stores/notifications";
import { useSession } from "../stores/session";
import { language, t, translateError, translateIssue } from "../text";

/** The fields whose refusal has a sentence of its own. */
const FIELDS = new Set([
  "after_minutes",
  "devices",
  "ntfy.server",
  "ntfy.topic",
  "ntfy.token",
  "telegram.token",
  "telegram.chat_id",
]);

const CHANNELS: readonly NotificationChannel[] = ["ntfy", "telegram"];

const store = useNotifications();
const session = useSession();
const doc = computed(() => store.doc);

const draft = ref<NotificationDraft | null>(null);
/** What the fields held when they were filled; as long as they still do, new answers refill them. */
let untouched = "";
/** What the platform had stored then, and the revision a change builds on. */
let basis: { key: string; revision: number | null } = { key: "", revision: null };

const asking = ref(false);
const copied = ref(false);
const saving = ref(false);
const saved = ref(false);
const stale = ref(false);
const saveFailure = ref("");
const trying = ref(false);
const triedAt = ref("");
const trialFailure = ref("");
const triedOver = ref<NotificationChannel>("ntfy");

const canEdit = computed(() => !session.readOnly && doc.value?.from_yaml === false);
const canSave = computed(
  () =>
    doc.value !== null &&
    draft.value !== null &&
    !saving.value &&
    nightComplete(doc.value, draft.value) &&
    chatComplete(draft.value),
);
const ownServerOpen = computed(() => doc.value?.ntfy.token_set === true || !doc.value?.ntfy.server.endsWith("//ntfy.sh"));
const tokenStored = computed(
  () => doc.value !== null && draft.value !== null && doc.value.ntfy.token_set && sameServer(doc.value, draft.value),
);

function fill(): void {
  if (doc.value === null) return;
  const suggestion = draft.value?.topic || newTopic();
  const next = draftOf(doc.value);
  if (canEdit.value && !doc.value.ntfy.topic_set) next.topic = suggestion;
  draft.value = next;
  untouched = JSON.stringify(next);
  rebase();
}

function rebase(): void {
  if (doc.value !== null) basis = { key: settingsKey(doc.value), revision: doc.value.revision };
}

// entries are never overwritten. A revision that left these settings alone is no conflict; with
// any other the old one stays, and saving then says that something changed.
watch(doc, (next) => {
  if (next === null) return;
  if (draft.value === null || JSON.stringify(draft.value) === untouched) fill();
  else if (settingsKey(next) === basis.key) rebase();
});

onMounted(() => {
  if (doc.value !== null) fill(); // read by another page
  store.start();
});
onBeforeUnmount(() => store.stop());

function date(iso: string): string {
  return new Date(iso).toLocaleString(language.value, { dateStyle: "medium", timeStyle: "short" });
}

async function copy(): Promise<void> {
  if (draft.value !== null) copied.value = await copyText(draft.value.topic);
}

function askTopic(): void {
  if (doc.value?.ntfy.topic_set) asking.value = true;
  else replaceTopic();
}

function replaceTopic(): void {
  asking.value = false;
  copied.value = false;
  if (draft.value !== null) draft.value.topic = newTopic();
}

function reason(error: ApiError): string {
  const issues = issuesOf(error.body);
  if (issues.length) return issues.map((issue) => translateIssue(issue).message).join(" ");
  const field = error.params.name;
  if (error.code === "invalid_parameter" && typeof field === "string" && FIELDS.has(field)) return t(`notifications.field.${field}`);
  return translateError(error);
}

async function trial(): Promise<void> {
  if (doc.value === null || draft.value === null) return;
  trying.value = true;
  triedAt.value = "";
  trialFailure.value = "";
  try {
    const refused = await store.test(trialOf(doc.value, draft.value));
    if (refused) trialFailure.value = reason(refused);
    else triedAt.value = new Date().toLocaleTimeString(language.value, { hour: "2-digit", minute: "2-digit" });
    triedOver.value = draft.value.channel;
  } finally {
    trying.value = false;
  }
}

async function submit(): Promise<void> {
  if (doc.value === null || draft.value === null || !canEdit.value || !canSave.value) return;
  saving.value = true;
  saved.value = false;
  stale.value = false;
  saveFailure.value = "";
  try {
    const refused = await store.save(doc.value, draft.value, basis.revision);
    await store.load();
    if (refused === null) {
      saved.value = true;
      fill();
    } else if (refused.code === "stale_revision") {
      stale.value = true;
      rebase(); // the person has been told: saving again is meant
    } else {
      saveFailure.value = reason(refused);
    }
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <div class="narrow">
    <h1>{{ t("notifications.title") }}</h1>
    <p class="lead">{{ t("notifications.lead") }}</p>

    <p v-if="store.failed" class="err" role="alert" data-test="load-failed">
      {{ t("notifications.load_failed") }}
      <button class="btn small" type="button" @click="store.load()">{{ t("master.retry") }}</button>
    </p>

    <form v-if="doc && draft" novalidate @submit.prevent="submit">
      <p v-if="doc.from_yaml" class="note" data-test="yaml">{{ t("notifications.yaml") }}</p>
      <label class="check enabled">
        <input id="notify-enabled" v-model="draft.enabled" type="checkbox" :disabled="!canEdit" />
        {{ t("notifications.enabled") }}
      </label>

      <fieldset>
        <legend>{{ t("notifications.target") }}</legend>
        <div class="channel" role="radiogroup" :aria-label="t('notifications.channel')">
          <span>{{ t("notifications.channel") }}</span>
          <label v-for="way in CHANNELS" :key="way" class="check">
            <input v-model="draft.channel" type="radio" name="channel" :value="way" :disabled="!canEdit" :data-test="`channel-${way}`" />
            {{ t(`notifications.channel_${way}`) }}
          </label>
        </div>
        <TelegramTarget v-if="draft.channel === 'telegram'" v-model="draft" :doc="doc" :disabled="!canEdit" :read-only="session.readOnly" />
        <template v-else>
          <p class="help">{{ t("notifications.target_help") }} <HelpLink :topic="FIELD_HELP.notificationsTarget" /></p>
          <p v-if="session.readOnly" data-test="topic-state">
            {{ t(doc.ntfy.topic_set ? "notifications.topic_set" : "notifications.topic_missing") }}
          </p>
          <div v-else class="field">
            <label for="ntfy-topic">{{ t("notifications.topic") }}</label>
            <div class="btn-row">
              <input id="ntfy-topic" v-model="draft.topic" class="data topic" autocomplete="off" spellcheck="false" :disabled="!canEdit" @input="copied = false" />
              <button class="btn" type="button" data-test="copy" @click="copy">
                {{ t(copied ? "notifications.copied" : "notifications.copy") }}
              </button>
              <button v-if="canEdit" class="btn" type="button" data-test="new-topic" @click="askTopic">
                {{ t("notifications.new_topic") }}
              </button>
            </div>
            <ConfirmDialog
              v-if="asking"
              :text="t('notifications.new_topic_question')"
              :confirm-label="t('notifications.new_topic_confirm')"
              @confirm="replaceTopic"
              @cancel="asking = false"
            />
          </div>

          <details class="own" :open="ownServerOpen">
            <summary>{{ t("notifications.own_server") }}</summary>
            <div class="field">
              <label for="ntfy-server">{{ t("notifications.server") }}</label>
              <input id="ntfy-server" v-model="draft.server" class="data" type="url" autocomplete="off" :disabled="!canEdit" />
              <span class="help">{{ t("notifications.server_help") }}</span>
            </div>
            <div v-if="!session.readOnly" class="field">
              <label for="ntfy-token">{{ t("notifications.token") }}</label>
              <input
                id="ntfy-token"
                v-model="draft.token"
                type="password"
                autocomplete="new-password"
                :placeholder="tokenStored ? t('notifications.token_set') : ''"
                :disabled="!canEdit || draft.removeToken"
              />
              <span class="help">{{ t("notifications.token_help") }}</span>
              <label v-if="tokenStored && canEdit" class="check">
                <input v-model="draft.removeToken" type="checkbox" data-test="token-remove" />
                {{ t("notifications.token_remove") }}
              </label>
            </div>
          </details>
        </template>

        <template v-if="!session.readOnly">
          <button class="btn" type="button" data-test="trial" :disabled="trying" @click="trial">
            <BusySpinner v-if="trying" small />{{ t("notifications.test") }}
          </button>
          <p v-if="triedAt" class="help" role="status" data-test="trial-ok">
            {{ t(triedOver === "telegram" ? "notifications.test_ok_telegram" : "notifications.test_ok", { time: triedAt }) }}
          </p>
          <p v-if="trialFailure" class="err" role="alert" data-test="trial-failure">{{ trialFailure }}</p>
        </template>
      </fieldset>

      <fieldset>
        <legend>{{ t("notifications.when") }}</legend>
        <div class="field">
          <label for="notify-after">{{ t("notifications.after") }}</label>
          <input id="notify-after" v-model="draft.after" class="data minutes" inputmode="numeric" :disabled="!canEdit" />
          <span class="help">{{ t("notifications.after_help") }}</span>
        </div>
        <label class="check">
          <input v-model="draft.backup" type="checkbox" :disabled="!canEdit" data-test="notify-backup" />
          {{ t("notifications.backup") }}
        </label>
        <span class="help">{{ t("notifications.backup_help") }}</span>
      </fieldset>

      <NotificationDevices v-model="draft" :doc="doc" :disabled="!canEdit" />

      <p class="note">{{ t("notifications.limits") }}</p>
      <p v-if="saved" class="note" role="status" data-test="saved">{{ t("notifications.saved") }}</p>
      <p v-if="stale" class="note warn" role="alert" data-test="stale">{{ t("notifications.stale") }}</p>
      <p v-if="saveFailure" class="err" role="alert" data-test="save-failure">{{ saveFailure }}</p>
      <p v-if="session.readOnly" class="note" data-test="read-only-note">{{ t("access.read_only") }}</p>
      <div v-if="canEdit" class="bar">
        <button class="btn primary" type="submit" data-test="save" :disabled="!canSave">
          <BusySpinner v-if="saving" small />{{ t("notifications.save") }}
        </button>
      </div>

      <fieldset data-test="delivery">
        <legend>{{ t("notifications.state") }}</legend>
        <p v-if="doc.delivery.problem" class="err" role="alert">
          {{ t("notifications.problem", { reason: t(`error.${doc.delivery.problem}`) }) }}
        </p>
        <p class="help">
          {{ doc.delivery.last_delivered ? t("notifications.last", { date: date(doc.delivery.last_delivered) }) : t("notifications.never") }}
        </p>
        <p v-if="doc.delivery.waiting" class="help">{{ t("notifications.waiting", { count: doc.delivery.waiting }) }}</p>
        <p v-if="doc.delivery.dropped" class="help">{{ t("notifications.dropped", { count: doc.delivery.dropped }) }}</p>
      </fieldset>
    </form>
  </div>
</template>

<style scoped>
.narrow {
  max-width: 780px;
}
.check {
  display: flex;
  align-items: center;
  gap: 8px;
}
.check input {
  width: auto;
  flex: none;
}
.enabled {
  margin-bottom: 18px;
}
.channel {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px;
  margin-bottom: 14px;
}
.topic {
  flex: 1 1 280px;
  min-width: 0;
}
.minutes {
  max-width: 120px;
}
.own {
  margin: 14px 0;
}
.own summary {
  cursor: pointer;
}
.own .field {
  margin-top: 12px;
}
.bar {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 18px;
}
@media (max-width: 760px) {
  .bar .btn {
    width: 100%;
  }
}
</style>

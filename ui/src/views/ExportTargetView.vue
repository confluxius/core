<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { ApiError } from "../api/client";
import type { Choice } from "../api/types";
import BusySpinner from "../components/BusySpinner.vue";
import ChoiceRow from "../components/exports/ChoiceRow.vue";
import DeliveryPanel from "../components/exports/DeliveryPanel.vue";
import RestartButton from "../components/RestartButton.vue";
import { useDevices } from "../stores/devices";
import { exportError } from "../stores/exportErrors";
import { changeOf, emptyDraft, settleDraft, shownChoice, statusOf, storedChoice, type Draft } from "../stores/exportSelection";
import { exportDevices, useExports } from "../stores/exports";
import { useSession } from "../stores/session";
import { language, t } from "../text";

const COUNTERS = ["sent", "pending", "dropped", "send_errors"];
/** Of a target that sends from the history: it queues nothing and drops nothing. */
const HISTORY_COUNTERS = ["sent", "refused", "send_errors"];

const exports = useExports();
const devices = useDevices();
const session = useSession();
const route = useRoute();
const router = useRouter();

const id = computed(() => String(route.params.id ?? ""));
const target = computed(() => exports.targets.find((x) => x.id === id.value) ?? null);
const draft = ref<Draft>(emptyDraft());
const busy = ref(false);
const failure = ref<string[]>([]);
const saved = ref(false);
/** It is saved, but the new state could not be read: the inputs stay as they are until then. */
const unread = ref(false);
const stayButton = ref<HTMLButtonElement | null>(null);
const cancelButton = ref<HTMLButtonElement | null>(null);
const removeButton = ref<HTMLButtonElement | null>(null);
const saveButton = ref<HTMLButtonElement | null>(null);
const restartNeeded = ref(false);
const asking = ref(false);
const removed = ref(false);
/** Where the person wanted to go while a change was open. */
const leaving = ref<string | null>(null);

const change = computed(() => (target.value ? changeOf(target.value.selection, draft.value) : null));
/** The target is in the interface's hands, and the person may change it. */
const canChange = computed(() => target.value?.editable === true && !session.readOnly);
const dirty = computed(() => !removed.value && canChange.value && change.value !== null);
const switchOn = computed(() => draft.value.newDevices ?? target.value?.selection?.new_devices ?? true);
const history = computed(() => target.value?.delivery ?? null);
const hasStatus = computed(() => {
  const t = target.value;
  if (!t) return false;
  return Object.keys(t.counters).length > 0 || history.value !== null;
});
const counterNames = computed(() => (history.value ? HISTORY_COUNTERS : COUNTERS));
const peer = computed(() => history.value?.peer || target.value?.connection?.peer || "");
// with the history off the position stays; of one that does not run, nobody knows
const positionLost = computed(
  () => !!history.value && history.value.state !== null && history.value.state !== "history_off",
);
const shownDevices = computed(() => exportDevices());

// The draft lies over what is stored: new data takes out what arrived or never was a change,
// and nothing else of it.
watch(
  target,
  (after, before) => {
    if (before && after && before.id === after.id) {
      draft.value = settleDraft(draft.value, before.selection, after.selection);
      if (unread.value) {
        unread.value = false;
        saved.value = !dirty.value;
      }
    } else if (!after) {
      // gone: what was typed belongs to it and not to a later target of the same id
      draft.value = emptyDraft();
      unread.value = false;
      asking.value = false;
    }
  },
  { flush: "sync" },
);
watch(dirty, (now) => {
  if (now) saved.value = false;
  else leaving.value = null;
});
watch(id, () => {
  draft.value = emptyDraft();
  failure.value = [];
  saved.value = false;
  unread.value = false;
  asking.value = false;
});
// a question gets the focus on the answer that changes nothing
watch(leaving, async (to) => {
  if (!to) return;
  await nextTick();
  stayButton.value?.focus();
});

const removeGuard = router.beforeEach((to, from) => {
  if (from.name !== "export-target" || !session.token || !dirty.value || unread.value) return true;
  if (to.fullPath === from.fullPath) return true;
  leaving.value = to.fullPath;
  return false;
});

function holdUnload(event: BeforeUnloadEvent): void {
  if (!dirty.value || unread.value || !session.token) return;
  event.preventDefault();
  event.returnValue = "";
}

onMounted(() => {
  window.addEventListener("beforeunload", holdUnload);
  devices.start();
  void exports.loadPlugins();
  exports.startPolling();
});
onBeforeUnmount(() => {
  window.removeEventListener("beforeunload", holdUnload);
  removeGuard();
  exports.stopPolling();
  devices.stop();
});

function discard(): void {
  const to = leaving.value;
  draft.value = emptyDraft();
  leaving.value = null;
  if (to) void router.push(to);
}

/** The question goes, and with it what had the focus: it goes on to saving. */
async function stay(): Promise<void> {
  leaving.value = null;
  await nextTick();
  saveButton.value?.focus();
}

async function ask(): Promise<void> {
  asking.value = true;
  await nextTick();
  cancelButton.value?.focus();
}

async function cancelRemove(): Promise<void> {
  if (busy.value) return;
  asking.value = false;
  await nextTick();
  removeButton.value?.focus();
}

function pick(uid: string, choice: Choice): void {
  unread.value = false;
  draft.value = { ...draft.value, devices: { ...draft.value.devices, [uid]: choice } };
}

function turn(event: Event): void {
  unread.value = false;
  draft.value = { ...draft.value, newDevices: (event.target as HTMLInputElement).checked };
}

async function save(): Promise<void> {
  if (busy.value || !change.value || !target.value) return;
  busy.value = true;
  failure.value = [];
  saved.value = false;
  try {
    const reply = await session.api.send<{ restart_required?: boolean }>("PUT", "/api/v1/exports/selection", {
      base_revision: exports.revision,
      targets: { [target.value.id]: change.value },
    });
    if (reply.restart_required === true) restartNeeded.value = true;
    if (await exports.load()) saved.value = !dirty.value;
    else unread.value = true;
  } catch (caught) {
    if (!(caught instanceof ApiError)) throw caught;
    // the platform may have it although it did not say so
    const read = await exports.load();
    if (read && !dirty.value) saved.value = true;
    else failure.value = exportError(caught);
  } finally {
    busy.value = false;
  }
}

async function remove(): Promise<void> {
  if (busy.value || !target.value) return;
  busy.value = true;
  failure.value = [];
  try {
    await session.api.send("DELETE", `/api/v1/integrations/${encodeURIComponent(target.value.id)}`, {
      base_revision: exports.revision,
    });
    removed.value = true;
    await router.push("/exporte");
  } catch (caught) {
    if (!(caught instanceof ApiError)) throw caught;
    asking.value = false;
    // of a target at a server it is not only a password that stays stored
    const server = (target.value?.delivery ?? null) !== null;
    await exports.load();
    failure.value =
      server && caught.code === "secret_store_unavailable"
        ? [t("exports.error.remove.server.secret_store_unavailable")]
        : exportError(caught);
  } finally {
    busy.value = false;
  }
}

const number = (value: number) => new Intl.NumberFormat(language.value).format(value);
</script>

<template>
  <div class="export-target">
    <p><RouterLink to="/exporte">{{ t("exports.back") }}</RouterLink></p>
    <p v-if="!exports.loaded && !exports.failure" class="help">{{ t("exports.loading") }}</p>
    <p v-else-if="!exports.loaded && exports.failure" class="note bad" role="alert">
      {{ exportError(exports.failure).join(" ") }}
    </p>
    <div v-else-if="!target" data-test="target-gone">
      <p>{{ t("exports.gone") }}</p>
      <RouterLink to="/exporte">{{ t("exports.title") }}</RouterLink>
    </div>
    <template v-else>
      <div data-test="target-head">
        <h1>{{ target.title || target.id }}</h1>
        <p class="lead">
          {{ exports.pluginName(target.plugin) }} ·
          <span class="dot" :class="statusOf(target).tone" aria-hidden="true" />{{ t(statusOf(target).key) }}
          <template v-if="peer">· {{ peer }}</template>
        </p>
      </div>
      <p v-if="session.readOnly" class="note" data-test="read-only-note">{{ t("access.read_only") }}</p>
      <p v-else-if="!target.editable" class="note">{{ t("exports.yaml_help") }}</p>
      <p v-if="target.file_filter" class="note">{{ t("exports.file_filter_help") }}</p>
      <fieldset v-if="hasStatus" class="group" data-test="target-status">
      <legend>{{ t("exports.target.status") }}</legend>
      <dl v-if="Object.keys(target.counters).length > 0" class="counters" data-test="target-counters">
        <div v-for="name in counterNames" :key="name">
          <dt>{{ t(`exports.counter.${name}`) }}</dt>
          {{ " " }}
          <dd class="data">{{ number(target.counters[name] ?? 0) }}</dd>
        </div>
      </dl>
      <p v-if="history && Object.keys(target.counters).length > 0" class="help">
        {{ t("exports.counter.since_start") }}
      </p>
      <DeliveryPanel v-if="history" :delivery="history" :running="target.state === 'running'" />
      </fieldset>

      <fieldset class="group" data-test="target-selection">
      <legend>{{ t("exports.target.selection") }}</legend>
      <label class="switch">
        <input type="checkbox" :checked="switchOn" :disabled="!canChange" data-test="new-devices" @change="turn" />
        <span>{{ t("exports.new_devices") }}</span>
      </label>
      <p class="help">{{ t("exports.new_devices.help") }}</p>

      <ul class="list">
        <li v-for="device in shownDevices" :key="device.uid">
          <ChoiceRow
            :id="device.uid"
            :label="device.name"
            :detail="device.group"
            :own="devices.entitiesOf(device.uid)"
            :model-value="shownChoice(target.selection, draft, device.uid)"
            :before="storedChoice(target.selection, device.uid)"
            :disabled="!canChange"
            @update:model-value="pick(device.uid, $event)"
          />
        </li>
      </ul>
      </fieldset>

      <div
        v-if="leaving"
        class="note"
        role="alertdialog"
        :aria-label="t('exports.leave')"
        data-test="leave-confirm"
        @keydown.esc="stay"
      >
        <p>{{ t("exports.leave") }}</p>
        <div class="buttons">
          <button class="btn danger" type="button" data-test="leave-discard" @click="discard">{{ t("exports.leave.discard") }}</button>
          <button ref="stayButton" class="btn" type="button" data-test="leave-stay" @click="stay">{{ t("exports.leave.stay") }}</button>
        </div>
      </div>
      <div v-if="failure.length" class="note bad" role="alert" data-test="target-failure">
        <p v-for="line in failure" :key="line">{{ line }}</p>
      </div>
      <p v-if="saved || unread" class="note ok" role="status" data-test="target-saved">
        {{ t(unread ? "exports.saved_unread" : "exports.saved") }}
      </p>
      <div v-if="restartNeeded" class="note" role="status">
        <p>{{ t("devices.restart_needed") }}</p>
        <RestartButton />
      </div>

      <template v-if="canChange">
        <div class="buttons">
          <button
            ref="saveButton"
            class="btn primary"
            type="button"
            :disabled="busy || !dirty || unread"
            data-test="save-selection"
            @click="save"
          >
            {{ t("exports.save") }}
          </button>
          <button ref="removeButton" class="btn" type="button" :disabled="busy" data-test="remove-target" @click="ask">
            {{ t("exports.remove") }}
          </button>
          <BusySpinner v-if="busy" small />
        </div>
        <div
          v-if="asking"
          class="note question danger-question"
          role="alertdialog"
          :aria-label="t('exports.remove.title')"
          data-test="remove-confirm"
          @keydown.esc="cancelRemove"
        >
          <p>
            <b>{{ t("exports.remove.title") }}</b><br />
            {{ t(history ? "exports.remove.text.history" : "exports.remove.text") }}
            <template v-if="positionLost">{{ t("exports.remove.text.history.position") }}</template>
          </p>
          <div class="buttons">
            <button class="btn danger" type="button" :disabled="busy" data-test="confirm-remove" @click="remove">
              {{ t("exports.remove.confirm") }}
            </button>
            <button
              ref="cancelButton"
              class="btn"
              type="button"
              :disabled="busy"
              data-test="cancel-remove"
              @click="cancelRemove"
            >
              {{ t("devices.cancel") }}
            </button>
          </div>
        </div>
      </template>
    </template>
  </div>
</template>

<style scoped>
.export-target {
  max-width: 48rem;
}
.dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  margin-right: 6px;
  border-radius: 50%;
  background: var(--ok);
}
.dot.warn {
  background: var(--warn);
}
.dot.bad {
  background: var(--bad);
}
.dot.idle {
  background: var(--fg-dim);
}
.counters {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 22px;
  margin: 0 0 14px;
}
.counters div {
  display: flex;
  gap: 4px;
  align-items: baseline;
}
.counters dt {
  color: var(--fg-dim);
  font-weight: 400;
}
.counters dd {
  margin: 0;
}
.switch {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-top: 14px;
}
.switch input {
  width: 1.1rem;
  height: 1.1rem;
  min-width: 0;
  margin: 0;
}
.list {
  list-style: none;
  padding: 0;
  margin: 12px 0 16px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-2);
}
.list li {
  padding: 10px 14px;
}
.list li + li {
  border-top: 1px solid var(--line);
}
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-top: 8px;
}
.question {
  margin-top: 14px;
}
</style>

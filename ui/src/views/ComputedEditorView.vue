<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter, type RouteLocationNormalized } from "vue-router";
import BusySpinner from "../components/BusySpinner.vue";
import ConfirmDialog from "../components/ConfirmDialog.vue";
import FindingList from "../components/computed/FindingList.vue";
import ValueCard from "../components/computed/ValueCard.vue";
import DisplayChooser from "../components/DisplayChooser.vue";
import SendTo from "../components/exports/SendTo.vue";
import RestartButton from "../components/RestartButton.vue";
import RoleChooser from "../components/RoleChooser.vue";
import { useComputedEditor } from "../stores/computedEditor";
import { MAX_VALUES, ownUid, readersOf } from "../stores/computedDraft";
import { useDevices } from "../stores/devices";
import { useSession } from "../stores/session";
import { t } from "../text";

const editor = useComputedEditor();
const devices = useDevices();
const session = useSession();
const route = useRoute();
const router = useRouter();

const isEditor = (to: RouteLocationNormalized) => to.name === "computed-new" || to.name === "computed-edit";
/** The device a route of this page names; null: a new one. */
const targetOf = (to: RouteLocationNormalized) =>
  to.name === "computed-edit" ? String(to.params.instance) : null;
const shown = (to: RouteLocationNormalized) =>
  targetOf(to) === null ? editor.isNew : targetOf(to) === editor.instance;

/** The open question of the page: removing a value, or leaving with unsaved changes. */
interface Question {
  kind: "remove" | "leave";
  text: string;
  yes: () => void;
}
const ask = ref<Question | null>(null);
// the way out the person agreed to: the guard lets it pass once
let agreed: string | null = null;
function answer(): void {
  const question = ask.value;
  ask.value = null;
  question?.yes();
}
function askLeave(text: string, to: RouteLocationNormalized): false {
  ask.value = {
    kind: "leave",
    text,
    yes: () => {
      agreed = to.fullPath;
      void router.push(to.fullPath);
    },
  };
  return false;
}

// A guard of the router and not of the route record: it also sees the way to another device,
// which keeps this page. Without a session nothing is asked, the draft is kept.
const removeGuard = router.beforeEach((to, from) => {
  if (!isEditor(from) || !session.token || !editor.dirty) return true;
  if (isEditor(to) && shown(to)) return true;
  if (agreed === to.fullPath) {
    agreed = null;
    return true;
  }
  return askLeave(t("computed.editor.leave"), to);
});

function holdUnload(event: BeforeUnloadEvent): void {
  if (!editor.dirty || !session.token) return;
  event.preventDefault();
  event.returnValue = "";
}

const loading = ref(false);
async function open(id: string | null): Promise<void> {
  loading.value = true;
  try {
    await editor.load(id);
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  window.addEventListener("beforeunload", holdUnload);
  devices.start();
  void open(targetOf(route));
});
onBeforeUnmount(() => {
  window.removeEventListener("beforeunload", holdUnload);
  removeGuard();
  devices.stop();
  // an expired session sends the person to the login page: they come back to their inputs
  if (!session.token && session.expired) editor.pause();
  else editor.discard();
});

watch(
  () => route.fullPath,
  () => {
    if (isEditor(route) && !shown(route)) {
      editor.discard();
      void open(targetOf(route));
    }
  },
);
// once the new device exists the address names it
watch(
  () => editor.isNew,
  (isNew) => {
    if (!isNew && editor.status === "ready" && route.name === "computed-new") {
      void router.replace({ name: "computed-edit", params: { instance: editor.instance } });
    }
  },
);

const heading = computed(() => t(editor.isNew ? "computed.editor.title.new" : "computed.editor.title.edit"));
const titleGap = computed(() => editor.showGaps && editor.title.trim() === "");
const sourcesFor = (key: string) => {
  const own = ownUid(editor.instance, key);
  return editor.allSources.filter((option) => option.uid !== own);
};

function removeValue(key: string): void {
  const value = editor.values.find((v) => v.key === key);
  if (!value) return;
  const name = value.name || t("computed.value.unnamed");
  const readers = readersOf(editor.values, editor.instance, key).map((v) => v.name || t("computed.value.unnamed"));
  const question = readers.length
    ? t("computed.editor.remove.read_by", { name, readers: readers.join(", ") })
    : t("computed.editor.remove", { name });
  ask.value = { kind: "remove", text: question, yes: () => editor.remove(key) };
}
</script>

<template>
  <div class="computed-editor">
    <p><RouterLink :to="{ name: 'devices' }" data-test="editor-back">{{ t("computed.editor.back") }}</RouterLink></p>
    <h1>{{ heading }}</h1>

    <div v-if="editor.status !== 'ready'" data-test="editor-status" role="status">
      <p v-if="editor.status === 'loading'"><BusySpinner small /> {{ t("computed.editor.loading") }}</p>
      <template v-else>
        <p class="note" :class="{ bad: editor.status === 'error' }">{{ t(`computed.editor.status.${editor.status}`) }}</p>
        <p v-for="line in editor.failure" :key="line" class="help">{{ line }}</p>
        <button v-if="editor.status === 'error'" class="btn" type="button" :disabled="loading" data-test="editor-retry" @click="editor.reload()">
          {{ t("computed.editor.retry") }}
        </button>
      </template>
    </div>

    <form v-else @submit.prevent="editor.save()">
      <p class="lead">{{ t("computed.editor.lead") }}</p>
      <p v-if="editor.restored" class="note" data-test="editor-restored">{{ t("computed.editor.restored") }}</p>

      <fieldset class="group" data-test="editor-group-device">
      <legend>{{ t("computed.editor.group.device") }}</legend>
      <div class="field">
        <label for="computed-title">{{ t("computed.editor.name") }}</label>
        <input
          id="computed-title"
          v-model="editor.title"
          maxlength="80"
          autocomplete="off"
          :aria-invalid="titleGap ? 'true' : undefined"
          data-test="editor-title"
          @keydown.enter.prevent
        />
        <span v-if="titleGap" class="err" role="alert" data-test="editor-title-gap">{{ t("computed.gap.required") }}</span>
      </div>
      </fieldset>

      <div v-if="editor.result.global.length" data-test="editor-global">
        <FindingList :findings="editor.result.global" />
      </div>
      <p v-if="editor.result.unavailable" class="note" data-test="editor-preview-unavailable">
        {{ t("computed.editor.preview_unavailable") }}
      </p>

      <fieldset class="group" data-test="editor-group-values">
      <legend>{{ t("computed.editor.group.values") }}</legend>
      <div class="cards" @keydown.enter="($event.target as HTMLElement).tagName === 'INPUT' && $event.preventDefault()">
        <ValueCard
          v-for="value in editor.values"
          :key="value.key"
          :value="value"
          :before="editor.storedValue(value.key)"
          :open="editor.openKey === value.key"
          :locked="editor.locked(value.key)"
          :catalog="editor.catalog"
          :sources="sourcesFor(value.key)"
          :result="editor.cardResult(value.key)"
          :show-gaps="editor.showGaps"
          @update:value="editor.update($event)"
          @toggle="editor.toggle(value.key)"
          @copy="editor.copyOf(value.key)"
          @remove="removeValue(value.key)"
        />
      </div>
      <ConfirmDialog
        v-if="ask?.kind === 'remove'"
        :text="ask.text"
        :confirm-label="t('confirm.remove')"
        danger
        @confirm="answer"
        @cancel="ask = null"
      />
      <div class="buttons">
        <button class="btn" type="button" :disabled="editor.values.length >= MAX_VALUES" data-test="editor-add" @click="editor.addValue()">
          {{ t("computed.editor.add") }}
        </button>
        <button class="btn" type="button" data-test="editor-refresh" @click="editor.recheck()">
          {{ t("computed.editor.refresh") }}
        </button>
      </div>
      </fieldset>

      <template v-if="!editor.isNew && editor.device">
        <RoleChooser
          :roles="editor.roles"
          :device-uid="editor.device.uid"
          :points="editor.points"
          :initial="editor.initialRoles"
          @update:roles="editor.setRoles($event)"
        />
        <DisplayChooser
          :selection="editor.selection"
          :reset="editor.resetDisplay"
          :device="editor.device"
          @update:selection="editor.selectionEdit = $event"
          @update:reset="editor.resetDisplay = $event"
        />
        <SendTo
          v-if="editor.sendTargets"
          v-model:picks="editor.sendPicks"
          :device-uid="editor.device.uid"
          :targets="editor.sendTargets"
        />
        <p v-else class="help" data-test="send-unavailable">{{ t("computed.editor.sendto.unavailable") }}</p>
      </template>
      <p v-else-if="editor.isNew" class="help" data-test="send-later">{{ t("computed.editor.sendto.later") }}</p>

      <div v-if="editor.failure.length" class="note bad" role="alert" data-test="editor-failure">
        <p v-for="line in editor.failure" :key="line">{{ line }}</p>
        <button v-if="editor.changedElsewhere" class="btn" type="button" data-test="editor-reload" @click="editor.reload()">
          {{ t("computed.editor.reload") }}
        </button>
      </div>
      <p v-if="editor.saved" class="note" role="status" data-test="editor-saved">{{ t("computed.editor.saved") }}</p>
      <div v-if="editor.restartNeeded" class="note" role="status" data-test="editor-restart">
        <p>{{ t("devices.restart_needed") }}</p>
        <RestartButton />
      </div>

      <p class="help">{{ t("computed.editor.save.help") }}</p>
      <ConfirmDialog
        v-if="ask?.kind === 'leave'"
        :text="ask.text"
        :confirm-label="t('confirm.leave')"
        @confirm="answer"
        @cancel="ask = null"
      />
      <div class="buttons">
        <button class="btn primary" type="button" :disabled="editor.busy || editor.changedElsewhere" data-test="editor-save" @click="editor.save()">
          <BusySpinner v-if="editor.busy" small />
          {{ t("computed.editor.save") }}
        </button>
      </div>
    </form>
  </div>
</template>

<style scoped>
.computed-editor {
  max-width: 56rem;
}
form {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.cards {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.note {
  margin: 0;
}
</style>

<script setup lang="ts">
import { stayInField } from "../../eventTarget";
import { computed, ref } from "vue";
import BusySpinner from "../BusySpinner.vue";
import ConfirmDialog from "../ConfirmDialog.vue";
import FindingList from "./FindingList.vue";
import ValueCard from "./ValueCard.vue";
import SendTo from "../exports/SendTo.vue";
import RestartButton from "../RestartButton.vue";
import { useComputedEditor } from "../../stores/computedEditor";
import { MAX_VALUES, ownUid, readersOf } from "../../stores/computedDraft";
import { t } from "../../text";

/** The editor of a computed device: its name, its values (cards with formula, sources and
 * preview) and where it sends its data. On a page of its own for a new device, and in the device
 * list under the device for "Edit device" (`inline`), framed like the other edit dialogs. */
const props = defineProps<{ inline?: boolean }>();
const emit = defineEmits<{ close: []; saved: [] }>();
const editor = useComputedEditor();

const titleGap = computed(() => editor.showGaps && editor.title.trim() === "");
const sourcesFor = (key: string) => {
  const own = ownUid(editor.instance, key);
  return editor.allSources.filter((option) => option.uid !== own);
};

/** The question before a value goes. */
const ask = ref<{ text: string; yes: () => void } | null>(null);
function answer(): void {
  const question = ask.value;
  ask.value = null;
  question?.yes();
}
function removeValue(key: string): void {
  const value = editor.values.find((v) => v.key === key);
  if (!value) return;
  const name = value.name || t("computed.value.unnamed");
  const readers = readersOf(editor.values, editor.instance, key).map((v) => v.name || t("computed.value.unnamed"));
  const question = readers.length
    ? t("computed.editor.remove.read_by", { name, readers: readers.join(", ") })
    : t("computed.editor.remove", { name });
  ask.value = { text: question, yes: () => editor.remove(key) };
}

async function save(): Promise<void> {
  const ok = await editor.save();
  // in the device list the box closes after saving, as the other edit dialogs do; a restart
  // that is needed keeps it open with its button
  if (ok && props.inline && !editor.restartNeeded && editor.failure.length === 0) emit("saved");
}

/** Esc closes the inline editor and counts as handled, so nothing else (the help panel) reacts. */
function dismiss(event: KeyboardEvent): void {
  if (!props.inline) return;
  event.preventDefault();
  emit("close");
}
</script>

<template>
  <div class="computed-form" :class="{ dialog: inline }" data-test="computed-editor" @keydown.esc="dismiss">
    <div v-if="editor.status !== 'ready'" data-test="editor-status" role="status">
      <p v-if="editor.status === 'loading'"><BusySpinner small /> {{ t("computed.editor.loading") }}</p>
      <template v-else>
        <p class="note" :class="{ bad: editor.status === 'error' }">{{ t(`computed.editor.status.${editor.status}`) }}</p>
        <p v-for="line in editor.failure" :key="line" class="help">{{ line }}</p>
        <button v-if="editor.status === 'error'" class="btn" type="button" :disabled="editor.busy" data-test="editor-retry" @click="editor.reload()">
          {{ t("computed.editor.retry") }}
        </button>
      </template>
    </div>

    <form v-else :class="{ inline }" @submit.prevent="save">
      <p v-if="inline" class="dialog-title"><b>{{ t("devices.edit.device.title", { name: editor.device?.name ?? editor.title }) }}</b></p>
      <p class="lead">{{ t("computed.editor.lead") }}</p>
      <p v-if="editor.restored" class="note" data-test="editor-restored">{{ t("computed.editor.restored") }}</p>

      <fieldset class="group" data-test="editor-group-device">
      <legend>{{ t(inline ? "devices.edit.general" : "computed.editor.group.device") }}</legend>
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
      <div class="cards" @keydown.enter="stayInField">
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
        v-if="ask"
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
      <output v-if="editor.saved" class="note" data-test="editor-saved">{{ t("computed.editor.saved") }}</output>
      <div v-if="editor.restartNeeded" class="note" role="status" data-test="editor-restart">
        <p>{{ t("devices.restart_needed") }}</p>
        <RestartButton />
      </div>

      <p class="help">{{ t("computed.editor.save.help") }}</p>
      <slot name="question" />
      <div class="buttons save-bar">
      <slot name="bar" />
        <button class="btn primary" type="button" :disabled="editor.busy || editor.changedElsewhere" data-test="editor-save" @click="save">
          <BusySpinner v-if="editor.busy" small />
          {{ t("computed.editor.save") }}
        </button>
        <button v-if="inline" class="btn" type="button" :disabled="editor.busy" data-test="editor-cancel" @click="emit('close')">
          {{ t("devices.cancel") }}
        </button>
      </div>
    </form>
  </div>
</template>

<style scoped>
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
  align-items: center;
}
.note {
  margin: 0;
}
.dialog-title {
  margin: 0;
}
/* in the device list: framed like the other edit dialogs, Save and Cancel at the lower edge */
.dialog {
  grid-column: 1 / -1;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px 14px;
  background: var(--surface);
}
.inline > .save-bar {
  position: sticky;
  bottom: 0;
  z-index: 1;
  margin: 0 -14px -12px;
  padding: 10px 14px;
  background: var(--surface);
  border-top: 1px solid var(--line);
  border-radius: 0 0 8px 8px;
}
</style>

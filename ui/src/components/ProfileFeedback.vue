<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from "vue";
import { copyText } from "../clipboard";
import {
  FEEDBACK_ADDRESS,
  buildReport,
  mailtoLink,
  type ProfileReportInput,
  type Verdict,
} from "../profileReport";
import { t } from "../text";

/**
 * The report on an unverified profile: the person sees the whole text, adds a note and sends it
 * by mail, copies it or saves it. Nothing is sent from here.
 */
const props = defineProps<{
  input: Omit<ProfileReportInput, "verdict" | "note">;
  initialVerdict?: Verdict;
}>();
const emit = defineEmits<{ close: [] }>();

const verdict = ref<Verdict>(props.initialVerdict ?? "works");
const note = ref("");
const copied = ref<"" | "yes" | "no">("");
const root = ref<HTMLElement | null>(null);

const full = computed<ProfileReportInput>(() => ({ ...props.input, verdict: verdict.value, note: note.value }));
const report = computed(() => buildReport(full.value));
const mail = computed(() => mailtoLink(full.value));
const VERDICTS: Verdict[] = ["works", "partly", "fails"];

onMounted(async () => {
  await nextTick();
  root.value?.querySelector<HTMLInputElement>("input[type=radio]")?.focus();
});

async function copy(): Promise<void> {
  copied.value = (await copyText(report.value)) ? "yes" : "no";
}

function save(): void {
  const url = URL.createObjectURL(new Blob([report.value], { type: "text/plain;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `profilrueckmeldung-${props.input.plugin}-${props.input.profile}.txt`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000); // the browser starts the download after the click
}
</script>

<template>
  <div
    ref="root"
    class="dialog"
    role="dialog"
    :aria-label="t('feedback.title')"
    data-test="feedback-dialog"
    @keydown.esc="emit('close')"
  >
    <h3>{{ t("feedback.title") }}</h3>
    <p>{{ t("feedback.lead") }}</p>
    <fieldset class="verdicts">
      <legend>{{ t("feedback.verdict") }}</legend>
      <label v-for="v in VERDICTS" :key="v">
        <input
          v-model="verdict"
          type="radio"
          name="feedback-verdict"
          :value="v"
          :data-test="`feedback-verdict-${v}`"
        />
        {{ t(`feedback.verdict.${v}`) }}
      </label>
    </fieldset>
    <label class="field" for="feedback-note">{{ t("feedback.note") }}</label>
    <textarea id="feedback-note" v-model="note" rows="3" data-test="feedback-note"></textarea>
    <pre class="data preview" data-test="feedback-preview">{{ report }}</pre>
    <p class="help">{{ t("feedback.privacy") }}</p>
    <p class="help" data-test="feedback-address">{{ t("feedback.address", { address: FEEDBACK_ADDRESS }) }}</p>
    <div class="buttons">
      <a class="btn primary" :href="mail" data-test="feedback-mail">{{ t("feedback.mail") }}</a>
      <button class="btn" type="button" data-test="feedback-copy" @click="copy()">{{ t("feedback.copy") }}</button>
      <button class="btn" type="button" data-test="feedback-save" @click="save()">{{ t("feedback.save") }}</button>
      <button class="btn" type="button" data-test="feedback-close" @click="emit('close')">{{ t("feedback.close") }}</button>
    </div>
    <p v-if="copied === 'yes'" class="note" role="status" data-test="feedback-copied">{{ t("feedback.copied") }}</p>
    <p v-if="copied === 'no'" class="note bad" role="alert" data-test="feedback-copy-failed">{{ t("feedback.copy_failed") }}</p>
  </div>
</template>

<style scoped>
.dialog {
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px 14px;
  background: var(--surface);
  margin-top: 12px;
}
.verdicts {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  border: 0;
  padding: 0;
  margin: 8px 0;
}
.verdicts label {
  display: flex;
  gap: 6px;
  align-items: center;
  font-weight: 400;
}
.verdicts input {
  width: auto;
}
textarea {
  width: 100%;
  font: inherit;
}
.preview {
  max-height: 260px;
  overflow: auto;
  white-space: pre-wrap;
}
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-top: 10px;
}
</style>

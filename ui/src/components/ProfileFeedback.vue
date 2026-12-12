<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import type { RawValues } from "../api/types";
import "../feedback.css";
import {
  buildReport,
  mailFits,
  mailtoLink,
  type ProfileReportInput,
  type Verdict,
} from "../profileReport";
import { t } from "../text";
import FeedbackSend from "./FeedbackSend.vue";

/**
 * The report on an unverified profile: the person sees the whole text, adds a note and sends it
 * by mail, copies it or saves it. Nothing is sent from here.
 */
const props = defineProps<{
  input: Omit<ProfileReportInput, "verdict" | "note">;
  initialVerdict?: Verdict;
  /** Raw values that are already there (the connection test brought them). */
  raws?: RawValues | null;
  /** Fetches them when they are not there; without both there is nothing to attach. */
  loadRaws?: () => Promise<RawValues>;
}>();
const emit = defineEmits<{ close: [] }>();

const verdict = ref<Verdict>(props.initialVerdict ?? "works");
const note = ref("");
const root = ref<HTMLElement | null>(null);

// The box follows the verdict until the person clicks it, and never comes back by itself after a
// load that failed.
const wantRaws = ref(verdict.value !== "works" && (!!props.raws || !!props.loadRaws));
const touched = ref(false);
const loaded = ref<RawValues | null>(null);
const loading = ref(false);
const loadError = ref(false);
let request = 0;

const available = computed(() => props.raws ?? loaded.value);
const offered = computed(() => (!!props.raws || !!props.loadRaws) && available.value?.kind !== "none");

async function fetchRaws(): Promise<void> {
  if (props.raws || !props.loadRaws) return;
  const mine = ++request;
  loaded.value = null;
  loadError.value = false;
  loading.value = true;
  try {
    const values = await props.loadRaws();
    if (mine === request) loaded.value = values;
  } catch {
    if (mine === request) {
      loadError.value = true;
      wantRaws.value = false;
    }
  }
  if (mine === request) loading.value = false;
}

watch(verdict, (value) => {
  if (!touched.value && !loadError.value) wantRaws.value = value !== "works" && offered.value;
});
watch(wantRaws, (wanted) => {
  if (wanted) void fetchRaws();
});

const full = computed<ProfileReportInput>(() => ({
  ...props.input,
  verdict: verdict.value,
  note: note.value,
  raws: wantRaws.value && offered.value ? available.value : null,
}));
const report = computed(() => buildReport(full.value));
const mail = computed(() => mailtoLink(full.value));
const fits = computed(() => mailFits(full.value));
const VERDICTS: Verdict[] = ["works", "partly", "fails"];

onMounted(async () => {
  if (wantRaws.value) void fetchRaws();
  await nextTick();
  root.value?.querySelector<HTMLInputElement>("input[type=radio]")?.focus();
});

</script>

<template>
  <div
    ref="root"
    class="feedback-dialog"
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
    <template v-if="offered">
      <label class="attach">
        <input v-model="wantRaws" type="checkbox" data-test="feedback-raws" @change="touched = true" />
        {{ t("feedback.raws") }}
      </label>
      <p class="help">{{ t("feedback.raws_help") }}</p>
    </template>
    <p v-if="wantRaws && loading" class="help" role="status" data-test="feedback-raws-loading">
      {{ t("feedback.raws_loading") }}
    </p>
    <p v-if="loadError" class="note bad" role="alert" data-test="feedback-raws-failed">
      {{ t("feedback.raws_failed") }}
    </p>
    <pre class="data preview" data-test="feedback-preview">{{ report }}</pre>
    <p class="help">{{ t("feedback.privacy") }}</p>
    <p v-if="offered && wantRaws" class="help" data-test="feedback-raws-privacy">{{ t("feedback.raws_privacy") }}</p>
    <FeedbackSend
      :report="report"
      :mail="mail"
      :fits="fits"
      :file-name="`profilrueckmeldung-${input.plugin}-${input.profile}.txt`"
      @close="emit('close')"
    />
  </div>
</template>

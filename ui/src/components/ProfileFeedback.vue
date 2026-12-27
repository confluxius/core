<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import type { RawValues } from "../api/types";
import type { DayStat } from "../dayReport";
import "../feedback.css";
import {
  buildReport,
  mailFits,
  mailtoLink,
  profileSubject,
  type ProfileReportInput,
  type Verdict,
} from "../profileReport";
import { t } from "../text";
import FeedbackSend from "./FeedbackSend.vue";

/**
 * The report on the profile of a device: the person sees the whole text, adds a note and sends it
 * by mail, copies it or saves it. Nothing is sent from here.
 */
const props = defineProps<{
  input: Omit<ProfileReportInput, "verdict" | "note">;
  initialVerdict?: Verdict;
  /** The profile is verified: the report is about this device, not about verifying the profile. */
  verified?: boolean;
  /** Raw values that are already there (the connection test brought them). */
  raws?: RawValues | null;
  /** Fetches them when they are not there; they are always attached. */
  loadRaws?: () => Promise<RawValues>;
  /** Fetches the last 24 hours of the values; a fresh device has none. */
  loadDay?: () => Promise<DayStat[]>;
}>();
const emit = defineEmits<{ close: [] }>();

const verdict = ref<Verdict>(props.initialVerdict ?? "works");
// an answer given above the dialog (the profile check in the device list) sets it again
watch(
  () => props.initialVerdict,
  (given) => {
    if (given) verdict.value = given;
  },
);
const title = computed(() => (props.verified ? "feedback.device.title" : "feedback.title"));
const note = ref("");
const root = ref<HTMLElement | null>(null);

const loaded = ref<RawValues | null>(null);
// loading from the start when a loader will run: the report must not say "missing" meanwhile
const loading = ref(!props.raws && !!props.loadRaws);
const loadError = ref(false);
const day = ref<DayStat[]>([]);

const available = computed(() => props.raws ?? loaded.value);

async function fetchRaws(): Promise<void> {
  if (props.raws || !props.loadRaws) return;
  loading.value = true;
  try {
    loaded.value = await props.loadRaws();
  } catch {
    loadError.value = true;
  }
  loading.value = false;
}

async function fetchDay(): Promise<void> {
  if (!props.loadDay) return;
  try {
    day.value = await props.loadDay();
  } catch {
    day.value = []; // without statistics the report has no such section
  }
}

const full = computed<ProfileReportInput>(() => ({
  ...props.input,
  verdict: verdict.value,
  note: note.value,
  raws: available.value,
  rawsMissing: available.value === null && !loading.value,
  day: day.value,
}));
const report = computed(() => buildReport(full.value));
const mail = computed(() => mailtoLink(full.value));
const fits = computed(() => mailFits(full.value));
const VERDICTS: Verdict[] = ["works", "partly", "fails"];

onMounted(async () => {
  void fetchRaws();
  void fetchDay();
  await nextTick();
  root.value?.querySelector<HTMLInputElement>("input[type=radio]")?.focus();
});

</script>

<template>
  <div
    ref="root"
    class="feedback-dialog"
    role="dialog"
    :aria-label="t(title)"
    data-test="feedback-dialog"
    @keydown.esc="emit('close')"
  >
    <h3>{{ t(title) }}</h3>
    <p>{{ t(verified ? "feedback.lead_verified" : "feedback.lead") }}</p>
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
    <p v-if="loading" class="help" role="status" data-test="feedback-raws-loading">
      {{ t("feedback.raws_loading") }}
    </p>
    <p v-if="loadError" class="note bad" role="alert" data-test="feedback-raws-failed">
      {{ t("feedback.raws_failed") }}
    </p>
    <pre class="data preview" data-test="feedback-preview">{{ report }}</pre>
    <p class="help">{{ t("feedback.privacy") }}</p>
    <FeedbackSend
      :report="report"
      :mail="mail"
      :fits="fits"
      :file-name="`profilrueckmeldung-${input.plugin}-${input.profile}.txt`"
      kind="profile"
      :subject="profileSubject(full)"
      @close="emit('close')"
    />
  </div>
</template>

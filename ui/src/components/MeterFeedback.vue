<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from "vue";
import type { MeterMessage, RawValues } from "../api/types";
import "../feedback.css";
import { buildMeterReport, isMeter, meterMailtoLink, meterSubject, type MeterReportInput } from "../meterReport";
import { fitsMail, type Verdict } from "../profileReport";
import { t } from "../text";
import FeedbackSend from "./FeedbackSend.vue";

/** The report on an electricity meter with its last telegram, or on a device with its last answers. */
const props = defineProps<{
  /** The plugin of the device the report is about. */
  plugin?: string;
  programVersion: string;
  known: string[];
  load: () => Promise<RawValues>;
}>();
const emit = defineEmits<{ close: [] }>();

const meter = isMeter(props.plugin);
const texts = meter ? "feedback.meter" : "feedback.device";
const verdict = ref<Verdict>("works");
const note = ref("");
// ticked from the start: without the telegram the report says little
const withTelegram = ref(true);
const message = ref<MeterMessage | null | undefined>(undefined);
const loading = ref(true);
const loadError = ref(false);
const root = ref<HTMLElement | null>(null);
const date = new Date().toISOString().slice(0, 10);
const VERDICTS: Verdict[] = ["works", "partly", "fails"];

const full = computed<MeterReportInput>(() => ({
  plugin: props.plugin,
  programVersion: props.programVersion,
  pluginVersion: message.value?.plugin_version ?? null,
  message: message.value,
  withTelegram: withTelegram.value,
  known: props.known,
  verdict: verdict.value,
  note: note.value,
  date,
}));
const report = computed(() => buildMeterReport(full.value));
const mail = computed(() => meterMailtoLink(full.value));
const fits = computed(() => fitsMail(report.value));

async function fetchMessage(): Promise<void> {
  try {
    const found = await props.load();
    message.value = found.kind === "message" ? found.message : null;
  } catch {
    loadError.value = true;
  }
  loading.value = false;
}

onMounted(async () => {
  void fetchMessage();
  await nextTick();
  root.value?.querySelector<HTMLInputElement>("input[type=radio]")?.focus();
});
</script>

<template>
  <div
    ref="root"
    class="feedback-dialog"
    role="dialog"
    :aria-label="t(`${texts}.title`)"
    data-test="feedback-dialog"
    @keydown.esc="emit('close')"
  >
    <h3>{{ t(`${texts}.title`) }}</h3>
    <p>{{ t(`${texts}.lead`) }}</p>
    <fieldset class="verdicts">
      <legend>{{ t("feedback.verdict") }}</legend>
      <label v-for="v in VERDICTS" :key="v">
        <input v-model="verdict" type="radio" name="meter-verdict" :value="v" :data-test="`feedback-verdict-${v}`" />
        {{ t(`feedback.verdict.${v}`) }}
      </label>
    </fieldset>
    <label class="field" for="meter-note">{{ t("feedback.note") }}</label>
    <textarea id="meter-note" v-model="note" rows="3" data-test="feedback-note"></textarea>
    <label class="attach">
      <input v-model="withTelegram" type="checkbox" data-test="feedback-telegram" />
      {{ t(`${texts}.telegram`) }}
    </label>
    <p v-if="loading" class="help" role="status">{{ t("feedback.raws_loading") }}</p>
    <p v-if="loadError" class="note bad" role="alert" data-test="feedback-raws-failed">{{ t("feedback.raws_failed") }}</p>
    <p v-if="message === null" class="note" role="status" data-test="meter-none">{{ t(`${texts}.none`) }}</p>
    <pre class="data preview" data-test="feedback-preview">{{ report }}</pre>
    <p class="help">{{ t("feedback.privacy") }}</p>
    <FeedbackSend
      :report="report"
      :mail="mail"
      :fits="fits"
      :file-name="meter ? 'zaehlerrueckmeldung.txt' : 'geraeterueckmeldung.txt'"
      :kind="meter ? 'meter' : 'profile'"
      :subject="meterSubject(full)"
      @close="emit('close')"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { copyText } from "../clipboard";
import { contactRefused, contactValid, sendReport, type FeedbackKind } from "../feedbackPost";
import { FEEDBACK_ADDRESS } from "../profileReport";
import "../sendWays.css";
import { t } from "../text";

/** The ways a feedback report leaves: sent directly to the website on a click, else mail,
 * clipboard or file. Nothing is sent without the click. */
const props = defineProps<{
  report: string;
  mail: string;
  fits: boolean;
  fileName: string;
  kind: FeedbackKind;
  subject: string;
}>();
const emit = defineEmits<{ close: [] }>();

type SendState = "" | "sending" | "sent" | "failed" | "too_big" | "invalid";

const copied = ref<"" | "yes" | "no">("");
/** Only for questions back; it goes beside the report, never into it, and is not kept. */
const contact = ref("");
const state = ref<SendState>("");
/** Sending directly is the way; only when it went wrong the mail, the clipboard and the file appear. */
const mailFirst = computed(() => state.value === "failed" || state.value === "too_big");

// a changed report is a new one: it may be sent again
watch(
  () => props.report,
  () => {
    if (state.value !== "sending") state.value = "";
  },
);

async function send(): Promise<void> {
  if (state.value === "sending" || state.value === "sent") return;
  const address = contact.value.trim();
  if (!contactValid(address)) {
    state.value = "invalid";
    return;
  }
  state.value = "sending";
  const result = await sendReport({ kind: props.kind, subject: props.subject, report: props.report, contact: address });
  if (result.ok) {
    state.value = "sent";
  } else if (contactRefused(result)) {
    state.value = "invalid";
  } else {
    state.value = result.reason === "too_big" ? "too_big" : "failed";
  }
}

/** A report too long for the link goes to the clipboard as the mail opens; the mail asks to paste it. */
function openMail(): void {
  if (!props.fits) void copy();
}

async function copy(): Promise<void> {
  copied.value = (await copyText(props.report)) ? "yes" : "no";
}

function save(): void {
  const url = URL.createObjectURL(new Blob([props.report], { type: "text/plain;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = props.fileName;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000); // the browser starts the download after the click
}
</script>

<template>
  <section class="send-way" data-test="feedback-direct">
    <h3>{{ t("feedback.direct_title") }}</h3>
    <p class="help" data-test="feedback-address">{{ t("feedback.address", { address: FEEDBACK_ADDRESS }) }}</p>
    <label class="field" for="feedback-contact">{{ t("feedback.contact") }}</label>
    <input
      id="feedback-contact"
      v-model="contact"
      type="email"
      autocomplete="email"
      maxlength="254"
      data-test="feedback-contact"
    />
    <p v-if="state === 'invalid'" class="note bad" role="alert" data-test="feedback-contact-invalid">
      {{ t("feedback.contact_invalid") }}
    </p>
    <div class="buttons">
      <button
        :class="['btn', { primary: !mailFirst }]"
        type="button"
        :disabled="state === 'sending' || state === 'sent'"
        data-test="feedback-send"
        @click="send()"
      >
        {{ state === "sending" ? t("feedback.sending") : t("feedback.send") }}
      </button>
    </div>
    <p v-if="state === 'sent'" class="note" role="status" data-test="feedback-sent">{{ t("feedback.sent") }}</p>
    <p v-if="state === 'failed'" class="note bad" role="alert" data-test="feedback-send-failed">{{ t("feedback.send_failed") }}</p>
    <p v-if="state === 'too_big'" class="note bad" role="alert" data-test="feedback-send-too-big">{{ t("feedback.send_too_big") }}</p>
  </section>
  <section v-show="mailFirst" class="send-way" data-test="feedback-other">
    <h3>{{ t("feedback.other") }}</h3>
    <p class="help">{{ t("feedback.other_help", { address: FEEDBACK_ADDRESS }) }}</p>
    <p v-if="!fits" class="note" role="status" data-test="feedback-too-long">{{ t("feedback.too_long") }}</p>
    <div class="buttons">
      <a :class="['btn', { primary: mailFirst }]" :href="mail" data-test="feedback-mail" @click="openMail()">{{ t("feedback.mail") }}</a>
      <button class="btn" type="button" data-test="feedback-copy" @click="copy()">{{ t("feedback.copy") }}</button>
      <button class="btn" type="button" data-test="feedback-save" @click="save()">{{ t("feedback.save") }}</button>
    </div>
    <p v-if="copied === 'yes'" class="note" role="status" data-test="feedback-copied">{{ t("feedback.copied") }}</p>
    <p v-if="copied === 'no'" class="note bad" role="alert" data-test="feedback-copy-failed">{{ t("feedback.copy_failed") }}</p>
  </section>
  <div class="send-close">
    <button class="btn" type="button" data-test="feedback-close" @click="emit('close')">{{ t("feedback.close") }}</button>
  </div>
</template>

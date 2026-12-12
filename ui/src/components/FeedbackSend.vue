<script setup lang="ts">
import { ref } from "vue";
import { copyText } from "../clipboard";
import { FEEDBACK_ADDRESS } from "../profileReport";
import { t } from "../text";

/** The ways a feedback report leaves: mail, clipboard or file. Nothing is sent from here. */
const props = defineProps<{ report: string; mail: string; fits: boolean; fileName: string }>();
const emit = defineEmits<{ close: [] }>();

const copied = ref<"" | "yes" | "no">("");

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
  <p class="help" data-test="feedback-address">{{ t("feedback.address", { address: FEEDBACK_ADDRESS }) }}</p>
  <p v-if="!fits" class="note" role="status" data-test="feedback-too-long">{{ t("feedback.too_long") }}</p>
  <div class="buttons">
    <a class="btn primary" :href="mail" data-test="feedback-mail" @click="openMail()">{{ t("feedback.mail") }}</a>
    <button class="btn" type="button" data-test="feedback-copy" @click="copy()">{{ t("feedback.copy") }}</button>
    <button class="btn" type="button" data-test="feedback-save" @click="save()">{{ t("feedback.save") }}</button>
    <button class="btn" type="button" data-test="feedback-close" @click="emit('close')">{{ t("feedback.close") }}</button>
  </div>
  <p v-if="copied === 'yes'" class="note" role="status" data-test="feedback-copied">{{ t("feedback.copied") }}</p>
  <p v-if="copied === 'no'" class="note bad" role="alert" data-test="feedback-copy-failed">{{ t("feedback.copy_failed") }}</p>
</template>

<style scoped>
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-top: 10px;
}
</style>

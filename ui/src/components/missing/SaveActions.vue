<script setup lang="ts">
import { computed } from "vue";
import { FEEDBACK_ADDRESS } from "../../profileReport";
import { useSubmission } from "../../stores/submission";
import { t } from "../../text";

/** The two actions of the last step, for the row of buttons of the wizard. */
const store = useSubmission();

/** The subject names the device as the file does, so the subject follows what the person left in the file. */
const mail = computed(() => {
  let name = "";
  try {
    const device = JSON.parse(store.text || "{}").device;
    name = `${device?.manufacturer ?? ""} ${device?.model ?? ""}`.replace(/\p{C}+/gu, " ").trim();
  } catch {
    // the subject then names no device
  }
  return `mailto:${FEEDBACK_ADDRESS}?subject=${encodeURIComponent(`Neues Gerät: ${name}`.trim())}`;
});

function download(): void {
  const file = store.preview;
  if (!file || store.textProblem) return;
  const url = URL.createObjectURL(new Blob([store.text], { type: "application/json;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = file.filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000); // the browser starts the download after the click
}
</script>

<template>
  <button class="btn primary" type="button" :disabled="store.textProblem !== ''" data-test="download" @click="download">{{ t("missing.save.download") }}</button>
  <a class="btn" :href="mail" data-test="mail">{{ t("missing.save.mail") }}</a>
</template>

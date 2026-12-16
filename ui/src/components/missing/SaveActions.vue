<script setup lang="ts">
import { computed } from "vue";
import { copyText } from "../../clipboard";
import { FEEDBACK_ADDRESS } from "../../profileReport";
import { useSubmission } from "../../stores/submission";
import { t } from "../../text";

/** The other ways of the last step: mail, file and clipboard. Sending directly is in the step itself. */
const store = useSubmission();

// what an earlier visit of the step copied says nothing about the present text
store.copied = "";

/** The mail names the device as the file does, so it follows what the person left in the file.
 * The link carries nothing else of the file: the text asks to paste or attach it. */
const mail = computed(
  () =>
    `mailto:${FEEDBACK_ADDRESS}?subject=${encodeURIComponent(store.subject)}&body=${encodeURIComponent(body(store.deviceName))}`,
);
/** After sending went wrong the mail is the way to go. */
const mailFirst = computed(() => store.sendState === "failed" || store.sendState === "too_big");

/** German like the subject: the mail is read by the maintainers. */
function body(name: string): string {
  const named = name ? `: ${name}` : "";
  return [
    "Hallo,",
    "",
    `ich möchte ein neues Gerät einreichen${named}.`,
    "",
    "[Bitte diese Zeile ersetzen: in confluxius „Bericht kopieren“ wählen und den Bericht hier einfügen (Strg+V) " +
      `oder die gespeicherte Datei ${store.preview?.filename ?? ""} anhängen.]`,
    "",
  ].join("\n");
}

async function copy(): Promise<void> {
  if (store.textProblem) return;
  store.copied = (await copyText(store.text)) ? "yes" : "no";
}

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
  <a :class="['btn', { primary: mailFirst }]" :href="mail" data-test="mail">{{ t("missing.save.mail") }}</a>
  <button class="btn" type="button" :disabled="store.textProblem !== ''" data-test="download" @click="download">{{ t("missing.save.download") }}</button>
  <button class="btn" type="button" :disabled="store.textProblem !== ''" data-test="copy" @click="copy">{{ t("missing.save.copy") }}</button>
</template>

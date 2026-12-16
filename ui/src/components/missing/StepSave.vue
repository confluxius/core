<script setup lang="ts">
import { computed } from "vue";
import { FEEDBACK_ADDRESS } from "../../profileReport";
import "../../sendWays.css";
import { useSubmission } from "../../stores/submission";
import { t } from "../../text";
import SaveActions from "./SaveActions.vue";

const store = useSubmission();
/** Sending directly is the way; only when it went wrong the mail, the clipboard and the file appear. */
const mailFirst = computed(() => store.sendState === "failed" || store.sendState === "too_big");
</script>

<template>
  <div class="form-stack">
    <h2>{{ t("missing.save.title") }}</h2>
    <p v-if="store.preview && !store.preview.has_readings && !store.withoutCapture" class="note" data-test="no-readings">
      {{ t("missing.capture.no_readings") }}
    </p>
    <section class="send-way" data-test="save-direct">
      <h3>{{ t("feedback.direct_title") }}</h3>
      <p class="help">{{ t("feedback.address", { address: FEEDBACK_ADDRESS }) }}</p>
      <label class="field" for="missing-contact">{{ t("feedback.contact") }}</label>
      <input id="missing-contact" v-model="store.contact" type="email" autocomplete="email" maxlength="254" data-test="contact" />
      <p v-if="store.sendState === 'invalid'" class="note bad" role="alert" data-test="contact-invalid">{{ t("feedback.contact_invalid") }}</p>
      <div class="buttons">
        <button
          :class="['btn', { primary: !mailFirst }]"
          type="button"
          :disabled="store.textProblem !== '' || store.sendState === 'sending' || store.sendState === 'sent'"
          data-test="send"
          @click="store.send()"
        >
          {{ store.sendState === "sending" ? t("feedback.sending") : t("feedback.send") }}
        </button>
      </div>
      <p v-if="store.sendState === 'sent'" class="note" role="status" data-test="sent">{{ t("feedback.sent") }}</p>
      <p v-if="store.sendState === 'failed'" class="note bad" role="alert" data-test="send-failed">{{ t("feedback.send_failed") }}</p>
      <p v-if="store.sendState === 'too_big'" class="note bad" role="alert" data-test="send-too-big">{{ t("feedback.send_too_big") }}</p>
      <p class="help" data-test="manual">{{ t("missing.save.manual", { address: FEEDBACK_ADDRESS }) }}</p>
    </section>
    <section v-show="mailFirst" class="send-way" data-test="save-other">
      <h3>{{ t("feedback.other") }}</h3>
      <p class="help">{{ t("missing.save.other_help", { address: FEEDBACK_ADDRESS }) }}</p>
      <div class="buttons"><SaveActions /></div>
      <p v-if="store.copied === 'yes'" class="help" role="status" data-test="copied">{{ t("missing.save.copied") }}</p>
      <p v-if="store.copied === 'no'" class="note bad" role="alert" data-test="copy-failed">{{ t("missing.save.copy_failed") }}</p>
    </section>
  </div>
</template>

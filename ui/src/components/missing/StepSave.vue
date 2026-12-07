<script setup lang="ts">
import { FEEDBACK_ADDRESS } from "../../profileReport";
import { useSubmission } from "../../stores/submission";
import { t } from "../../text";

const store = useSubmission();
</script>

<template>
  <div class="form-stack">
    <h2>{{ t("missing.save.title") }}</h2>
    <p v-if="store.preview && !store.preview.has_readings && !store.withoutCapture" class="note" data-test="no-readings">
      {{ t("missing.capture.no_readings") }}
    </p>
    <p>{{ t("missing.save.how", { address: FEEDBACK_ADDRESS }) }}</p>
  </div>
</template>

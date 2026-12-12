<script setup lang="ts">
import { computed, onMounted } from "vue";
import { isModbus, useSubmission } from "../../stores/submission";
import { t } from "../../text";
import BusySpinner from "../BusySpinner.vue";

const store = useSubmission();
const refusedFacts = computed(() => ["invalid_facts", "document_not_public"].includes(store.error?.code ?? ""));

onMounted(() => store.loadPreview());

function toDevice(): void {
  store.error = null;
  store.step = 0;
}
</script>

<template>
  <div class="form-stack">
    <h2>{{ t("missing.preview.title") }}</h2>
    <p class="note" data-test="personal">{{ t("missing.preview.personal") }}</p>
    <p v-if="isModbus(store.connection)" class="note" data-test="personal-modbus">{{ t("missing.preview.personal_modbus") }}</p>
    <div v-if="refusedFacts" class="btn-row">
      <button class="btn" type="button" data-test="to-device" @click="toDevice">{{ t("missing.preview.to_device") }}</button>
    </div>
    <p v-if="store.busy" class="working" role="status"><BusySpinner /></p>
    <textarea
      v-if="store.preview"
      v-model="store.text"
      :readonly="store.busy"
      class="data file"
      rows="20"
      spellcheck="false"
      :aria-label="t('missing.preview.title')"
      data-test="file-text"
    ></textarea>
    <p v-if="store.preview && store.textProblem" class="note bad" role="alert" data-test="text-invalid">
      {{ t("missing.preview.invalid") }}
    </p>
  </div>
</template>

<style scoped>
.file {
  width: 100%;
  min-height: 320px;
  resize: vertical;
}
</style>

<script setup lang="ts">
import { useSubmission } from "../../stores/submission";
import { t } from "../../text";

const store = useSubmission();
</script>

<template>
  <div class="form-stack">
    <h2>{{ t("missing.device.title") }}</h2>
    <div class="field">
      <label for="missing-manufacturer">{{ t("missing.device.manufacturer") }}</label>
      <input id="missing-manufacturer" v-model="store.facts.manufacturer" maxlength="300" data-test="manufacturer" />
    </div>
    <div class="field">
      <label for="missing-model">{{ t("missing.device.model") }}</label>
      <input id="missing-model" v-model="store.facts.model" maxlength="300" data-test="model" />
    </div>
    <div class="field">
      <label for="missing-firmware">{{ t("missing.device.firmware") }}</label>
      <input id="missing-firmware" v-model="store.facts.firmware" maxlength="300" data-test="firmware" />
    </div>
    <div class="field">
      <label for="missing-document">{{ t("missing.device.document") }}</label>
      <input id="missing-document" v-model="store.facts.document_url" type="url" maxlength="2000" data-test="document-url" />
    </div>
    <div class="field">
      <label for="missing-note">{{ t("missing.device.note") }}</label>
      <textarea id="missing-note" v-model="store.facts.note" rows="3" maxlength="2000" data-test="note"></textarea>
    </div>
  </div>
</template>

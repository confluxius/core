<script setup lang="ts">
import { textOf } from "../../stores/display";
import type { ProfileCheckPoint } from "../../api/types";
import BusySpinner from "../BusySpinner.vue";
import { computed, ref } from "vue";
import ProfileFeedback from "../ProfileFeedback.vue";
import { profileCheckYaml, useWizard } from "../../stores/wizard";
import { t } from "../../text";

const wizard = useWizard();

const block = computed(() => wizard.testResult?.profile_check ?? null);
const confirmed = computed(() => wizard.profileCheckRecord !== null);
const yaml = computed(() => (wizard.profileCheckRecord ? profileCheckYaml(wizard.profileCheckRecord) : ""));
const canConfirm = computed(
  () => !wizard.busy && !confirmed.value && block.value?.problem == null && wizard.compared.length > 0,
);

const feedbackOpen = ref(false);
/** Offered once the profile is confirmed here, and when the device gave no answer. */
const canGiveFeedback = computed(() => wizard.feedbackInput !== null && (confirmed.value || block.value?.problem != null));

function again(): void {
  wizard.retest();
}

/** The value as read, to compare with the display: numbers as they are, codes named, yes/no in words. */
function checkValue(row: ProfileCheckPoint): string {
  if (row.value === null) return "–";
  const text =
    typeof row.value === "boolean"
      ? t(row.value ? "devices.value.yes" : "devices.value.no")
      : textOf(row.value_texts, row.value);
  return `${text} ${row.unit ?? ""}`.trim();
}
</script>

<template>
  <div v-if="block">
    <h2>{{ t("wizard.check.title") }}</h2>
    <p>{{ t("wizard.check.lead") }}</p>
    <p v-if="block.problem" class="note bad" role="alert" data-test="check-problem">
      {{ t(`wizard.check.problem.${block.problem}`) }}
    </p>
    <table class="points" data-test="check-points">
      <thead>
        <tr>
          <th>{{ t("wizard.check.col.point") }}</th>
          <th>{{ t("wizard.check.col.raw") }}</th>
          <th>{{ t("wizard.check.col.value") }}</th>
          <th>{{ t("wizard.check.col.verdict") }}</th>
          <th>{{ t("wizard.check.col.compare") }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in block.points" :key="row.point" :data-test="`check-row-${row.point}`">
          <td>{{ row.name_text ?? row.point }}</td>
          <td class="data">{{ row.raw ?? "–" }}</td>
          <td class="data">{{ checkValue(row) }}</td>
          <td :class="{ bad: row.verdict !== 'plausible' }">{{ t(`wizard.check.verdict.${row.verdict}`) }}</td>
          <td>
            <input
              type="checkbox"
              :checked="wizard.compared.includes(row.point)"
              :disabled="!row.comparable || confirmed"
              :aria-label="t('wizard.check.compare', { point: row.name_text ?? row.point })"
              :data-test="`check-compare-${row.point}`"
              @change="wizard.toggleCompared(row.point)"
            />
          </td>
        </tr>
      </tbody>
    </table>
    <p class="help">{{ t("wizard.check.how") }}</p>
    <p v-if="wizard.busy" class="help working" role="status"><BusySpinner />{{ t("wizard.check.confirming") }}</p>
    <p v-if="wizard.error && !wizard.busy" class="note bad" role="alert" data-test="check-error">
      {{ t("wizard.check.error") }}
    </p>
    <div class="row">
      <button class="btn primary" type="button" :disabled="!canConfirm" data-test="check-confirm" @click="wizard.confirmCheck()">
        {{ t("wizard.check.confirm") }}
      </button>
      <button class="btn" type="button" :disabled="wizard.busy" data-test="check-retest" @click="again()">
        {{ t("wizard.check.again") }}
      </button>
    </div>
    <div v-if="canGiveFeedback" class="row">
      <button class="btn" type="button" data-test="check-feedback" @click="feedbackOpen = true">
        {{ t("feedback.offer") }}
      </button>
    </div>
    <ProfileFeedback
      v-if="feedbackOpen && wizard.feedbackInput"
      :input="wizard.feedbackInput"
      :initial-verdict="confirmed ? 'works' : 'fails'"
      :raws="wizard.feedbackInput.raws"
      @close="feedbackOpen = false"
    />
    <template v-if="confirmed">
      <p class="note" data-test="check-confirmed">{{ t("wizard.check.confirmed") }}</p>
      <details>
        <summary>{{ t("wizard.check.yaml") }}</summary>
        <p class="help" data-test="check-yaml-help">{{ t("wizard.check.yaml_help") }}</p>
        <pre class="data" data-test="check-yaml">{{ yaml }}</pre>
      </details>
    </template>
  </div>
</template>

<style scoped>
.points {
  width: 100%;
  border-collapse: collapse;
}
th,
td {
  text-align: left;
  padding: 4px 8px 4px 0;
  border-bottom: 1px solid var(--line);
}
.row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 10px;
}
pre {
  overflow-x: auto;
}
</style>

<script setup lang="ts">
import type { ProfileCheckPoint } from "../../api/types";
import BusySpinner from "../BusySpinner.vue";
import { computed, ref } from "vue";
import ProfileFeedback from "../ProfileFeedback.vue";
import ProfileQuestion from "../ProfileQuestion.vue";
import { useWizard } from "../../stores/wizard";
import { t } from "../../text";

const wizard = useWizard();

const block = computed(() => wizard.testResult?.profile_check ?? null);
const confirmed = computed(() => wizard.profileCheckRecord !== null);
/** The person said the values do not match. */
const mismatch = ref(false);
const feedbackOpen = ref(false);
const otherProfile = computed(() => wizard.steps.includes("profile"));
const showOther = computed(() => mismatch.value && otherProfile.value);
const showFeedback = computed(
  () => (confirmed.value || Boolean(block.value?.problem) || mismatch.value) && wizard.feedbackInput !== null && !feedbackOpen.value,
);

async function answer(given: "yes" | "no" | "later"): Promise<void> {
  await wizard.answerCheck(given);
  if (given === "no") {
    mismatch.value = true;
    feedbackOpen.value = true;
  } else if (given === "later") wizard.next();
}

function chooseOtherProfile(): void {
  wizard.step = wizard.steps.indexOf("profile");
}

function again(): void {
  mismatch.value = false;
  feedbackOpen.value = false;
  wizard.retest();
}

function shown(row: ProfileCheckPoint): string {
  const value = wizard.checkRows.find((r) => r.point === row.point)?.value ?? "–";
  return row.value === null ? value : `${value} ${row.unit ?? ""}`.trim();
}
</script>

<template>
  <div v-if="block">
    <h2>{{ t("wizard.check.title") }}</h2>
    <p>{{ t("wizard.check.lead") }}</p>
    <template v-if="block.problem">
      <p class="note bad" role="alert" data-test="check-problem">{{ t(`wizard.check.problem.${block.problem}`) }}</p>
    </template>
    <p v-else-if="confirmed" class="note" data-test="check-confirmed">{{ t("wizard.check.confirmed") }}</p>
    <ProfileQuestion v-else-if="!mismatch" :rows="wizard.checkRows" :busy="wizard.busy" @answer="answer" />
    <p v-if="wizard.busy" class="help working" role="status"><BusySpinner />{{ t("wizard.check.confirming") }}</p>
    <p v-if="wizard.error && !wizard.busy" class="note bad" role="alert" data-test="check-error">
      {{ t("wizard.check.error") }}
    </p>
    <!-- "Weiter" below goes on with this profile; these are the other ways from here, in one row -->
    <div v-if="showOther || showFeedback" class="row">
      <button v-if="showOther" class="btn" type="button" data-test="check-other-profile" @click="chooseOtherProfile()">
        {{ t("wizard.check.other_profile") }}
      </button>
      <button v-if="showFeedback" class="btn" type="button" data-test="check-feedback" @click="feedbackOpen = true">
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
    <details class="all">
      <summary>{{ t("wizard.check.details") }}</summary>
      <table class="points" data-test="check-points">
        <thead>
          <tr>
            <th>{{ t("wizard.check.col.point") }}</th>
            <th class="data">{{ t("wizard.check.col.raw") }}</th>
            <th class="data">{{ t("wizard.check.col.value") }}</th>
            <th>{{ t("wizard.check.col.verdict") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in block.points" :key="row.point" :data-test="`check-row-${row.point}`">
            <td>{{ row.name_text ?? row.point }}</td>
            <td class="data">{{ row.raw ?? "–" }}</td>
            <td class="data">{{ shown(row) }}</td>
            <td :class="{ bad: row.verdict !== 'plausible' }">{{ t(`wizard.check.verdict.${row.verdict}`) }}</td>
          </tr>
        </tbody>
      </table>
      <div class="row">
        <button class="btn" type="button" :disabled="wizard.busy" data-test="check-retest" @click="again()">
          {{ t("wizard.check.again") }}
        </button>
      </div>
    </details>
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
.points .data {
  text-align: right;
  padding-right: 16px;
}
.row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 10px;
}
.all {
  margin-top: 16px;
}
</style>

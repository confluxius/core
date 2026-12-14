<script setup lang="ts">
import { computed } from "vue";
import { pickCompared, type CompareRow } from "../compareChoice";
import { t } from "../text";

/** One question about an unverified profile: does the device show about the same values? */
const props = defineProps<{ rows: CompareRow[]; busy?: boolean }>();
const emit = defineEmits<{ answer: ["yes" | "no" | "later"] }>();

const shown = computed(() => pickCompared(props.rows));
</script>

<template>
  <div class="question" data-test="profile-question">
    <template v-if="shown.length">
      <table class="values">
        <tbody>
          <tr v-for="row in shown" :key="row.point" :data-test="`question-row-${row.point}`">
            <th scope="row">{{ row.label }}</th>
            <td class="data">{{ row.unit ? `${row.value} ${row.unit}` : row.value }}</td>
          </tr>
        </tbody>
      </table>
      <p>{{ t("check.question.ask") }}</p>
      <div class="row">
        <button class="btn primary" type="button" :disabled="busy" data-test="question-yes" @click="emit('answer', 'yes')">
          {{ t("check.question.yes") }}
        </button>
        <button class="btn" type="button" :disabled="busy" data-test="question-no" @click="emit('answer', 'no')">
          {{ t("check.question.no") }}
        </button>
        <button class="btn" type="button" :disabled="busy" data-test="question-later" @click="emit('answer', 'later')">
          {{ t("check.question.later") }}
        </button>
      </div>
    </template>
    <p v-else class="help" data-test="question-none">{{ t("check.question.none") }}</p>
  </div>
</template>

<style scoped>
.values th,
.values td {
  padding: 2px 16px 2px 0;
}
.values th {
  font-weight: 400;
  text-align: left;
}
.values td.data {
  padding-right: 0;
  text-align: right;
}
.row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
</style>

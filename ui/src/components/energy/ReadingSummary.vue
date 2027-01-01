<script setup lang="ts">
import { summaryLine } from "../../readingText";
import type { ReadingResult } from "../../stores/readings";
import { t } from "../../text";

/** The lowest, the mean and the highest value of the period, or what a counter counted. */
defineProps<{ results: ReadingResult[]; running: boolean }>();
</script>

<template>
  <div v-if="results.some((one) => summaryLine(one) !== null)" data-test="reading-summary">
    <ul>
      <template v-for="one in results" :key="one.entity.entity_id">
        <li v-if="summaryLine(one)">{{ summaryLine(one) }}</li>
      </template>
    </ul>
    <p v-if="running" class="help">{{ t("readings.summary.late") }}</p>
  </div>
</template>

<style scoped>
ul {
  list-style: none;
  margin: 10px 0 4px;
  padding: 0;
  font-size: 13.5px;
  font-variant-numeric: tabular-nums;
}
li {
  padding: 2px 0;
}
</style>

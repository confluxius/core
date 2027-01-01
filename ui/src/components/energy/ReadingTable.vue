<script setup lang="ts">
import type { CalendarDoc } from "../../api/types";
import type { ReadingBars } from "../../readingChart";
import { partLabel } from "../../readingText";
import { language, t } from "../../text";
import { figure } from "../shownValue";

/** The bars as numbers. */
defineProps<{ bars: ReadingBars[]; unit: string; doc: CalendarDoc }>();
const shown = (value: number | null | undefined): string => (value === null || value === undefined ? "–" : figure(value, ""));
</script>

<template>
  <div class="scroll">
    <table data-test="reading-table">
      <thead>
        <tr>
          <th scope="col">{{ t("readings.time") }}</th>
          <th v-for="one in bars" :key="one.id" scope="col" class="number">{{ one.name }} ({{ unit }})</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(part, i) in doc.parts" :key="part.key">
          <th scope="row">{{ partLabel(part, doc, language, true) }}</th>
          <td v-for="one in bars" :key="one.id" class="number">{{ shown(one.values[i]) }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.scroll {
  max-height: 420px;
  overflow: auto;
}
table {
  border-collapse: collapse;
  width: 100%;
  font-size: 13.5px;
}
th,
td {
  padding: 6px 20px 6px 0;
  text-align: left;
  border-top: 1px solid var(--line);
}
thead th {
  border-top: 0;
}
tbody th {
  font-weight: 400;
  white-space: nowrap;
}
.number {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
</style>

<script setup lang="ts">
import type { CalendarDoc } from "../../api/types";
import { clockIn, momentIn } from "../../energyDates";
import type { Change } from "../../readingChart";
import { language, t } from "../../text";

/** The changes of a text, the newest on top. */
const props = defineProps<{ name: string; changes: Change[]; doc: CalendarDoc }>();
const MAX_LISTED = 200;
function timeOf(at: number): string {
  return props.doc.span === "day" ? clockIn(new Date(at), props.doc.zone, language.value) : momentIn(at, props.doc.zone, language.value);
}
</script>

<template>
  <div>
    <p v-if="changes.length > MAX_LISTED" class="help" data-test="reading-newest">{{ t("readings.newest", { max: MAX_LISTED }) }}</p>
    <table data-test="reading-changes">
      <thead>
        <tr>
          <th scope="col">{{ t("readings.time") }}</th>
          <th scope="col">{{ name }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="one in changes.slice(0, MAX_LISTED)" :key="one.at">
          <td class="time">{{ one.before ? t("readings.before") : timeOf(one.at) }}</td>
          <td :class="{ help: one.text === null }">{{ one.text ?? t("readings.unavailable") }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
table {
  border-collapse: collapse;
  font-size: 13.5px;
}
th,
td {
  text-align: left;
  vertical-align: top;
  padding: 5px 24px 5px 0;
  border-top: 1px solid var(--line);
  overflow-wrap: anywhere;
}
thead th {
  border-top: 0;
}
.time {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
</style>

<script setup lang="ts">
import { type ChartModel, type ChartPoint, shownValue } from "../../energyChart";
import { language, t } from "../../text";

defineProps<{ model: ChartModel }>();
defineEmits<{ open: [target: NonNullable<ChartPoint["open"]>] }>();

function shown(value: number | null | undefined, unit: ChartModel["unit"]): string {
  return value === null || value === undefined ? "–" : shownValue(value, unit, language.value);
}
</script>

<template>
  <div class="scroll">
    <table>
      <thead>
        <tr>
          <th scope="col">{{ t("energy.span") }}</th>
          <th v-for="one in model.series" :key="one.quantity" scope="col" class="number">
            {{ t(`energy.quantity.${one.quantity}`) }} ({{ model.unit }})
          </th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(point, i) in model.points" :key="i">
          <th scope="row">
            <button v-if="point.open" type="button" @click="$emit('open', point.open)">{{ point.long }}</button>
            <template v-else>{{ point.long }}</template>
            <div v-if="model.series.some((one) => one.partial[i])" class="help">{{ t("energy.course.partial") }}</div>
          </th>
          <td v-for="one in model.series" :key="one.quantity" class="number">{{ shown(one.values[i], model.unit) }}</td>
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
}
th,
td {
  padding: 6px 0 6px 14px;
  text-align: left;
  vertical-align: top;
  border-top: 1px solid var(--line);
}
th:first-child {
  padding-left: 0;
}
/* Some browsers draw the scroll bar over the content: keep the figures clear of it. */
th:last-child,
td:last-child {
  padding-right: 20px;
}
thead th {
  border-top: 0;
  font-size: 13px;
}
tbody th {
  font-weight: 400;
  white-space: nowrap;
}
.number {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
button {
  border: 0;
  background: none;
  padding: 0;
  font: inherit;
  color: var(--accent);
  cursor: pointer;
}
button:hover {
  text-decoration: underline;
}
</style>

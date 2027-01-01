<script setup lang="ts">
import { computed, defineAsyncComponent } from "vue";
import type { StorageCurveDoc, StorageCurveItem } from "../../api/types";
import { storageChart } from "../../energyChart";
import { clockIn } from "../../energyDates";
import { language, t } from "../../text";
import EnergyFold from "./EnergyFold.vue";
import EnergyTable from "./EnergyTable.vue";

/** The state of charge over the day, in a chart of its own: percent and kW share no axis. */
const EnergyChart = defineAsyncComponent(() => import("./EnergyChart.vue"));
const props = defineProps<{ doc: StorageCurveDoc }>();

function rangeOf({ lowest, highest }: StorageCurveItem): string {
  if (lowest === null || highest === null) return "";
  if (lowest.value === highest.value) return t("energy.charge.still", { value: lowest.value });
  const clock = (at: string) => clockIn(at, props.doc.zone, language.value);
  return t("energy.charge.range", {
    low: lowest.value, low_time: clock(lowest.at), high: highest.value, high_time: clock(highest.at),
  });
}
const rows = computed(() =>
  props.doc.items.map((item) => ({
    id: item.entity_id,
    name: props.doc.items.length > 1 ? item.name : null,
    chart: storageChart(props.doc, item, language.value),
    range: rangeOf(item),
  })),
);
</script>

<template>
  <section class="charge" data-test="charge">
    <h2>{{ t("energy.quantity.battery_level") }}</h2>
    <template v-for="row in rows" :key="row.id">
      <h3 v-if="row.name">{{ row.name }}</h3>
      <template v-if="row.chart">
        <EnergyChart :model="row.chart" />
        <p class="help" data-test="charge-range">{{ row.range }}</p>
        <EnergyFold :title="t('energy.charge.table')" data-test="charge-table">
          <EnergyTable :model="row.chart" />
        </EnergyFold>
      </template>
      <p v-else class="help">{{ t("energy.charge.none") }}</p>
    </template>
  </section>
</template>

<style scoped>
.charge {
  margin: 20px 0;
}
h2 {
  font-size: 15px;
  margin: 0 0 8px;
}
h3 {
  font-size: 14px;
  font-weight: 400;
  margin: 12px 0 6px;
}
p {
  margin: 6px 0 10px;
}
</style>

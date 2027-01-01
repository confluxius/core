<script setup lang="ts">
/** The balance of the plant: what was produced, used, bought and sold in a period. */
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import type { EnergyQuantity, EnergySpan } from "../../api/types";
import BusySpinner from "../BusySpinner.vue";
import EnergyCharge from "./EnergyCharge.vue";
import EnergyFold from "./EnergyFold.vue";
import EnergyHints from "./EnergyHints.vue";
import EnergyShares from "./EnergyShares.vue";
import EnergySources from "./EnergySources.vue";
import EnergyStorages from "./EnergyStorages.vue";
import EnergyTable from "./EnergyTable.vue";
import EnergyTiles from "./EnergyTiles.vue";
import PeriodPicker from "./PeriodPicker.vue";
import { readAddress, writeAddress } from "../../energyAddress";
import { chartOf } from "../../energyChart";
import { clockIn, startOf } from "../../energyDates";
import { watts } from "../../energyText";
import { useEnergy } from "../../stores/energy";
import { useStorages } from "../../stores/storages";
import { language, t } from "../../text";

/** The drawing library is large: it comes after the numbers, and only on this page. */
const EnergyChart = defineAsyncComponent(() => import("./EnergyChart.vue"));

const energy = useEnergy();
const storages = useStorages();
const route = useRoute();
const router = useRouter();

const address = computed(() => readAddress(route.query));
const span = computed(() => address.value.span);
const asked = computed(() => address.value.date);

watch([span, asked], () => void energy.open(span.value, asked.value), { immediate: true });
/** Whether the page shows today; a day without data leads away from it, the storage does not care. */
const isToday = computed(() => span.value === "day" && (asked.value === null || asked.value === energy.limits?.today));
watch(
  [span, asked, isToday],
  () => {
    if (span.value === "day") storages.open(asked.value, isToday.value);
    else storages.close();
  },
  { immediate: true },
);
onMounted(() => {
  energy.start();
  storages.start();
});
onBeforeUnmount(() => {
  energy.stop();
  storages.stop();
  storages.close();
});

/** The first day of what is shown or on its way. */
const date = computed<string | null>(() => {
  const day = energy.view?.date ?? asked.value ?? energy.limits?.today ?? null;
  return day === null ? null : startOf(span.value, day);
});
const today = computed(() => (energy.limits === null ? null : startOf(span.value, energy.limits.today)));
const canGoBack = computed(() => {
  const first = energy.limits?.first ?? null;
  return date.value !== null && first !== null && date.value > startOf(span.value, first);
});
const canGoOn = computed(() => date.value !== null && today.value !== null && date.value < today.value);

/** The period of today has no date in the address, so it stays today after midnight. */
function show(next: EnergySpan, day: string | null, replace = false): void {
  const current = energy.limits !== null && day !== null && startOf(next, day) === startOf(next, energy.limits.today);
  const query = writeAddress({ ...address.value, span: next, date: current ? null : day });
  void (replace ? router.replace({ query }) : router.push({ query }));
}

/** A date before the first data leads to the first day there is something to see on. */
watch(
  () => energy.view,
  (view) => {
    if (view?.first_day && view.date < startOf(view.span, view.first_day)) show(view.span, view.first_day, true);
  },
);

const NOW: EnergyQuantity[] = [
  "pv_production", "grid_import", "grid_export", "battery_charge", "battery_discharge", "house_consumption",
];
const ONLY_IF_FLOWING = new Set<EnergyQuantity>(["grid_export", "battery_charge", "battery_discharge"]);
const now = computed(() =>
  NOW.flatMap((quantity) => {
    const power = energy.now?.values[quantity];
    if (power?.status !== "valid" || power.power_w === null) return [];
    if (Number(power.power_w) < 0) return []; // a consumption below zero cannot be
    if (ONLY_IF_FLOWING.has(quantity) && Number(power.power_w) === 0) return [];
    const name = t(`energy.quantity.${quantity}`);
    return [`${name} ${watts(power.power_w, language.value)}`];
  }).join(" · "),
);
const until = computed(() => {
  const view = energy.view;
  if (view?.span !== "day" || !energy.running || view.total === null) return null;
  return t("energy.until", { time: clockIn(view.until, view.zone, language.value) });
});
const chart = computed(() => (energy.view === null ? null : chartOf(energy.view, language.value)));
</script>

<template>
  <div>
    <PeriodPicker :span="span" :asked="asked" :date="date" :can-go-back="canGoBack" :can-go-on="canGoOn" @show="show" />

    <p v-if="now" class="now" data-test="now"><strong>{{ t("energy.now") }}</strong> {{ now }}</p>
    <EnergyStorages v-if="storages.now" :doc="storages.now" :read-at="storages.readAt" />
    <p v-if="until" class="help until" data-test="until">{{ until }}</p>

    <p v-if="energy.loading" class="working" role="status"><BusySpinner /> {{ t("energy.loading") }}</p>
    <p v-if="energy.failed" class="note bad" role="alert" data-test="failed">{{ t(`energy.failed.${energy.failed}`) }}</p>

    <template v-if="energy.view">
      <EnergyHints :hints="energy.view.hints" />
      <p v-if="energy.view.total === null" class="note" data-test="empty">
        {{ t(energy.view.first_day === null ? "energy.empty.never" : "energy.empty") }}
      </p>
      <template v-else>
        <EnergyTiles :doc="energy.view" :total="energy.view.total" />
        <EnergyShares :doc="energy.view" />
        <section class="course" data-test="course">
          <h2>{{ t("energy.course") }}</h2>
          <EnergyChart v-if="chart" :model="chart" @open="(target) => show(target.span, target.date)" />
          <p v-else class="help">{{ t("energy.course.none") }}</p>
        </section>
        <EnergyFold v-if="chart" :title="t('energy.course.table')" data-test="course-table">
          <EnergyTable :model="chart" @open="(target) => show(target.span, target.date)" />
        </EnergyFold>
      </template>
    </template>
    <EnergyCharge v-if="storages.curve?.items.length" :doc="storages.curve" />
    <template v-if="energy.view">
      <EnergySources :doc="energy.view" :names="energy.names" />
    </template>
  </div>
</template>

<style scoped>
.course {
  margin: 0 0 20px;
}
.course h2 {
  font-size: 15px;
  margin: 0 0 8px;
}
.now {
  margin: 0 0 6px;
}
.until {
  margin: 0 0 14px;
}
</style>

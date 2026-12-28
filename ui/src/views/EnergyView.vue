<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import type { EnergyQuantity, EnergySpan } from "../api/types";
import BusySpinner from "../components/BusySpinner.vue";
import EnergyFold from "../components/energy/EnergyFold.vue";
import EnergyHints from "../components/energy/EnergyHints.vue";
import EnergyShares from "../components/energy/EnergyShares.vue";
import EnergySources from "../components/energy/EnergySources.vue";
import EnergyTable from "../components/energy/EnergyTable.vue";
import EnergyTiles from "../components/energy/EnergyTiles.vue";
import { chartOf } from "../energyChart";
import { clockIn, isDay, periodLabel, shiftDate, startOf } from "../energyDates";
import { watts } from "../energyText";
import { useEnergy } from "../stores/energy";
import { language, t } from "../text";

/** The drawing library is large: it comes after the numbers, and only on this page. */
const EnergyChart = defineAsyncComponent(() => import("../components/energy/EnergyChart.vue"));

const energy = useEnergy();
const route = useRoute();
const router = useRouter();

/** The words in the address are German like the other addresses of the UI. */
const SPANS: Record<EnergySpan, string> = { day: "tag", month: "monat", year: "jahr" };
const ORDER: EnergySpan[] = ["day", "month", "year"];

const span = computed<EnergySpan>(() => ORDER.find((s) => SPANS[s] === route.query.ansicht) ?? "day");
const asked = computed<string | null>(() => {
  const date = route.query.datum;
  return typeof date === "string" && isDay(date) ? date : null;
});

watch([span, asked], () => void energy.open(span.value, asked.value), { immediate: true });
onMounted(() => energy.start());
onBeforeUnmount(() => energy.stop());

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
  const query: Record<string, string> = { ansicht: SPANS[next] };
  const current = energy.limits !== null && day !== null && startOf(next, day) === startOf(next, energy.limits.today);
  if (day !== null && !current) query.datum = day;
  void (replace ? router.replace({ query }) : router.push({ query }));
}
function step(steps: number): void {
  if (date.value !== null) show(span.value, shiftDate(span.value, date.value, steps));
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
  <div class="energy">
    <div class="head">
      <div>
        <h1>{{ t("energy.title") }}</h1>
        <p class="lead">{{ t("energy.lead") }}</p>
      </div>
    </div>

    <div class="time">
      <div class="seg" role="group" :aria-label="t('energy.span')">
        <button
          v-for="one in ORDER"
          :key="one"
          type="button"
          :aria-pressed="span === one"
          :data-test="`span-${one}`"
          @click="show(one, asked)"
        >
          {{ t(`energy.span.${one}`) }}
        </button>
      </div>
      <div class="pages">
        <button class="btn small" type="button" :disabled="!canGoBack" :aria-label="t('energy.previous')" data-test="previous" @click="step(-1)">‹</button>
        <strong aria-live="polite" data-test="period">{{ date === null ? "…" : periodLabel(span, date, language) }}</strong>
        <button class="btn small" type="button" :disabled="!canGoOn" :aria-label="t('energy.next')" data-test="next" @click="step(1)">›</button>
        <button v-if="canGoOn" class="btn small" type="button" data-test="today" @click="show(span, null)">{{ t("energy.today") }}</button>
      </div>
    </div>

    <p v-if="now" class="now" data-test="now"><strong>{{ t("energy.now") }}</strong> {{ now }}</p>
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
      <EnergySources :doc="energy.view" :names="energy.names" />
    </template>
  </div>
</template>

<style scoped>
.lead {
  max-width: none;
  margin-bottom: 16px;
}
.time {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 20px;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
}
.pages {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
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

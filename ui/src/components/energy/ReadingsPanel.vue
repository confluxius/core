<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, watch } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import type { EnergySpan } from "../../api/types";
import { type EnergyAddress, readAddress, SPAN_ORDER, writeAddress } from "../../energyAddress";
import { startOf } from "../../energyDates";
import { barsOf, changesOf, lineOf, stretchesOf } from "../../readingChart";
import { summaryLine } from "../../readingText";
import { colourSlots, firstReading, fits, hasStatistics, kindOf } from "../../readings";
import { entityName, reading } from "../../stores/display";
import { type ReadingResult, useReadings } from "../../stores/readings";
import { t } from "../../text";
import BusySpinner from "../BusySpinner.vue";
import EnergyFold from "./EnergyFold.vue";
import PeriodPicker from "./PeriodPicker.vue";
import ReadingChanges from "./ReadingChanges.vue";
import ReadingPicker from "./ReadingPicker.vue";
import ReadingStretches from "./ReadingStretches.vue";
import ReadingSummary from "./ReadingSummary.vue";
import ReadingTable from "./ReadingTable.vue";

/** The course of any stored value of a device over a day, a month or a year. */
const ReadingChart = defineAsyncComponent(() => import("./ReadingChart.vue"));
const FIRST_DAY = "2000-01-01"; // the platform knows no day before

const readings = useReadings();
const route = useRoute();
const router = useRouter();
const address = computed(() => readAddress(route.query));
const span = computed(() => address.value.span);
const asked = computed(() => address.value.date);

function go(change: Partial<EnergyAddress>, replace = false): void {
  const query = writeAddress({ ...address.value, ...change });
  void (replace ? router.replace({ query }) : router.push({ query }));
}

watch(
  () => [span.value, asked.value, address.value.values.join(",")],
  () => void readings.open(span.value, asked.value, address.value.values),
  { immediate: true },
);
/** Nothing chosen yet: the first value of the first device; "back" still leaves the page. */
watch(
  () => [readings.listed, address.value.values.length],
  () => {
    const [first] = readings.devices;
    if (!readings.listed || address.value.values.length > 0 || first === undefined) return;
    const value = firstReading(first.entities);
    if (value !== null) go({ values: [value.entity_id] }, true);
  },
  { immediate: true },
);
/** A switch, a text or a number without a unit is kept for some days only: it has no year. */
const spans = computed<EnergySpan[]>(() => {
  const chosen = readings.devices.flatMap((d) => d.entities).filter((e) => address.value.values.includes(e.entity_id));
  return chosen.some((e) => !hasStatistics(kindOf(e))) ? SPAN_ORDER.filter((one) => one !== "year") : SPAN_ORDER;
});
watch(
  [spans, span],
  () => {
    if (!spans.value.includes(span.value)) go({ span: "month", date: null }, true);
  },
  { immediate: true },
);
onMounted(readings.start);
onBeforeUnmount(readings.stop);

const today = computed(() => readings.calendar?.today ?? null);
const date = computed<string | null>(() => {
  const late = asked.value !== null && today.value !== null && asked.value > today.value;
  const day = late ? today.value : (asked.value ?? today.value);
  return day === null ? null : startOf(span.value, day);
});
const current = computed(() => (today.value === null ? null : startOf(span.value, today.value)));
const canGoBack = computed(() => date.value !== null && date.value > FIRST_DAY);
const canGoOn = computed(() => date.value !== null && current.value !== null && date.value < current.value);
const running = computed(() => date.value !== null && date.value === current.value);

/** The period of today has no date in the address, so it stays today after midnight. */
function show(next: EnergySpan, day: string | null): void {
  const isCurrent = day !== null && today.value !== null && startOf(next, day) === startOf(next, today.value);
  go({ span: next, date: isCurrent ? null : day });
}

/** Values from an address that do not fit together: the first one decides. */
const shown = computed(() => {
  const read = readings.results.filter((r) => r.reply !== null);
  return read.filter((r, i) => i === 0 || fits(read.slice(0, 1).map((x) => x.entity), r.entity) === "ok");
});
const kind = computed(() => shown.value[0]?.kind ?? null);
const chosenDevice = computed(() => readings.devices.find((d) => d.uid === shown.value[0]?.entity.device_uid));
const slots = computed(() => {
  const [first] = shown.value;
  if (first === undefined) return [];
  const together = (chosenDevice.value?.entities ?? []).filter((e) => e === first.entity || fits([first.entity], e) === "ok");
  return colourSlots(shown.value.map((r) => r.entity.entity_id), together.map((e) => e.entity_id));
});
const unit = computed(() => {
  const own = shown.value[0]?.entity.unit ?? "";
  return kind.value === "counter" ? reading("0", own).unit : own;
});

const lines = computed(() => {
  const doc = readings.calendar;
  if (doc === null || (kind.value !== "number" && kind.value !== "plain")) return [];
  return shown.value.flatMap((r) => (r.reply === null ? [] : [lineOf(r.entity, entityName(r.entity), r.reply, doc)]));
});
const bars = computed(() => {
  const doc = readings.calendar;
  if (doc === null || kind.value !== "counter") return [];
  return shown.value.flatMap(({ entity, reply }) =>
    reply === null || reply.level === "raw" ? [] : [barsOf(entity, entityName(entity), reply.items, doc)],
  );
});
const pointsOf = ({ reply }: ReadingResult) => (reply?.level === "raw" ? reply.points : []);
const lanes = computed(() => {
  const doc = readings.calendar;
  if (doc === null || kind.value !== "flag") return [];
  return shown.value.map((r) => ({ entity: r.entity, stretches: stretchesOf(pointsOf(r), doc, Date.now()) }));
});
const changes = computed(() => {
  const doc = readings.calendar;
  const [first] = shown.value;
  return doc === null || first === undefined || kind.value !== "text" ? [] : changesOf(first.entity, pointsOf(first), doc);
});
const hasValues = computed(
  () =>
    lines.value.some((l) => l.dots.some((d) => d.y !== null)) ||
    bars.value.some((b) => b.values.some((v) => v !== null)) ||
    lanes.value.some((l) => l.stretches.some((s) => s.state !== "unknown")) ||
    changes.value.length > 0,
);
/** Lines keep their peaks when values are left out; a switch or a text does not keep its changes. */
const isThinned = computed(
  () => (kind.value === "flag" || kind.value === "text") && shown.value.some(({ reply }) => reply?.level === "raw" && reply.thinned),
);
const isLimited = computed(() => kind.value !== null && !hasStatistics(kind.value));

function failure(result: ReadingResult): string {
  const name = entityName(result.entity);
  return t(result.failed === "unavailable" ? "readings.failed.unavailable" : "readings.failed.one", { name });
}
</script>

<template>
  <div>
    <PeriodPicker :span="span" :spans="spans" :asked="asked" :date="date" :can-go-back="canGoBack" :can-go-on="canGoOn" @show="show" />

    <p v-if="readings.failed" class="note bad" role="alert" data-test="readings-lost">{{ t("readings.failed.lost") }}</p>
    <p v-if="readings.listed && readings.devices.length === 0" class="note" data-test="readings-none">
      {{ t("readings.none") }} <RouterLink :to="{ name: 'devices' }">{{ t("readings.none.link") }}</RouterLink>
    </p>
    <p v-for="id in readings.missing" :key="id" class="note" data-test="readings-missing">{{ t("readings.missing", { id }) }}</p>
    <ReadingPicker
      v-if="readings.devices.length > 0"
      :devices="readings.devices"
      :chosen="address.values"
      @choose="(values) => go({ values })"
    />

    <p v-if="readings.loading" class="working" role="status"><BusySpinner /> {{ t("readings.loading") }}</p>
    <template v-for="one in readings.results" :key="one.entity.entity_id">
      <p v-if="one.failed" class="note bad" role="alert" data-test="reading-failed">{{ failure(one) }}</p>
    </template>

    <section v-if="shown.length > 0 && readings.calendar" class="course" data-test="reading-course">
      <p v-if="!hasValues" class="help" data-test="reading-empty">{{ t("readings.empty") }}</p>
      <template v-else>
        <p v-if="isThinned" class="note" data-test="reading-thinned">{{ t("readings.thinned") }}</p>
        <ReadingChart
          v-if="lines.length > 0 || bars.length > 0"
          :lines="lines"
          :bars="bars"
          :slots="slots"
          :unit="unit"
          :doc="readings.calendar"
          :stepped="kind === 'plain'"
          :figures="shown.some((one) => summaryLine(one) !== null)"
        />
        <ReadingStretches v-if="lanes.length > 0" :rows="lanes" :doc="readings.calendar" />
        <ReadingChanges v-if="changes.length > 0 && shown[0]" :name="entityName(shown[0].entity)" :changes="changes" :doc="readings.calendar" />
        <ReadingSummary :results="shown" :running="running" />
      </template>
      <p v-if="isLimited" class="help" data-test="reading-limited">{{ t("readings.limited") }}</p>
    </section>
    <EnergyFold v-if="hasValues && bars.length > 0 && readings.calendar" :title="t('readings.table')">
      <ReadingTable :bars="bars" :unit="unit" :doc="readings.calendar" />
    </EnergyFold>
  </div>
</template>

<style scoped>
.course {
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 14px;
  margin: 0 0 14px;
}
.course p {
  margin: 8px 0 0;
}
</style>

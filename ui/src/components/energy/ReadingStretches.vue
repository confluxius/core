<script setup lang="ts">
import type { CalendarDoc } from "../../api/types";
import { clockIn, momentIn } from "../../energyDates";
import type { Stretch } from "../../readingChart";
import type { EntityRecord } from "../../stores/devices";
import { entityName, flagWord } from "../../stores/display";
import { language, t } from "../../text";
import EnergyFold from "./EnergyFold.vue";

/** Switches over the period: a lane each, and the same as a list. */
const props = defineProps<{ rows: { entity: EntityRecord; stretches: Stretch[] }[]; doc: CalendarDoc }>();
const MAX_LISTED = 200;
const STATES: Stretch["state"][] = ["on", "off", "unknown"];

const start = (): number => Date.parse(props.doc.start);
const share = (ms: number): string => `${(100 * ms) / (Date.parse(props.doc.end) - start())}%`;
function wordOf(entity: EntityRecord, state: Stretch["state"]): string {
  return state === "unknown" ? t("readings.unknown") : flagWord(entity, state === "on", t);
}
function timeOf(at: number): string {
  return props.doc.span === "day" ? clockIn(new Date(at), props.doc.zone, language.value) : momentIn(at, props.doc.zone, language.value);
}
function textOf(entity: EntityRecord, one: Stretch): string {
  return t("readings.stretch", { from: timeOf(one.from), to: timeOf(one.to), state: wordOf(entity, one.state) });
}
/** Five marks along the period. */
const marks = (): string[] =>
  [0, 0.25, 0.5, 0.75].map((part) => {
    const at = start() + part * (Date.parse(props.doc.end) - start());
    return props.doc.span === "day" ? timeOf(at) : momentIn(at, props.doc.zone, language.value, false);
  });
</script>

<template>
  <div>
    <div v-for="row in rows" :key="row.entity.entity_id" class="row" :data-test="`lane-${row.entity.entity_id}`">
      <h3>{{ entityName(row.entity) }}</h3>
      <div class="lane" aria-hidden="true">
        <span
          v-for="one in row.stretches"
          :key="one.from"
          :class="one.state"
          :style="{ left: share(one.from - start()), width: share(one.to - one.from) }"
          :title="textOf(row.entity, one)"
        />
      </div>
      <div class="marks" aria-hidden="true"><span v-for="mark in marks()" :key="mark">{{ mark }}</span></div>
      <p class="key">
        <span v-for="state in STATES" :key="state"><i :class="state" aria-hidden="true" />{{ wordOf(row.entity, state) }}</span>
      </p>
      <EnergyFold :title="t('readings.list')" data-test="reading-list">
        <p v-if="row.stretches.length > MAX_LISTED" class="help">{{ t("readings.newest", { max: MAX_LISTED }) }}</p>
        <ul>
          <li v-for="one in row.stretches.slice(-MAX_LISTED).reverse()" :key="one.from">{{ textOf(row.entity, one) }}</li>
        </ul>
      </EnergyFold>
    </div>
  </div>
</template>

<style scoped>
h3 {
  font-size: 14px;
  font-weight: 600;
  margin: 12px 0 6px;
}
.lane {
  position: relative;
  height: 26px;
  border: 1px solid var(--line);
  border-radius: 4px;
  overflow: hidden;
}
.lane span {
  position: absolute;
  top: 0;
  bottom: 0;
  min-width: 1px;
}
.on {
  background: var(--reading-1);
}
.off {
  background: var(--surface);
}
.unknown {
  background: repeating-linear-gradient(135deg, var(--fg-dim) 0 1px, transparent 1px 6px);
}
.marks {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  font-size: 12px;
  color: var(--fg-dim);
  margin-top: 3px;
}
.key {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  font-size: 13px;
  margin: 6px 0 10px;
}
.key span {
  display: flex;
  gap: 6px;
  align-items: center;
}
.key i {
  width: 14px;
  height: 12px;
  border: 1px solid var(--line);
  border-radius: 2px;
}
ul {
  margin: 0;
  padding: 0;
  list-style: none;
  font-size: 13.5px;
  max-height: 420px;
  overflow: auto;
}
li {
  padding: 3px 0;
}
</style>

<script setup lang="ts">
import type { EnergySpan } from "../../api/types";
import { SPAN_ORDER } from "../../energyAddress";
import { periodLabel, shiftDate } from "../../energyDates";
import { language, t } from "../../text";

/** Day, month or year, and paging through them. */
const props = withDefaults(defineProps<{
  span: EnergySpan;
  /** What there is to choose from. */
  spans?: EnergySpan[];
  /** What was asked for; null: today. A change of the span keeps it. */
  asked: string | null;
  /** The first day of what is shown; null while it is not known. */
  date: string | null;
  canGoBack: boolean;
  canGoOn: boolean;
}>(), { spans: () => SPAN_ORDER });
const emit = defineEmits<{ show: [span: EnergySpan, date: string | null] }>();

function step(steps: number): void {
  if (props.date !== null) emit("show", props.span, shiftDate(props.span, props.date, steps));
}
</script>

<template>
  <div class="time">
    <div class="seg" role="group" :aria-label="t('energy.span')">
      <button
        v-for="one in spans"
        :key="one"
        type="button"
        :aria-pressed="span === one"
        :data-test="`span-${one}`"
        @click="emit('show', one, asked)"
      >
        {{ t(`energy.span.${one}`) }}
      </button>
    </div>
    <div class="pages">
      <button class="btn small" type="button" :disabled="!canGoBack" :aria-label="t('energy.previous')" data-test="previous" @click="step(-1)">‹</button>
      <strong aria-live="polite" data-test="period">{{ date === null ? "…" : periodLabel(span, date, language) }}</strong>
      <button class="btn small" type="button" :disabled="!canGoOn" :aria-label="t('energy.next')" data-test="next" @click="step(1)">›</button>
      <button v-if="canGoOn" class="btn small" type="button" data-test="today" @click="emit('show', span, null)">{{ t("energy.today") }}</button>
    </div>
  </div>
</template>

<style scoped>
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
</style>

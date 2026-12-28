<script setup lang="ts">
import { computed } from "vue";
import type { EnergyDoc, EnergyQuantity } from "../../api/types";
import { kwh, percent, shares } from "../../energyText";
import { language, t } from "../../text";

const props = defineProps<{ doc: EnergyDoc }>();

const found = computed(() => shares(props.doc));
const bars = computed(() =>
  (["origin", "use"] as const).flatMap((name) => {
    const parts = found.value[name];
    return parts === null ? [] : [{ name, parts }];
  }),
);
const MEASURED: EnergyQuantity[] = ["pv_production", "battery_discharge", "grid_import", "battery_charge", "grid_export"];
/** Instead of the bars: the plain numbers, when they do not add up to parts. */
const measured = computed(() =>
  bars.value.length > 0
    ? []
    : MEASURED.flatMap((quantity) => {
        const amount = props.doc.compared[quantity];
        return amount === undefined ? [] : [{ quantity, amount }];
      }),
);
</script>

<template>
  <section v-for="bar in bars" :key="bar.name" class="shares" :data-test="bar.name">
    <h2>{{ t(`energy.${bar.name}`) }}</h2>
    <div class="bar" aria-hidden="true">
      <span
        v-for="share in bar.parts.filter((s) => s.percent >= 0.5)"
        :key="share.part"
        :class="share.part"
        :style="{ flexGrow: share.percent }"
      />
    </div>
    <ul>
      <li v-for="share in bar.parts" :key="share.part">
        <span class="mark" :class="share.part" aria-hidden="true" />
        <span>{{ t(`energy.part.${share.part}`) }}</span>
        <strong>{{ kwh(share.kwh, language) }}</strong>
        <span class="dim">{{ percent(share.percent / 100, language) }}</span>
      </li>
    </ul>
  </section>
  <section v-if="measured.length" class="shares" data-test="measured">
    <h2>{{ t("energy.measured") }}</h2>
    <p class="help">{{ t("energy.measured.text") }}</p>
    <ul>
      <li v-for="item in measured" :key="item.quantity">
        <span>{{ t(`energy.quantity.${item.quantity}`) }}</span>
        <strong>{{ kwh(item.amount, language) }}</strong>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.shares {
  margin: 0 0 20px;
}
h2 {
  font-size: 15px;
  margin: 0 0 8px;
}
.bar {
  display: flex;
  gap: 2px;
  height: 18px;
}
.bar span {
  min-width: 3px;
  flex-basis: 0;
}
.bar span:first-child {
  border-radius: 4px 0 0 4px;
}
.bar span:last-child {
  border-radius: 0 4px 4px 0;
}
.bar span:only-child {
  border-radius: 4px;
}
ul {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 22px;
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
}
li {
  display: flex;
  align-items: center;
  gap: 7px;
}
.mark {
  width: 10px;
  height: 10px;
  border-radius: 2px;
}
.sun {
  background: var(--energy-sun);
}
.battery {
  background: var(--energy-battery);
}
.grid {
  background: var(--energy-grid);
}
.house {
  background: var(--energy-house);
}
.dim {
  color: var(--fg-dim);
}
.help {
  margin: 0;
}
</style>

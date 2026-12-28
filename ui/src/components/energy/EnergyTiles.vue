<script setup lang="ts">
import { computed } from "vue";
import type { EnergyDoc, EnergyKpi, EnergyPeriod, EnergyQuantity } from "../../api/types";
import { doubtful, exceeds, kwh, percent } from "../../energyText";
import { language, t } from "../../text";

const props = defineProps<{ doc: EnergyDoc; total: EnergyPeriod }>();

interface Tile {
  name: string;
  value: string;
  /** What the number means, or what is wrong with it. */
  text: string;
}

const has = (code: string) => props.doc.hints.some((hint) => hint.code === code);
const missing = computed(() =>
  new Set(props.doc.hints.filter((h) => h.code === "missing_role").map((h) => h.params.quantity)),
);

function energy(name: string, quantity: EnergyQuantity): Tile {
  const found = props.total.values[quantity];
  const text = t(`energy.tile.${name}.text`);
  if (quantity === "house_consumption" && doubtful(props.doc)) return { name, value: t("energy.implausible"), text };
  if (found.energy_kwh === null) return { name, value: t("energy.unknown"), text };
  const amount = kwh(found.energy_kwh, language.value);
  // without a place the production only seems to miss the nights
  const nights = quantity === "pv_production" && has("location_missing") && !has("missing_hours");
  const partial = found.status === "partial" && !nights;
  return { name, value: partial ? t("energy.at_least", { amount }) : amount, text };
}

function shareValue(kpi: EnergyKpi, known: boolean): string {
  if (!props.doc.plausible) return t("energy.implausible");
  if (kpi.value !== null && !known) return t("energy.unknown");
  if (kpi.value !== null) return percent(kpi.value, language.value);
  if (kpi.reason === "no_production") return t("energy.no_production");
  return t("energy.unknown");
}

function noteOf(kpi: EnergyKpi): string | null {
  if (!props.doc.plausible || kpi.value === null) return null;
  if (has("coarse_meter")) return "energy.rough";
  return kpi.reason === "partial" ? "energy.partial_share" : null;
}
function share(name: string, kpi: EnergyKpi, known: boolean): Tile {
  const note = known ? noteOf(kpi) : null;
  return { name, value: shareValue(kpi, known), text: t(note ?? `energy.tile.${name}.text`) };
}

/** Without a production nothing here means anything; without a grid meter it is all there is. */
const tiles = computed<Tile[]>(() => {
  if (missing.value.has("pv_production")) return [];
  const production = energy("production", "pv_production");
  if (missing.value.size > 0) return [production];
  return [
    production,
    energy("consumption", "house_consumption"),
    share("own-use", props.total.kpis.self_consumption_rate, !exceeds(props.doc, "grid_export", "pv_production")),
    share("autarky", props.total.kpis.autarky, !has("location_missing") && !exceeds(props.doc, "grid_import", "house_consumption")),
  ];
});
</script>

<template>
  <div v-if="tiles.length" class="tiles">
    <div v-for="tile in tiles" :key="tile.name" class="tile" :data-test="`tile-${tile.name}`">
      <div class="label">{{ t(`energy.tile.${tile.name}`) }}</div>
      <div class="value">{{ tile.value }}</div>
      <div class="text">{{ tile.text }}</div>
    </div>
  </div>
</template>

<style scoped>
.tiles {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin: 0 0 20px;
}
@media (max-width: 1000px) {
  .tiles {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 480px) {
  .tiles {
    grid-template-columns: minmax(0, 1fr);
  }
}
.tile {
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px 14px;
}
.label {
  font-weight: 600;
}
.value {
  margin: 4px 0;
  font-size: 24px;
  font-weight: 600;
  overflow-wrap: anywhere;
}
.text {
  font-size: 12.5px;
  color: var(--fg-dim);
}
</style>

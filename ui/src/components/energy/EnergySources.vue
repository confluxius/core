<script setup lang="ts">
import { computed } from "vue";
import { RouterLink } from "vue-router";
import type { EnergyDoc, EnergyQuantity, EnergySource } from "../../api/types";
import { kwh } from "../../energyText";
import { language, t } from "../../text";
import EnergyFold from "./EnergyFold.vue";

const props = defineProps<{ doc: EnergyDoc; names: ReadonlyMap<string, string> }>();

const ORDER: EnergyQuantity[] = [
  "pv_production", "grid_import", "grid_export", "battery_charge", "battery_discharge", "house_consumption",
];
const groups = computed(() =>
  ORDER.map((quantity) => ({ quantity, sources: props.doc.sources.filter((s) => s.quantity === quantity) })).filter(
    (group) => group.sources.length > 0,
  ),
);
const amount = (source: EnergySource): string =>
  source.energy_kwh === null ? t("energy.sources.none") : kwh(source.energy_kwh, language.value);
</script>

<template>
  <EnergyFold v-if="groups.length" :title="t('energy.sources')" :open="!doc.plausible" data-test="sources">
    <p class="help">{{ t("energy.sources.text") }}</p>
    <section v-for="group in groups" :key="group.quantity">
      <h3>{{ t(`energy.quantity.${group.quantity}`) }}</h3>
      <ul>
        <li
          v-for="source in group.sources"
          :key="source.entity_id"
          :data-test="`source-${source.quantity}-${source.device_uid}`"
        >
          <span class="name">
            <RouterLink to="/geraete">{{ names.get(source.device_uid) ?? source.entity_id }}</RouterLink>
            <span v-if="source.whole_kwh" class="help">{{ t("energy.sources.whole") }}</span>
          </span>
          <span class="amount">{{ amount(source) }}</span>
        </li>
      </ul>
    </section>
  </EnergyFold>
</template>

<style scoped>
h3 {
  font-size: 13px;
  margin: 12px 0 4px;
}
ul {
  list-style: none;
  margin: 0;
  padding: 0;
}
li {
  display: flex;
  justify-content: space-between;
  gap: 14px;
  padding: 6px 0;
  border-top: 1px solid var(--line);
}
.name {
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow-wrap: anywhere;
}
.amount {
  flex: none;
  font-variant-numeric: tabular-nums;
}
</style>

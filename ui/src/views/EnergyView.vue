<script setup lang="ts">
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";
import EnergyBalance from "../components/energy/EnergyBalance.vue";
import ReadingsPanel from "../components/energy/ReadingsPanel.vue";
import { type EnergyAddress, readAddress, writeAddress } from "../energyAddress";
import { t } from "../text";

/** Two views of the same period: the balance of the plant, and the course of any value. */
const VIEWS: EnergyAddress["show"][] = ["balance", "readings"];
const route = useRoute();
const router = useRouter();
const address = computed(() => readAddress(route.query));

function choose(show: EnergyAddress["show"]): void {
  if (show !== address.value.show) void router.push({ query: writeAddress({ ...address.value, show }) });
}
</script>

<template>
  <div class="energy">
    <div class="head">
      <div>
        <h1>{{ t("energy.title") }}</h1>
        <p class="lead">{{ t(address.show === "balance" ? "energy.lead" : "readings.lead") }}</p>
      </div>
    </div>
    <div class="seg views" role="group" :aria-label="t('energy.show')">
      <button
        v-for="one in VIEWS"
        :key="one"
        type="button"
        :aria-pressed="address.show === one"
        :data-test="`show-${one}`"
        @click="choose(one)"
      >
        {{ t(`energy.show.${one}`) }}
      </button>
    </div>
    <EnergyBalance v-if="address.show === 'balance'" />
    <ReadingsPanel v-else />
  </div>
</template>

<style scoped>
.lead {
  max-width: none;
  margin-bottom: 16px;
}
.views {
  margin-bottom: 14px;
}
</style>

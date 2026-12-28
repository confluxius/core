<script setup lang="ts">
import { computed } from "vue";
import { RouterLink } from "vue-router";
import type { EnergyHint } from "../../api/types";
import { kwh } from "../../energyText";
import { useSession } from "../../stores/session";
import { language, t } from "../../text";

const props = defineProps<{ hints: EnergyHint[] }>();
const session = useSession();

/** Codes with their next step; `serious`: a number on the page is wrong or missing. */
const KNOWN = new Map<string, { to?: string; serious?: boolean }>([
  ["missing_role", { to: "/geraete", serious: true }],
  ["not_measured_then", {}],
  ["export_exceeds", { to: "/geraete", serious: true }],
  ["negative_house", { to: "/geraete", serious: true }],
  ["coarse_meter", {}],
  ["location_missing", { to: "/stammdaten" }],
  ["missing_hours", {}],
  ["catch_up", {}],
]);
const ENERGIES = new Set(["export", "available", "tolerance", "house"]);

function textOf({ code, params }: EnergyHint): string {
  if (!KNOWN.has(code)) return t("energy.hint.other", { code });
  const shown: Record<string, string> = {};
  for (const [name, value] of Object.entries(params)) {
    if (name === "quantity") shown.quantity = t(`energy.quantity.${value}`);
    else shown[name] = ENERGIES.has(name) ? kwh(value, language.value) : value;
  }
  return t(params.hours === "1" ? `energy.hint.${code}.one` : `energy.hint.${code}`, shown);
}

const rows = computed(() =>
  props.hints.map((hint) => {
    const known = KNOWN.get(hint.code);
    const to = session.readOnly ? undefined : known?.to;
    const link = to === undefined ? "" : t(`energy.hint.to${to.replace("/", ".")}`);
    return { ...hint, text: textOf(hint), to, link, serious: known?.serious === true };
  }),
);
</script>

<template>
  <p
    v-for="row in rows"
    :key="`${row.code}:${row.params.quantity ?? ''}`"
    class="note"
    :class="{ warn: row.serious }"
    :data-test="`hint-${row.code}`"
  >
    {{ row.text }}
    <RouterLink v-if="row.to" :to="row.to">{{ row.link }}</RouterLink>
  </p>
</template>

<style scoped>
.note {
  margin: 0 0 12px;
}
</style>

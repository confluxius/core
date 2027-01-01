<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { RouterLink, useRoute } from "vue-router";
import { ApiError } from "../api/client";
import type { BatteryGroupDoc } from "../api/types";
import { ageOf, momentText, numberText } from "../batteryText";
import BusySpinner from "../components/BusySpinner.vue";
import RestartButton from "../components/RestartButton.vue";
import { useSession } from "../stores/session";
import { language, t } from "../text";

const REFRESH_MS = 30_000;
const FIRST_MS = 2_000; // a new group needs a moment for its first result

const session = useSession();
const route = useRoute();
const instance = String(route.params.instance);
const doc = ref<BatteryGroupDoc | null>(null);
const problem = ref<"lost" | "missing" | null>(null);
const now = ref(new Date());
let timer: ReturnType<typeof setTimeout> | undefined;
let left = false;

async function load(): Promise<void> {
  try {
    doc.value = await session.api.get<BatteryGroupDoc>(`/api/v1/battery-groups/${encodeURIComponent(instance)}`);
    problem.value = null;
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
    problem.value = error.status === 404 ? "missing" : "lost";
  }
  now.value = new Date();
}
/** Whether the group has not said anything yet, not even what it lacks. */
const silent = () => doc.value?.soc === null && doc.value.gaps.length === 0;
async function follow(): Promise<void> {
  await load();
  if (!left) timer = setTimeout(() => void follow(), silent() ? FIRST_MS : REFRESH_MS);
}
onMounted(() => void follow());
onBeforeUnmount(() => {
  left = true;
  clearTimeout(timer);
});

const number = (value: string | null, unit: string, digits = 1) =>
  value === null ? "–" : `${numberText(value, language.value, digits)} ${unit}`;

const level = computed(() => {
  const found = doc.value;
  if (!found?.reference || !found.level) return null;
  if (found.level === "ok" || found.level_since === null) return t(`battery.level.${found.level}`);
  const time = momentText(found.level_since, now.value, language.value);
  return t("battery.level.since", { level: t(`battery.level.${found.level}`), time });
});

const deviation = computed(() => {
  const value = doc.value?.deviation ?? null;
  if (value === null) return null;
  const size = Number(value);
  if (size === 0) return t("battery.deviation.same");
  const text = `${size > 0 ? "+" : ""}${numberText(value, language.value)}`;
  return t(size > 0 ? "battery.deviation.more" : "battery.deviation.less", { number: text });
});

const gaps = computed(() =>
  (doc.value?.gaps ?? []).map((gap) => {
    const name = gap.name ?? t("battery.gap.unnamed");
    if (gap.gap !== "old" || gap.since === null) return t(`battery.gap.${gap.gap}`, { name });
    return t("battery.gap.old.since", { name, time: momentText(gap.since, now.value, language.value) });
  }),
);
const withCells = computed(() => (doc.value?.batteries ?? []).some((battery) => battery.cell_delta !== null));

function age(measured: string | null): string {
  if (measured === null) return "–";
  const { unit, count } = ageOf(measured, now.value);
  return t(`battery.age.${unit}`, { count });
}
</script>

<template>
  <div class="battery">
    <p><RouterLink :to="{ name: 'devices' }">{{ t("battery.back") }}</RouterLink></p>
    <p v-if="problem === 'missing'" class="note" role="status" data-test="missing">{{ t("battery.foreign") }}</p>
    <p v-else-if="doc === null && problem === null" role="status"><BusySpinner small /> {{ t("battery.loading") }}</p>
    <p v-if="problem === 'lost'" class="note bad" role="status" data-test="lost">{{ t("battery.lost") }}</p>

    <template v-if="doc !== null && problem !== 'missing'">
      <div class="head">
        <h1>{{ doc.name }}</h1>
        <strong v-if="level" class="level" :class="doc.level" data-test="level">{{ level }}</strong>
        <RouterLink v-if="session.role === 'operator'" class="btn small" :to="{ name: 'battery-group-edit', params: { instance } }" data-test="edit">
          {{ t("battery.edit") }}
        </RouterLink>
      </div>
      <div v-if="route.query.neustart" class="note" role="status">
        <p>{{ t("devices.restart_needed") }}</p>
        <RestartButton />
      </div>

      <div v-if="gaps.length" class="note warn" role="status" data-test="gaps">
        <strong>{{ t(doc.reference ? "battery.paused" : "battery.unavailable") }}</strong>
        <ul>
          <li v-for="(line, i) in gaps" :key="i">{{ line }}</li>
        </ul>
      </div>

      <div class="tiles">
        <section class="tile">
          <h2>{{ t("battery.together") }}</h2>
          <p class="big" data-test="group-soc">{{ doc.soc === null ? t("battery.no_value") : number(doc.soc, "%") }}</p>
          <p v-if="doc.remaining !== null && doc.capacity !== null" class="help" data-test="group-charge">
            {{ t("battery.charge", { remaining: numberText(doc.remaining, language), capacity: numberText(doc.capacity, language) }) }}
          </p>
        </section>
        <section v-if="doc.reference" class="tile" data-test="reference">
          <h2>{{ doc.reference.name ?? t("battery.gap.unnamed") }}</h2>
          <p class="big">{{ doc.reference.value === null ? t("battery.no_value") : number(doc.reference.value, "%") }}</p>
          <p class="help">{{ t("battery.measured_outside") }}</p>
        </section>
      </div>
      <p v-if="deviation" class="deviation" data-test="deviation">{{ deviation }}</p>

      <table class="table">
        <thead>
          <tr>
            <th scope="col">{{ t("battery.column.name") }}</th>
            <th scope="col" class="number">{{ t("battery.column.soc") }}</th>
            <th scope="col" class="number">{{ t("battery.column.remaining") }}</th>
            <th scope="col" class="number">{{ t("battery.column.capacity") }}</th>
            <th v-if="withCells" scope="col" class="number">{{ t("battery.column.cells") }}</th>
            <th scope="col" class="number">{{ t("battery.column.age") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(battery, i) in doc.batteries" :key="i" data-test="battery">
            <th scope="row">{{ battery.name ?? t("battery.gap.unnamed") }}</th>
            <td class="number" :data-label="t('battery.column.soc')">{{ number(battery.soc, "%") }}</td>
            <td class="number" :data-label="t('battery.column.remaining')">{{ number(battery.remaining, "Ah") }}</td>
            <td class="number" :data-label="t('battery.column.capacity')">
              <span>{{ number(battery.capacity, "Ah") }}<span v-if="battery.capacity_typed" class="help"> ({{ t("battery.typed") }})</span></span>
            </td>
            <td v-if="withCells" class="number" :data-label="t('battery.column.cells')">{{ number(battery.cell_delta, "V", 3) }}</td>
            <td class="number" :data-label="t('battery.column.age')">{{ age(battery.measured_at) }}</td>
          </tr>
        </tbody>
      </table>
    </template>
  </div>
</template>

<style scoped>
.battery {
  max-width: 60rem;
}
.head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 16px;
  margin-bottom: 16px;
}
h1 {
  margin: 0;
}
.level {
  border-radius: 999px;
  padding: 4px 12px;
  font-size: 13.5px;
  background: var(--accent-soft);
}
.level.hint {
  border: 1px solid var(--warn);
}
.level.warning {
  background: var(--bad-soft);
  border: 1px solid var(--bad);
}
.note ul {
  margin: 4px 0 0;
  padding-left: 20px;
}
.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr));
  gap: 14px;
}
.tile {
  background: var(--group);
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 14px 18px;
}
.tile h2 {
  margin: 0;
  font-size: 13.5px;
  color: var(--fg-dim);
}
.tile p {
  margin: 4px 0 0;
}
.big {
  font-size: 28px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.deviation {
  margin: 14px 0 0;
  font-weight: 600;
}
table {
  margin-top: 20px;
}
.table tbody th {
  font-size: inherit;
  color: inherit;
}
.table .number {
  text-align: right;
  padding-right: 0;
  padding-left: 12px;
  font-variant-numeric: tabular-nums;
}
@media (max-width: 600px) {
  thead {
    display: none;
  }
  tr,
  tbody,
  table {
    display: block;
  }
  tr {
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 8px 14px;
    margin-bottom: 10px;
  }
  .table tbody th,
  .table .number {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    border-bottom: 0;
    padding: 4px 0;
  }
  .table .number::before {
    content: attr(data-label);
    color: var(--fg-dim);
  }
}
</style>

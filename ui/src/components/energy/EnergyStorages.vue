<script setup lang="ts">
import { computed } from "vue";
import { RouterLink } from "vue-router";
import type { StorageItem, StoragesDoc } from "../../api/types";
import { momentText, numberText } from "../../batteryText";
import { useSession } from "../../stores/session";
import { flowText } from "../../storageText";
import { language, t } from "../../text";

/** How full the storage is right now. Not one of the tiles: those are sums of the period. */
const props = defineProps<{ doc: StoragesDoc; readAt: Date }>();
const session = useSession();

/** Some batteries are only asked every two minutes: older than that, the time is told. */
const OLD_MS = 120_000;

const percent = (value: string) => `${numberText(value, language.value)} %`;
const time = (iso: string) => momentText(iso, props.readAt, language.value);

function detailOf(item: StorageItem): string {
  const { remaining, capacity } = item;
  const parts = [flowText(item.power_w, language.value)];
  if (remaining !== null && capacity !== null) {
    parts.push(t("battery.charge", {
      remaining: numberText(remaining, language.value), capacity: numberText(capacity, language.value),
    }));
  }
  return parts.filter((part) => part !== null).join(" · ");
}

function ageOf(item: StorageItem): string | null {
  const at = item.measured_at;
  if (item.soc === null || at === null) return null;
  const old = props.readAt.getTime() - new Date(at).getTime() > OLD_MS;
  return old ? t("energy.storage.as_of", { time: time(at) }) : null;
}

/** Only while the group and its shunt disagree. */
function alertOf(item: StorageItem): string | null {
  const group = item.group;
  if (!group?.level || group.level === "ok") return null;
  const level = t(`battery.level.${group.level}`);
  const since = group.level_since === null ? level : t("battery.level.since", { level, time: time(group.level_since) });
  const shunt = group.reference_name ?? t("battery.gap.unnamed");
  return group.reference === null ? since : `${shunt} ${percent(group.reference)} · ${since}`;
}

const rows = computed(() =>
  props.doc.items.map((item) => ({
    id: item.entity_id,
    name: item.name,
    soc: item.soc === null ? null : percent(item.soc),
    width: `${Math.min(100, Math.max(0, Number(item.soc ?? 0)))}%`,
    detail: detailOf(item),
    age: ageOf(item),
    alert: alertOf(item),
    level: item.group?.level ?? null,
    group: item.group?.instance ?? null,
  })),
);
</script>

<template>
  <div class="storages">
    <section v-for="row in rows" :key="row.id" class="storage" data-test="storage">
      <div class="head">
        <h2>{{ t("energy.storage") }} <span class="name">{{ row.name }}</span></h2>
        <RouterLink v-if="row.group" :to="{ name: 'battery-group', params: { instance: row.group } }" data-test="storage-group">
          {{ t("battery.device.view") }}
        </RouterLink>
      </div>
      <p v-if="row.soc === null" class="none">{{ t("energy.storage.unavailable") }}</p>
      <div v-else class="charge">
        <strong class="value">{{ row.soc }}</strong>
        <span class="bar" aria-hidden="true" data-test="storage-bar"><span :style="{ width: row.width }" /></span>
      </div>
      <p v-if="row.detail">{{ row.detail }}</p>
      <p v-if="row.alert" class="alert" :class="row.level">{{ row.alert }}</p>
      <p v-if="row.age" class="help">{{ row.age }}</p>
    </section>
  </div>
  <p v-if="doc.candidates > 0" class="note" data-test="storage-choose">
    {{ t("energy.storage.choose") }}
    <template v-if="doc.suggest_group">{{ t("energy.storage.choose.group") }}</template>
    <template v-if="!session.readOnly">
      {{ " " }}<RouterLink to="/geraete">{{ t("energy.hint.to.geraete") }}</RouterLink>
      <template v-if="doc.suggest_group">
        · <RouterLink :to="{ name: 'battery-group-new' }">{{ t("energy.storage.new_group") }}</RouterLink>
      </template>
    </template>
  </p>
  <p v-if="!doc.counted" class="note" data-test="storage-uncounted">
    {{ t("energy.storage.uncounted") }}
    <RouterLink v-if="!session.readOnly" to="/geraete">{{ t("energy.hint.to.geraete") }}</RouterLink>
  </p>
</template>

<style scoped>
.storages {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr));
  gap: 12px;
}
.storages:not(:empty) {
  margin: 12px 0;
}
.storage {
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px 14px;
}
.head {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  align-items: baseline;
  justify-content: space-between;
}
h2 {
  font-size: 15px;
  margin: 0;
  overflow-wrap: anywhere;
}
.name {
  font-weight: 400;
  color: var(--fg-dim);
}
p {
  margin: 4px 0 0;
}
.charge {
  display: flex;
  gap: 14px;
  align-items: center;
  margin-top: 4px;
}
.value {
  font-size: 26px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.bar {
  flex: 1;
  max-width: 420px;
  height: 12px;
  border-radius: 6px;
  background: var(--line);
  overflow: hidden;
}
.bar span {
  display: block;
  height: 100%;
  background: var(--energy-battery);
}
.none {
  font-weight: 600;
}
.alert {
  border-left: 4px solid var(--warn);
  padding-left: 8px;
}
.alert.warning {
  border-left-color: var(--bad);
}
.note {
  margin: 0 0 12px;
}
</style>

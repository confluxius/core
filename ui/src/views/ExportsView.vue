<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from "vue";
import { RouterLink } from "vue-router";
import type { ExportTarget } from "../api/types";
import { useDevices } from "../stores/devices";
import { exportError } from "../stores/exportErrors";
import { sends, statusOf, storedChoice } from "../stores/exportSelection";
import { exportDevices, useExports } from "../stores/exports";
import { useSession } from "../stores/session";
import { t } from "../text";

const exports = useExports();
const session = useSession();
const devices = useDevices();

onMounted(() => {
  devices.start();
  void exports.loadPlugins();
  exports.startPolling();
});
onBeforeUnmount(() => {
  exports.stopPolling();
  devices.stop();
});

const shownDevices = computed(() => exportDevices());

function amount(target: ExportTarget): string {
  const sending = shownDevices.value.filter((d) => sends(storedChoice(target.selection, d.uid))).length;
  return t("exports.devices", { sending, total: shownDevices.value.length });
}

const failure = computed(() => (exports.failure ? exportError(exports.failure).join(" ") : ""));
</script>

<template>
  <div class="exports">
    <div class="head">
      <div>
        <h1>{{ t("exports.title") }}</h1>
        <p class="lead">{{ t("exports.lead") }}</p>
      </div>
      <RouterLink v-if="!session.readOnly" class="btn primary" to="/exporte/neu" role="button" data-test="add-export">{{ t("exports.add") }}</RouterLink>
    </div>

    <p v-if="failure" class="note bad" role="alert" data-test="exports-failure">{{ failure }}</p>
    <p v-if="!exports.loaded && !failure" class="help">{{ t("exports.loading") }}</p>
    <p v-else-if="exports.loaded && exports.targets.length === 0" class="help" data-test="exports-empty">
      {{ t("exports.empty") }}
    </p>

    <fieldset v-if="exports.targets.length > 0" class="group">
      <legend>{{ t("exports.group") }} <span class="n">{{ exports.targets.length }}</span></legend>
    <ul class="list">
      <li v-for="target in exports.targets" :key="target.id" class="row" :data-test="`target-${target.id}`">
        <div class="name">
          <RouterLink :to="`/exporte/ziel/${encodeURIComponent(target.id)}`">{{ target.title || target.id }}</RouterLink>
          <span v-if="!target.editable" class="dim">{{ t("exports.from_yaml") }}</span>
          <span v-if="target.file_filter" class="dim">{{ t("exports.file_filter") }}</span>
        </div>
        <div class="dim">{{ exports.pluginName(target.plugin) }}</div>
        <div class="status">
          <span class="dot" :class="statusOf(target).tone" aria-hidden="true" />{{ t(statusOf(target).key) }}
        </div>
        <div class="amount">{{ amount(target) }}</div>
      </li>
    </ul>
    </fieldset>
  </div>
</template>

<style scoped>
.head {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  justify-content: space-between;
  align-items: flex-start;
}
.group {
  padding: 4px 0 0;
}
.list {
  list-style: none;
  padding: 0;
  margin: 0;
}
.row {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr) minmax(0, 1fr) auto;
  gap: 6px 14px;
  align-items: center;
  padding: 12px 14px;
}
.row + .row {
  border-top: 1px solid var(--line);
}
.name {
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow-wrap: anywhere;
}
.name a {
  font-weight: 600;
}
.dim {
  font-size: 12.5px;
  color: var(--fg-dim);
}
.status {
  display: flex;
  align-items: center;
  gap: 7px;
}
.dot {
  flex: none;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--ok);
}
.dot.warn {
  background: var(--warn);
}
.dot.bad {
  background: var(--bad);
}
.dot.idle {
  background: var(--fg-dim);
}
.amount {
  text-align: right;
}
@media (max-width: 640px) {
  .row {
    grid-template-columns: minmax(0, 1fr) auto;
  }
}
</style>

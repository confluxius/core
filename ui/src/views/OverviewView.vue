<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { copyText } from "../clipboard";
import { RouterLink } from "vue-router";
import { resultText, resultTone } from "../stores/automationText";
import { useAutomations } from "../stores/automations";
import { useDevices } from "../stores/devices";
import { statusOf } from "../stores/exportSelection";
import { useExports } from "../stores/exports";
import { useNotifications } from "../stores/notifications";
import { useSession } from "../stores/session";
import { useSystem } from "../stores/system";
import { language, t } from "../text";

const system = useSystem();
const devices = useDevices();
const exports = useExports();
const automations = useAutomations();
const notifications = useNotifications();
const session = useSession();

onMounted(() => {
  system.start();
  void system.loadUpdate();
  devices.start();
  void exports.loadPlugins();
  exports.startPolling();
  automations.start();
  notifications.start();
});
onBeforeUnmount(() => {
  system.stop();
  exports.stopPolling();
  devices.stop();
  automations.stop();
  notifications.stop();
});

/** Only what is known now: after a failed read nothing old is claimed. */
const watched = computed(() => (notifications.failed ? null : notifications.doc));
const outages = computed(() => watched.value?.outages.filter((outage) => outage.reported) ?? []);
const deliveryProblem = computed(() => watched.value?.delivery.problem ?? null);

function since(iso: string): string {
  const date = new Date(iso).toLocaleString(language.value, { dateStyle: "medium", timeStyle: "short" });
  return t("overview.outage_since", { date });
}

const number = (value: number, digits = 1) =>
  new Intl.NumberFormat(language.value, { maximumFractionDigits: digits }).format(value);

const UNITS = ["B", "kB", "MB", "GB", "TB"];
function bytes(value: number): string {
  let unit = 0;
  let shown = value;
  while (shown >= 1024 && unit < UNITS.length - 1) {
    shown /= 1024;
    unit += 1;
  }
  return `${number(shown)} ${UNITS[unit]}`;
}

function clock(mhz: number): string {
  return mhz >= 1000 ? `${number(mhz / 1000, 2)} GHz` : `${number(mhz, 0)} MHz`;
}

/** The clock time of a moment the platform wrote in the zone of the place ("2026-12-06T08:03+01:00"):
 * what stands there is shown, whatever zone this browser is in. */
function clockTime(moment: string | null): string | null {
  const found = moment === null ? null : /T(\d{2}:\d{2})/.exec(moment);
  return found === null ? null : t("overview.at", { time: found[1] ?? "" });
}

interface Tile {
  name: string;
  label: string;
  /** null: it cannot be read. */
  value: string | null;
  /** null: no bar. */
  percent: number | null;
}

function share(used: number | null, total: number | null): number | null {
  return used === null || total === null || total <= 0 ? null : Math.min(100, Math.round((used / total) * 100));
}

const tiles = computed<Tile[]>(() => {
  const r = system.reading;
  if (r === null) {
    return ["cpu", "clock", "memory", "swap", "disk", "database", "sunrise", "sunset"].map((name) => ({
      name,
      label: t(`overview.${name}`),
      value: null,
      percent: null,
    }));
  }
  const pair = (used: number | null, total: number | null) =>
    used === null || total === null ? null : t("overview.of", { used: bytes(used), total: bytes(total) });
  // limit 0: no size limit, then only the size is shown
  const databaseText = (used: number | null, limit: number | null): string | null => {
    if (used === null || limit === null) return null;
    return limit === 0 ? bytes(used) : pair(used, limit);
  };
  return [
    {
      name: "cpu",
      label: t("overview.cpu"),
      value: r.cpu_percent === null ? null : `${number(r.cpu_percent)} %`,
      percent: r.cpu_percent === null ? null : Math.min(100, Math.round(r.cpu_percent)),
    },
    {
      name: "clock",
      label: t("overview.clock"),
      value: r.cpu_freq_mhz === null ? null : clock(r.cpu_freq_mhz),
      percent: null,
    },
    {
      name: "memory",
      label: t("overview.memory"),
      value: pair(r.memory_used, r.memory_total),
      percent: share(r.memory_used, r.memory_total),
    },
    {
      name: "swap",
      label: t("overview.swap"),
      // 0 total: no swap set up, which is no failure
      value: r.swap_total === 0 ? t("overview.swap_none") : pair(r.swap_used, r.swap_total),
      percent: r.swap_total === 0 ? null : share(r.swap_used, r.swap_total),
    },
    {
      name: "disk",
      label: t("overview.disk"),
      value: pair(r.disk_used, r.disk_total),
      percent: share(r.disk_used, r.disk_total),
    },
    {
      name: "database",
      label: t("overview.database"),
      value: databaseText(r.database_used, r.database_limit),
      percent: r.database_limit === 0 ? null : share(r.database_used, r.database_limit),
    },
    {
      name: "sunrise",
      label: t("overview.sunrise"),
      value: clockTime(r.sunrise),
      percent: null,
    },
    {
      name: "sunset",
      label: t("overview.sunset"),
      value: clockTime(r.sunset),
      percent: null,
    },
  ];
});

/** What a tile says: the value, "unavailable" for one the system cannot give, and never an old
 * value while there is no answer. */
function shown(tile: Tile): string {
  if (!system.reachable) return t("overview.lost");
  if (system.reading === null) return "…";
  return tile.value ?? t("overview.unavailable");
}

function lastFired(value: string | null): string {
  return value === null ? t("automations.never") : new Date(value).toLocaleString(language.value);
}

/** The one quiet line when there is no newer release to announce; null: nothing to say (no
 * answer yet, or the notice stands there). "Current" only after a check that found a release. */
const updateStatus = computed<string | null>(() => {
  const update = system.update;
  if (update === null || update.newer) return null;
  if (!update.enabled) return t("overview.update_off");
  if (update.latest === null || update.checked_at === null) return t("overview.update_unchecked");
  const time = new Intl.DateTimeFormat(language.value, { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" });
  return t("overview.update_current", { version: update.current, time: time.format(new Date(update.checked_at)) });
});

/** In the container the image is replaced; the platform never changes itself there. */
const inContainer = computed(() => session.start?.install_kind === "container");
const updateCommand = computed(() =>
  inContainer.value ? "docker compose pull && docker compose up -d" : "sudo confluxius-update",
);
const copied = ref<"" | "yes" | "no">("");
async function copyCommand(): Promise<void> {
  copied.value = (await copyText(updateCommand.value)) ? "yes" : "no";
}

const deviceRows = computed(() => devices.groups.flatMap((g) => g.devices));
const DOT = { ok: "ok", problem: "bad", unknown: "warn" } as const;
</script>

<template>
  <div class="overview">
    <div class="head">
      <div>
        <h1>{{ t("overview.title") }}</h1>
        <p class="lead">{{ t("overview.lead") }}</p>
      </div>
    </div>

    <ul v-if="outages.length" class="note bad outages" role="status" :aria-label="t('overview.outages')" data-test="outages">
      <li v-for="outage in outages" :key="outage.id">
        <RouterLink to="/geraete">{{ t("overview.outage", { name: outage.name }) }}</RouterLink>
        {{ since(outage.since) }}
      </li>
    </ul>
    <p v-if="deliveryProblem" class="note warn" role="status" data-test="delivery-problem">
      {{ t("notifications.problem", { reason: t(`error.${deliveryProblem}`) }) }}
      <RouterLink to="/benachrichtigungen">{{ t("overview.to_notifications") }}</RouterLink>
    </p>

    <div v-if="system.update?.newer && system.update.latest !== null" class="note update" role="status" data-test="update-notice">
      <span>{{ t(inContainer ? "overview.update_available_container" : "overview.update_available", { version: system.update.latest }) }}</span>
      <code data-test="update-command">{{ updateCommand }}</code>
      <button class="btn small" type="button" data-test="update-copy" @click="copyCommand()">{{ t("overview.update_copy") }}</button>
      <span v-if="copied === 'yes'" data-test="update-copied">{{ t("overview.update_copied") }}</span>
      <span v-if="copied === 'no'" role="alert" data-test="update-copy-failed">{{ t("overview.update_copy_failed") }}</span>
      <span v-if="inContainer" class="hint" data-test="update-container-hint">{{ t("overview.update_container_hint") }}</span>
    </div>

    <p v-if="updateStatus !== null" class="update-status" data-test="update-status">{{ updateStatus }}</p>

    <div class="tiles">
      <div v-for="tile in tiles" :key="tile.name" class="tile" :data-test="`tile-${tile.name}`">
        <div class="label">{{ tile.label }}</div>
        <div class="value">{{ shown(tile) }}</div>
        <div
          v-if="system.reachable && tile.percent !== null"
          class="bar"
          role="progressbar"
          :aria-valuenow="tile.percent"
          aria-valuemin="0"
          aria-valuemax="100"
          :aria-label="tile.label"
        >
          <span :class="{ high: tile.percent >= 90 }" :style="{ width: `${tile.percent}%` }" />
        </div>
      </div>
    </div>

    <fieldset class="group">
      <legend>{{ t("overview.devices") }} <span class="n">{{ deviceRows.length }}</span></legend>
      <p v-if="devices.loaded && deviceRows.length === 0" class="help empty" data-test="overview-devices-empty">{{ t("overview.devices_empty") }}</p>
      <ul v-else class="list">
        <li v-for="device in deviceRows" :key="device.uid" class="row" :data-test="`overview-device-${device.uid}`">
          <div class="name">
            <RouterLink to="/geraete">{{ device.name }}</RouterLink>
            <span v-if="device.detail" class="dim">{{ device.detail }}</span>
          </div>
          <div class="status">
            <span class="dot" :class="DOT[device.status]" aria-hidden="true" />{{ t(device.stateKey) }}
          </div>
        </li>
      </ul>
    </fieldset>

    <fieldset class="group">
      <legend>{{ t("overview.exports") }} <span class="n">{{ exports.targets.length }}</span></legend>
      <p v-if="exports.loaded && exports.targets.length === 0" class="help empty" data-test="overview-exports-empty">{{ t("overview.exports_empty") }}</p>
      <ul v-else class="list">
        <li v-for="target in exports.targets" :key="target.id" class="row" :data-test="`overview-export-${target.id}`">
          <div class="name">
            <RouterLink :to="`/exporte/ziel/${encodeURIComponent(target.id)}`">{{ target.title || target.id }}</RouterLink>
            <span class="dim">{{ exports.pluginName(target.plugin) }}</span>
          </div>
          <div class="status">
            <span class="dot" :class="statusOf(target).tone" aria-hidden="true" />{{ t(statusOf(target).key) }}
          </div>
        </li>
      </ul>
    </fieldset>

    <fieldset class="group">
      <legend>{{ t("overview.automations") }} <span class="n">{{ automations.items.length }}</span></legend>
      <p v-if="automations.loaded && automations.items.length === 0" class="help empty" data-test="overview-automations-empty">{{ t("overview.automations_empty") }}</p>
      <ul v-else class="list">
        <li
          v-for="item in automations.items"
          :key="item.rule.id"
          class="row"
          :data-test="`overview-automation-${item.rule.id}`"
        >
          <div class="name">
            <RouterLink to="/automationen">{{ item.rule.name }}</RouterLink>
            <span class="dim">{{ t("automations.last") }}: {{ lastFired(item.status?.last_fired ?? null) }}</span>
          </div>
          <div class="status">
            <template v-if="item.rule.enabled === false">
              <span class="dot idle" aria-hidden="true" />{{ t("automations.off") }}
            </template>
            <template v-else>
              <span class="dot" :class="resultTone(item.status?.result ?? null)" aria-hidden="true" />{{
                resultText(item.status?.result ?? null)
              }}
            </template>
          </div>
        </li>
      </ul>
    </fieldset>
  </div>
</template>

<style scoped>
.lead {
  max-width: none;
}
.update {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}
.outages {
  list-style: none;
}
.update-status {
  margin: 8px 0 0;
  font-size: 12.5px;
  color: var(--fg-dim);
}
.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 12px;
  margin: 16px 0 20px;
}
.tile {
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px 14px;
}
.label {
  font-size: 12.5px;
  color: var(--fg-dim);
}
.value {
  margin-top: 4px;
  font-family: var(--font-data);
  font-size: 18px;
  overflow-wrap: anywhere;
}
.bar {
  margin-top: 10px;
  height: 6px;
  border-radius: 3px;
  background: var(--line);
  overflow: hidden;
}
.bar span {
  display: block;
  height: 100%;
  background: var(--ok);
}
.bar span.high {
  background: var(--warn);
}
.group {
  padding: 4px 0 0;
  margin-bottom: 16px;
}
.list {
  list-style: none;
  padding: 0;
  margin: 0;
}
.row {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: 6px 14px;
  align-items: center;
  padding: 10px 14px;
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
.help {
  padding: 8px 14px;
  margin: 0;
}
</style>

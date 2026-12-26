<script setup lang="ts">
import { computed, nextTick, ref } from "vue";
import { groupTitle, useDevices } from "../stores/devices";
import { useMaster } from "../stores/master";
import { t } from "../text";
import BusySpinner from "./BusySpinner.vue";

const emit = defineEmits<{ close: [] }>();

const devices = useDevices();
const master = useMaster();

/** The kinds in the order chosen here; null: the order of the platform, nothing is stored. */
const chosen = ref<string[] | null>(devices.groupOrder.length ? kinds(devices.groups) : null);
const busy = ref(false);
const problem = ref("");
const list = ref<HTMLElement | null>(null);

function kinds(groups: { plugin: string }[]): string[] {
  return groups.map((g) => g.plugin).filter(Boolean); // devices without a kind stay at the end
}

/** What is shown: a kind that appeared or went while the box is open does so here too. */
const shown = computed(() => {
  const present = kinds(devices.unorderedGroups);
  const picked = (chosen.value ?? []).filter((plugin) => present.includes(plugin));
  return [...picked, ...present.filter((plugin) => !picked.includes(plugin))];
});

async function move(plugin: string, by: -1 | 1): Promise<void> {
  const order = [...shown.value];
  const at = order.indexOf(plugin);
  const to = at + by;
  if (at < 0 || to < 0 || to >= order.length) return;
  order.splice(at, 1);
  order.splice(to, 0, plugin);
  chosen.value = order;
  await nextTick();
  // the row moved: its button keeps the focus; at the end of the list the other one takes it
  const row = list.value?.querySelector(`[data-kind="${plugin}"]`);
  const wanted = by < 0 ? ".up" : ".down";
  const button = row?.querySelector<HTMLButtonElement>(`${wanted}:not(:disabled)`);
  (button ?? row?.querySelector<HTMLButtonElement>("button:not(:disabled)"))?.focus();
}

async function store(): Promise<string> {
  await master.load(); // the revision the change is based on
  if (master.doc?.sections.device_order.editable !== true) return t("devices.order.yaml");
  const order = chosen.value === null ? [] : shown.value;
  const outcome = await master.save({ device_order: order });
  if (outcome.ok) {
    devices.groupOrder = order;
    return "";
  }
  if (outcome.kind === "yaml") return t("devices.order.yaml");
  return t(outcome.kind === "stale" ? "devices.order.stale" : "devices.order.failed");
}

async function save(): Promise<void> {
  busy.value = true;
  problem.value = "";
  try {
    problem.value = await store();
  } catch {
    problem.value = t("devices.order.failed");
  } finally {
    busy.value = false;
  }
  if (!problem.value) emit("close");
}
</script>

<template>
  <section class="group-order" aria-labelledby="group-order-title" data-test="group-order" @keydown.esc="emit('close')">
    <h2 id="group-order-title">{{ t("devices.order.title") }}</h2>
    <p class="help">{{ t("devices.order.lead") }}</p>
    <ol ref="list">
      <li v-for="(plugin, at) in shown" :key="plugin" :data-kind="plugin">
        <span class="title">{{ groupTitle(plugin) }}</span>
        <button
          class="btn arrow up"
          type="button"
          :disabled="busy || at === 0"
          :aria-label="t('devices.order.up', { name: groupTitle(plugin) })"
          @click="move(plugin, -1)"
        >
          <span aria-hidden="true">↑</span>
        </button>
        <button
          class="btn arrow down"
          type="button"
          :disabled="busy || at === shown.length - 1"
          :aria-label="t('devices.order.down', { name: groupTitle(plugin) })"
          @click="move(plugin, 1)"
        >
          <span aria-hidden="true">↓</span>
        </button>
      </li>
    </ol>
    <p v-if="problem" class="note bad" role="alert" data-test="order-problem">{{ problem }}</p>
    <div class="btn-row">
      <button class="btn primary" type="button" :disabled="busy" data-test="order-save" @click="save">
        <BusySpinner v-if="busy" small />{{ t("devices.order.save") }}
      </button>
      <button class="btn" type="button" :disabled="busy" data-test="order-cancel" @click="emit('close')">{{ t("devices.order.cancel") }}</button>
      <button class="btn" type="button" :disabled="busy || chosen === null" data-test="order-reset" @click="chosen = null">{{ t("devices.order.reset") }}</button>
    </div>
  </section>
</template>

<style scoped>
.group-order {
  border: 1px solid var(--line);
  background: var(--surface-2);
  border-radius: 8px;
  padding: 14px 16px;
  margin-bottom: 18px;
}
h2 {
  font-size: 16px;
  margin: 0 0 4px;
}
ol {
  list-style: none;
  margin: 12px 0;
  padding: 0;
  max-width: 28rem;
}
li {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 0;
  border-top: 1px solid var(--line);
}
li:first-child {
  border-top: 0;
}
.title {
  flex: 1;
  min-width: 0;
}
.arrow {
  min-width: 2.75rem;
}
</style>

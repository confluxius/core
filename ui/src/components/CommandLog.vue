<script setup lang="ts">
import { onBeforeUnmount, onMounted, reactive, ref } from "vue";
import type { CommandStep } from "../api/types";
import { useFollowList } from "../followList";
import { useCommandLog } from "../stores/commandLog";
import { reasonText, stateText } from "../stores/commandState";
import { t } from "../text";

const log = useCommandLog();
const opened = reactive<Record<number, boolean>>({});
const steps = reactive<Record<number, CommandStep[] | "failed">>({});
const list = ref<HTMLElement | null>(null);
const { pending, onScroll, jump } = useFollowList(list, () => log.rows.map((row) => row.id));

onMounted(() => log.start());
onBeforeUnmount(() => log.stop());

async function toggle(id: number): Promise<void> {
  opened[id] = !opened[id];
  if (opened[id] && steps[id] === undefined) {
    try {
      steps[id] = await log.steps(id);
    } catch {
      steps[id] = "failed";
    }
  }
}

function stepsOf(id: number): CommandStep[] {
  const found = steps[id];
  return Array.isArray(found) ? found : [];
}

function clock(iso: string): string {
  const date = new Date(iso.replace(/(\.\d{3})\d+/, "$1"));
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleTimeString();
}
</script>

<template>
  <div class="commands">
    <p v-if="log.failed" class="lost" role="status" data-test="command-failed">{{ t("commandlog.failed") }}</p>
    <fieldset class="group">
    <legend>{{ t("logs.group.commands") }}</legend>
    <div class="frame">
    <!-- the scrolling box is the panel of the tab Befehle: it takes the focus, so the keys scroll it -->
    <div
      ref="list"
      class="entries"
      role="tabpanel"
      :aria-label="t('logs.group.commands')"
      data-test="command-list"
      tabindex="0"
      @scroll="onScroll"
    >
    <ol class="items">
      <li v-for="row in log.rows" :key="row.id" class="row" data-test="command-row">
        <span class="time">{{ row.time }}</span>
        <span class="who">{{ row.device }} – {{ row.output }}</span>
        <span class="what">{{ row.action }}</span>
        <span class="result">{{ row.result }}</span>
        <span v-if="row.reason" class="reason">{{ row.reason }}</span>
        <span class="origin">{{ row.origin }}</span>
        <button
          class="more"
          type="button"
          :aria-expanded="opened[row.id] === true"
          :data-test="`command-steps-${row.id}`"
          @click="toggle(row.id)"
        >
          {{ opened[row.id] ? t("commandlog.steps.hide") : t("commandlog.steps.show") }}
        </button>
        <ul v-if="opened[row.id]" class="steps">
          <li v-if="steps[row.id] === 'failed'">{{ t("commandlog.steps.failed") }}</li>
          <li v-for="(step, index) in stepsOf(row.id)" :key="index" data-test="command-step">
            {{ clock(step.at) }} · {{ stateText(step.state) }}<template v-if="step.reason"> · {{ reasonText(step.reason) }}</template>
          </li>
        </ul>
      </li>
      <li v-if="log.loaded && log.rows.length === 0" class="empty" data-test="command-empty">{{ t("commandlog.empty") }}</li>
    </ol>
    </div>
    <button v-if="pending > 0" class="btn primary jump" type="button" data-test="command-new" @click="jump">
      {{ t("logs.new", { count: pending }) }}
    </button>
    </div>
    </fieldset>
  </div>
</template>

<style scoped>
.lost {
  color: var(--warn);
  font-size: 13px;
  margin: 0 0 8px;
}
.frame {
  position: relative;
}
.jump {
  position: absolute;
  right: 18px;
  bottom: 12px;
}
.items {
  list-style: none;
  margin: 0;
  padding: 0;
}
.entries {
  margin: 0;
  padding: 4px 0;
  height: calc(100vh - 360px);
  min-height: 240px;
  overflow: auto;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 8px;
  font: 12.5px/1.45 var(--font-data);
}
.row {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  padding: 3px 10px;
  align-items: baseline;
}
.row:hover {
  background: var(--rail-hi);
}
.time,
.origin {
  color: var(--fg-dim);
  white-space: nowrap;
}
.who {
  font-weight: 600;
  overflow-wrap: anywhere;
}
.reason {
  color: var(--warn);
  overflow-wrap: anywhere;
}
.more {
  font: inherit;
  font-size: 11.5px;
  background: none;
  border: 0;
  color: var(--accent);
  cursor: pointer;
  padding: 0;
}
.steps {
  flex-basis: 100%;
  margin: 2px 0 6px;
  padding: 6px 10px 6px 24px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 6px;
}
.empty {
  padding: 16px;
  color: var(--fg-dim);
  font-family: var(--font-ui);
}
</style>

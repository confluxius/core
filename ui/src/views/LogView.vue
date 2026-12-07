<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import type { LogLevel } from "../api/types";
import CommandLog from "../components/CommandLog.vue";
import { useLogs } from "../stores/logs";
import { t } from "../text";

const LEVELS: LogLevel[] = ["DEBUG", "INFO", "WARNING", "ERROR"];

const logs = useLogs();
const route = useRoute();
const router = useRouter();
/** The tab is kept in the address: `?tab=befehle` opens the commands, anything else the messages. */
const tab = computed<"messages" | "commands">(() => (route.query.tab === "befehle" ? "commands" : "messages"));

function pick(next: "messages" | "commands"): void {
  const query = { ...route.query };
  if (next === "commands") query.tab = "befehle";
  else delete query.tab;
  void router.replace({ query });
}
const list = ref<HTMLElement | null>(null);
const follow = ref(true);
const seenSeq = ref(0);
const opened = reactive<Record<number, boolean>>({});

const pending = computed(() =>
  follow.value ? 0 : logs.visible.filter((e) => e.seq > seenSeq.value).length,
);

function lastSeq(): number {
  const shown = logs.visible;
  return shown.length > 0 ? shown[shown.length - 1].seq : seenSeq.value;
}

function scrollDown(): void {
  if (list.value) list.value.scrollTop = list.value.scrollHeight;
  void nextTick(() => {
    if (list.value) list.value.scrollTop = list.value.scrollHeight;
  });
}

function onScroll(): void {
  const el = list.value;
  if (!el) return;
  if (el.scrollTop + el.clientHeight >= el.scrollHeight - 8) {
    follow.value = true;
    seenSeq.value = lastSeq();
  } else {
    follow.value = false;
  }
}

function jump(): void {
  follow.value = true;
  seenSeq.value = lastSeq();
  scrollDown();
}

// the list was replaced (level change, restart of the platform): start over at the end
watch(
  () => logs.epoch,
  () => {
    follow.value = true;
    seenSeq.value = lastSeq();
    scrollDown();
  },
  { flush: "post" },
);

watch(
  () => logs.visible,
  () => {
    if (!follow.value) return;
    seenSeq.value = lastSeq();
    scrollDown();
  },
  { flush: "post" },
);

function clock(iso: string): string {
  const date = new Date(iso.replace(/(\.\d{3})\d+/, "$1"));
  if (Number.isNaN(date.getTime())) return iso;
  const two = (n: number) => String(n).padStart(2, "0");
  const ms = String(date.getMilliseconds()).padStart(3, "0");
  return `${two(date.getHours())}:${two(date.getMinutes())}:${two(date.getSeconds())}.${ms}`;
}

function changeLevel(event: Event): void {
  void logs.setLevel((event.target as HTMLSelectElement).value as LogLevel);
}

onMounted(() => {
  const q = route.query.q;
  if (typeof q === "string") logs.query = q;
});
// the messages are followed only while their tab is open
watch(tab, (shown) => (shown === "messages" ? logs.start() : logs.stop()), { immediate: true });
onBeforeUnmount(() => logs.stop());
</script>

<template>
  <div class="log">
    <h1>{{ t("logs.title") }}</h1>
    <div class="seg tabs" role="tablist" :aria-label="t('logs.title')">
      <button
        type="button"
        role="tab"
        data-test="tab-messages"
        :aria-selected="tab === 'messages' ? 'true' : 'false'"
        :aria-pressed="tab === 'messages' ? 'true' : 'false'"
        @click="pick('messages')"
      >
        {{ t("logs.tab.messages") }}
      </button>
      <button
        type="button"
        role="tab"
        data-test="tab-commands"
        :aria-selected="tab === 'commands' ? 'true' : 'false'"
        :aria-pressed="tab === 'commands' ? 'true' : 'false'"
        @click="pick('commands')"
      >
        {{ t("logs.tab.commands") }}
      </button>
    </div>
    <template v-if="tab === 'messages'">
    <p class="help" data-test="log-hint">{{ t("logs.hint") }}</p>
    <div class="bar">
      <label class="ctl">
        <span>{{ t("logs.level") }}</span>
        <select :value="logs.level" data-test="log-level" @change="changeLevel">
          <option v-for="level in LEVELS" :key="level" :value="level">{{ t(`logs.level.${level}`) }}</option>
        </select>
      </label>
      <label class="ctl grow">
        <span>{{ t("logs.search") }}</span>
        <input
          v-model="logs.query"
          type="search"
          autocomplete="off"
          data-test="log-search"
          :placeholder="t('logs.search.placeholder')"
        />
      </label>
      <button class="btn" type="button" data-test="log-live" :aria-pressed="logs.live" @click="logs.setLive(!logs.live)">
        {{ logs.live ? t("logs.pause") : t("logs.resume") }}
      </button>
    </div>
    <p v-if="logs.lost" class="lost" role="status" data-test="log-lost">{{ t("logs.lost") }}</p>
    <fieldset class="group">
      <legend>{{ t("logs.group.messages") }}</legend>
    <div class="frame">
      <ol ref="list" class="entries" data-test="log-list" tabindex="0" @scroll="onScroll">
        <li v-for="entry in logs.visible" :key="entry.seq" class="row" :class="entry.level.toLowerCase()" data-test="log-row">
          <span class="time">{{ clock(entry.time) }}</span>
          <span class="level">{{ entry.level }}</span>
          <span class="logger">{{ entry.logger }}</span>
          <span class="message">{{ entry.message }}</span>
          <template v-if="entry.exception">
            <button
              class="more"
              type="button"
              data-test="log-exception-toggle"
              :aria-expanded="opened[entry.seq] === true"
              @click="opened[entry.seq] = !opened[entry.seq]"
            >
              {{ opened[entry.seq] ? t("logs.exception.hide") : t("logs.exception.show") }}
            </button>
            <pre v-if="opened[entry.seq]" class="stack" data-test="log-exception">{{ entry.exception }}</pre>
          </template>
        </li>
        <li v-if="logs.loaded && logs.visible.length === 0" class="empty" data-test="log-empty">{{ t("logs.empty") }}</li>
      </ol>
      <button v-if="pending > 0" class="btn primary jump" type="button" data-test="log-new" @click="jump">
        {{ t("logs.new", { count: pending }) }}
      </button>
    </div>
    </fieldset>
    </template>
    <CommandLog v-else />
  </div>
</template>

<style scoped>
.tabs {
  margin: 8px 0 4px;
}
.bar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: flex-end;
  margin: 12px 0;
}
.ctl {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12.5px;
  color: var(--fg-dim);
}
.ctl.grow {
  flex: 1 1 14rem;
  min-width: 0;
}
.lost {
  color: var(--warn);
  font-size: 13px;
  margin: 0 0 8px;
}
.frame {
  position: relative;
}
.entries {
  list-style: none;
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
  padding: 2px 10px;
  align-items: baseline;
}
.row:hover {
  background: var(--rail-hi);
}
.time,
.level,
.logger {
  color: var(--fg-dim);
  white-space: nowrap;
}
.level {
  min-width: 7ch;
  font-weight: 700;
}
.row.warning .level {
  color: var(--warn);
}
.row.error .level,
.row.error .message {
  color: var(--bad);
}
.message {
  flex: 1 1 20rem;
  min-width: 0;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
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
.stack {
  flex-basis: 100%;
  margin: 2px 0 6px;
  padding: 8px 10px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 6px;
  overflow: auto;
  white-space: pre;
}
.empty {
  padding: 16px;
  color: var(--fg-dim);
  font-family: var(--font-ui);
}
.jump {
  position: absolute;
  right: 18px;
  bottom: 12px;
}
</style>

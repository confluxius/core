<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, useTemplateRef, watch } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { HELP_PANEL_ID } from "../help/ids";
import { topicOfRoute } from "../help/topics";
import { useHealth } from "../stores/health";
import { useHelp } from "../stores/help";
import { useSession } from "../stores/session";
import { useSystem } from "../stores/system";
import { t } from "../text";
import HelpPanel from "./HelpPanel.vue";
import NavIcon from "./NavIcon.vue";
import RestartBar from "./RestartBar.vue";
import ThemeSwitch from "./ThemeSwitch.vue";

const session = useSession();
const health = useHealth();
const system = useSystem();
const router = useRouter();
const route = useRoute();
const help = useHelp();
const helpButton = useTemplateRef<HTMLButtonElement>("helpButton");

/** The section of the view itself (a wizard step), else the one of the page. */
function topicOfPage() {
  return help.context ?? topicOfRoute(route.name) ?? null;
}

function toggleHelp(): void {
  if (help.topic !== null) {
    help.close();
    return;
  }
  const topic = topicOfPage();
  if (topic) help.open(topic);
}

/** An open panel follows the page: the help of the new route (never a context), or closed when it has none. */
watch(
  () => route.name,
  () => {
    if (help.topic === null) return;
    /* not the context: the view that set it may be leaving and clears it only afterwards */
    const topic = topicOfRoute(route.name);
    if (topic) help.open(topic);
    else help.close();
  },
);

/** Closing gives the focus back to the button, but only when it was in the panel (not when the person is elsewhere on the page). */
watch(
  () => help.topic,
  async (now, before) => {
    if (now !== null || before === null) return;
    const inside = document.getElementById(HELP_PANEL_ID)?.contains(document.activeElement) ?? false;
    if (!inside) return;
    await nextTick();
    helpButton.value?.focus();
  },
);

/** The main entries, then the system ones; the log stays at the end. */
const first = [
  { icon: "overview", route: "/uebersicht", label: "nav.overview" },
  { icon: "energy", route: "/auswertung", label: "nav.energy" },
  { icon: "devices", route: "/geraete", label: "nav.devices" },
  { icon: "exports", route: "/exporte", label: "nav.exports" },
  { icon: "automations", route: "/automationen", label: "nav.automations" },
  { icon: "notifications", route: "/benachrichtigungen", label: "nav.notifications" },
];
const master = { icon: "master", route: "/stammdaten", label: "nav.master" };
const account = { icon: "users", route: "/konto", label: "nav.account" };
const logs = { icon: "logs", route: "/protokoll", label: "nav.logs" };
const backup = { icon: "backup", route: "/sicherung", label: "nav.backup" };

const state = computed(() => {
  if (!health.connected) return { key: "health.lost", tone: "bad" };
  switch (health.status) {
    case "ok":
      return { key: "health.ok", tone: "ok" };
    case "degraded":
      return { key: "health.degraded", tone: "warn" };
    case "diagnose":
      return { key: "health.diagnose", tone: "warn" };
    case "starting":
      return { key: "health.starting", tone: "warn" };
    default:
      return { key: "health.unknown", tone: "warn" };
  }
});

watch(
  () => session.token,
  (token) => {
    if (token === null) void router.push({ name: "login" });
  },
);

watch(
  () => route?.path,
  () => health.refresh(),
);

onMounted(() => {
  health.start();
  void system.loadUpdate();
});
onBeforeUnmount(() => health.stop());

async function logout(): Promise<void> {
  await session.logout();
  help.close();
  help.setContext(null);
  await router.push({ name: "login" });
}
</script>

<template>
  <div class="shell">
    <nav class="rail" :aria-label="t('nav.label')">
      <div class="brand">
        <svg class="mark" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
          <path d="M3 7h9a4 4 0 0 1 4 4v1M3 17h9a4 4 0 0 0 4-4v-1M16 12h5" />
        </svg>
        <span class="word">confluxius<span v-if="system.update !== null" class="ver" data-test="running-version">{{ t("nav.version", { version: system.update.current }) }}</span></span>
      </div>
      <RouterLink v-for="item in first" :key="item.route" :to="item.route" class="item" :title="t(item.label)">
        <NavIcon :name="item.icon" /><span class="text">{{ t(item.label) }}</span>
      </RouterLink>
      <div class="group">{{ t("nav.system") }}</div>
      <RouterLink :to="master.route" class="item" :title="t(master.label)">
        <NavIcon :name="master.icon" /><span class="text">{{ t(master.label) }}</span>
      </RouterLink>
      <RouterLink :to="account.route" class="item" :title="t(account.label)">
        <NavIcon :name="account.icon" /><span class="text">{{ t(account.label) }}</span>
      </RouterLink>
      <RouterLink :to="backup.route" class="item" :title="t(backup.label)">
        <NavIcon :name="backup.icon" /><span class="text">{{ t(backup.label) }}</span>
      </RouterLink>
      <RouterLink :to="logs.route" class="item" :title="t(logs.label)">
        <NavIcon :name="logs.icon" /><span class="text">{{ t(logs.label) }}</span>
      </RouterLink>
    </nav>
    <div class="main">
      <header class="top">
        <span class="pill" data-test="health" role="status">
          <span class="dot" :class="state.tone" aria-hidden="true" />{{ t(state.key) }}
        </span>
        <div class="who">
          <button
            ref="helpButton"
            class="btn small"
            type="button"
            data-test="help-button"
            :aria-expanded="help.topic !== null"
            :disabled="help.topic === null && topicOfPage() === null"
            @click="toggleHelp"
          >
            ? {{ t("help.button") }}
          </button>
          <ThemeSwitch />
          <button class="btn small" type="button" data-test="logout" @click="logout">{{ t("nav.logout") }}</button>
        </div>
      </header>
      <RestartBar />
      <div class="body">
        <main class="page" :class="{ wide: route.meta.wide }"><slot /></main>
        <HelpPanel />
      </div>
    </div>
  </div>
</template>

<style scoped>
.shell {
  display: grid;
  grid-template-columns: 220px minmax(0, 1fr);
  min-height: 100vh;
}
.rail {
  background: var(--rail);
  color: var(--rail-fg);
  display: flex;
  flex-direction: column;
  padding: 18px 12px;
  gap: 4px;
  padding-top: max(18px, env(safe-area-inset-top, 0px));
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 2px 8px 18px;
  font-weight: 700;
  letter-spacing: 0.02em;
  font-size: 17px;
}
.ver {
  margin-left: 6px;
  font-size: 11px;
  font-weight: 500;
  letter-spacing: 0;
  opacity: 0.65;
}
.mark {
  width: 22px;
  height: 22px;
  color: var(--accent);
}
.item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  border-radius: 7px;
  color: var(--rail-fg);
  text-decoration: none;
  font-size: 14px;
}
.item.router-link-active,
.item[aria-current="page"] {
  background: var(--rail-hi);
  box-shadow: inset 3px 0 0 var(--accent);
  font-weight: 600;
}
.group {
  margin: 14px 10px 4px;
  font-size: 11px;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  color: var(--rail-dim);
}
.main {
  --restart-bar-height: 62px;
  display: flex;
  flex-direction: column;
  min-width: 0;
  background: var(--surface);
}
.top {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  padding: 12px 24px;
  padding-top: max(12px, env(safe-area-inset-top, 0px));
  border-bottom: 1px solid var(--line);
  background: var(--surface-2);
}
.who {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font: 12.5px var(--font-data);
  padding: 4px 10px;
  border: 1px solid var(--line);
  border-radius: 999px;
}
.dot {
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
.body {
  display: flex;
  align-items: flex-start;
  min-width: 0;
}
/* the help beside the page stays below the bar for a waiting restart, which sticks to the top */
@media (min-width: 901px) {
  .main:has([data-test="restart-bar"]) :deep(.help-panel) {
    top: var(--restart-bar-height);
    max-height: calc(100vh - var(--restart-bar-height));
  }
}
.body > .page {
  flex: 1 1 0;
  min-width: 0;
}
.page {
  padding: 28px 24px 36px;
  width: 100%;
  max-width: 1000px;
}
/* a page with many tiles (the choice of the device type) may use more of a wide screen */
.page.wide {
  max-width: 1500px;
}

/* tablet: the rail shrinks to its icons */
@media (max-width: 1024px) {
  .shell {
    grid-template-columns: 64px minmax(0, 1fr);
  }
  .rail {
    padding-inline: 8px;
    align-items: center;
  }
  .text,
  .word,
  .group {
    display: none;
  }
  .brand {
    padding-inline: 0;
  }
  .item {
    padding: 10px;
  }
}

/* phone: the rail becomes a bar on top */
@media (max-width: 760px) {
  .shell {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr);
  }
  .rail {
    flex-direction: row;
    flex-wrap: nowrap;
    overflow-x: auto;
    padding: 8px;
    padding-top: max(8px, env(safe-area-inset-top, 0px));
    gap: 2px;
    align-items: center;
  }
  .brand {
    display: none;
  }
  .text {
    display: inline;
  }
  .item {
    flex: none;
    padding: 8px 10px;
    font-size: 13px;
  }
  .top {
    padding: 10px 16px;
  }
  .page {
    padding: 20px 16px 28px;
  }
}
</style>

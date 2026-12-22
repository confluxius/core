<script setup lang="ts">
import { useHealth } from "../stores/health";
import { useSession } from "../stores/session";
import { t } from "../text";
import RestartButton from "./RestartButton.vue";

const health = useHealth();
const session = useSession();
</script>

<template>
  <div v-if="health.restartRequired || health.restarting" class="bar" role="status" data-test="restart-bar">
    <span class="what">
      <svg class="sign" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M12 3.5 22 20.5H2ZM12 10v5M12 17.8v.1" />
      </svg>
      <strong>{{ t("restart.bar") }}</strong>
    </span>
    <RestartButton v-if="!session.readOnly" bar />
  </div>
</template>

<style scoped>
/* it stays in view while the page scrolls: a change is often saved further down */
.bar {
  position: sticky;
  top: 0;
  z-index: 10;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 16px;
  min-height: var(--restart-bar-height);
  padding: 10px 24px;
  border-bottom: 2px solid var(--accent);
  border-left: 6px solid var(--accent);
  background: var(--accent-soft);
}
.what {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 15px;
}
.sign {
  flex: none;
  width: 22px;
  height: 22px;
  color: var(--accent);
}
.bar :deep(.restart) {
  margin-top: 0;
}
@media (max-width: 760px) {
  .bar {
    padding-inline: 16px;
  }
}
</style>

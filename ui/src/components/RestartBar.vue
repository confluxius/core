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
    <span>{{ t("restart.bar") }}</span>
    <RestartButton v-if="!session.readOnly" bar />
  </div>
</template>

<style scoped>
.bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 16px;
  padding: 10px 24px;
  border-bottom: 1px solid var(--line);
  border-left: 3px solid var(--warn);
  background: var(--surface-2);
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

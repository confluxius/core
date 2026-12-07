<script setup lang="ts">
import type { Finding } from "../../api/types";

/** Findings of the platform, in its language: errors stop saving, hints do not. */
defineProps<{ findings: Finding[] }>();
</script>

<template>
  <ul class="findings">
    <li v-for="(finding, index) in findings" :key="index" :class="finding.severity" role="alert">
      {{ finding.message }}
      <span v-if="finding.hint" class="advice">{{ finding.hint }}</span>
    </li>
  </ul>
</template>

<style scoped>
.findings {
  margin: 0;
  padding: 0;
  list-style: none;
  font-size: 12.5px;
  overflow-wrap: anywhere;
}
.error {
  color: var(--bad);
}
.hint {
  color: var(--warn);
}
.advice {
  display: block;
  color: var(--fg-dim);
}
</style>

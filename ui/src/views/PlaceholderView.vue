<script setup lang="ts">
import { t } from "../text";
</script>

<template>
  <main class="placeholder">
    <h1>{{ t("app.name") }}</h1>
  </main>
</template>

<style scoped>
.placeholder {
  padding: 24px max(16px, env(safe-area-inset-left, 0px));
}
</style>

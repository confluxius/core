<script setup lang="ts">
/** A box at the end of the energy page that opens to show more. */
defineProps<{ title: string; open?: boolean }>();
</script>

<template>
  <details class="fold" :open="open">
    <summary>{{ title }}</summary>
    <div class="content"><slot /></div>
  </details>
</template>

<style scoped>
.fold {
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: 8px;
  margin: 0 0 12px;
}
summary {
  cursor: pointer;
  font-weight: 600;
  padding: 12px 14px;
}
.content {
  padding: 0 14px 12px;
}
</style>

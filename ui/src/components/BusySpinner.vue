<script setup lang="ts">
withDefaults(defineProps<{ small?: boolean }>(), { small: false });
</script>

<template>
  <span class="spinner" :class="{ small }" aria-hidden="true" data-test="spinner"></span>
</template>

<style scoped>
.spinner {
  display: inline-block;
  flex: none;
  width: 22px;
  height: 22px;
  border: 3px solid var(--line);
  border-top-color: var(--accent, currentColor);
  border-radius: 50%;
  vertical-align: middle;
  animation: spin 0.9s linear infinite;
}
.spinner.small {
  width: 14px;
  height: 14px;
  border-width: 2px;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .spinner {
    animation-duration: 3s;
  }
}
</style>

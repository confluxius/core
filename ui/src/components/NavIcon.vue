<script setup lang="ts">
defineProps<{ name: string }>();

const PATHS: Record<string, string> = {
  overview: "M3 12h4l3-8 4 16 3-8h4",
  energy: "M4 20V10M10 20V4M16 20v-7M21 20H3",
  devices: "M4 6h16v5H4zM4 14h16v5H4z",
  master:
    "M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1",
  users: "M12 5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7zM5 20c1-4 4-5.5 7-5.5s6 1.5 7 5.5",
  logs: "M4 6h16M4 12h10M4 18h13",
  exports: "M4 12h11M11 7l5 5-5 5M20 4v16",
  automations: "M13 3L5 14h6l-1 7 8-11h-6z",
  notifications: "M6 17V11a6 6 0 0 1 12 0v6l1.5 2h-15zM10 21.5h4",
  backup: "M5 4h11l3 3v13H5zM8 4v5h7V4M8 20v-6h8v6",
};
</script>

<template>
  <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
    <path :d="PATHS[name] ?? ''" />
  </svg>
</template>

<style scoped>
.icon {
  width: 18px;
  height: 18px;
  flex: none;
}
</style>

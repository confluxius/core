<script setup lang="ts">
import type { HelpTopic } from "../help/topics";
import { useHelp } from "../stores/help";
import { t } from "../text";

defineProps<{ topic: HelpTopic }>();
const help = useHelp();
</script>

<template>
  <button class="help-link" type="button" data-test="help-more" @click="help.open(topic)">{{ t("help.more") }}</button>
</template>

<style scoped>
.help-link {
  border: 0;
  background: none;
  padding: 0;
  font: inherit;
  color: var(--accent);
  text-decoration: underline;
  cursor: pointer;
}
</style>

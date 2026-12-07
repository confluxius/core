<script setup lang="ts">
import { ref } from "vue";
import { t } from "../text";
import { applyChoice, loadChoice, saveChoice, type ThemeChoice } from "../theme";

const choice = ref<ThemeChoice>(loadChoice());
const options: ThemeChoice[] = ["auto", "light", "dark"];

function pick(next: ThemeChoice): void {
  choice.value = next;
  saveChoice(next);
  applyChoice(next);
}
</script>

<template>
  <div class="seg" data-test="theme-switch" role="group" :aria-label="t('theme.label')">
    <button
      v-for="option in options"
      :key="option"
      type="button"
      :aria-pressed="choice === option ? 'true' : 'false'"
      @click="pick(option)"
    >
      {{ t(`theme.${option}`) }}
    </button>
  </div>
</template>

<script setup lang="ts">
import { t } from "../text";

// noCancel: a last step whose own button ends the wizard needs no second way out
defineProps<{
  steps: string[];
  current: number;
  busy?: boolean;
  canNext?: boolean;
  labels?: string[];
  wide?: boolean;
  noCancel?: boolean;
}>();
defineEmits<{ back: []; next: []; cancel: [] }>();
</script>

<template>
  <section class="wizard" :class="{ wide }">
    <ol class="steps" :aria-label="t('wizard.steps')">
      <li
        v-for="(key, index) in steps"
        :key="key"
        :class="{ on: index === current, done: index < current }"
        :aria-current="index === current ? 'step' : undefined"
      >
        <span class="n">{{ index + 1 }}</span><span class="label">{{ labels?.[index] ?? t(`wizard.step.${key}`) }}</span>
      </li>
    </ol>
    <div class="body"><slot /></div>
    <div class="actions">
      <button v-if="!noCancel" class="btn" type="button" data-test="wizard-cancel" @click="$emit('cancel')">{{ t("wizard.cancel") }}</button>
      <span class="spacer" />
      <button v-if="current > 0" class="btn" type="button" :disabled="busy" data-test="wizard-back" @click="$emit('back')">
        {{ t("wizard.back") }}
      </button>
      <!-- what the step itself does stands in the same row, before "Weiter" -->
      <slot name="action" />
      <button
        v-if="current < steps.length - 1"
        class="btn primary"
        type="button"
        :disabled="busy || canNext === false"
        data-test="wizard-next"
        @click="$emit('next')"
      >
        {{ t("wizard.next") }}
      </button>
      <slot name="final" />
    </div>
  </section>
</template>

<style scoped>
.wizard {
  max-width: 720px;
}
.wizard.wide {
  max-width: none;
}
.steps {
  display: flex;
  gap: 8px;
  list-style: none;
  padding: 0;
  margin: 0 0 22px;
  font-size: 12.5px;
  color: var(--fg-dim);
}
.steps li {
  flex: 1;
  min-width: 0;
  padding-bottom: 5px;
  border-bottom: 2px solid var(--line);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.steps li.done {
  border-color: var(--ok);
}
.steps li.on {
  border-color: var(--accent);
  color: var(--fg);
  font-weight: 600;
}
.n {
  font-family: var(--font-data);
  margin-right: 5px;
}
.body {
  margin-bottom: 22px;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}
.spacer {
  flex: 1;
}
/* phone: only the number of the step is shown, the current one keeps its name */
@media (max-width: 640px) {
  .steps li:not(.on) .label {
    display: none;
  }
  .steps li.on {
    flex: 3;
  }
}
</style>

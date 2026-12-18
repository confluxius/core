<script setup lang="ts">
import type { FormNotifyAction } from "../../stores/ruleForm";
import { t } from "../../text";

/** A message to a person: title and text, with placeholders. Every edit is a new object. */
const props = defineProps<{ modelValue: FormNotifyAction; available: boolean }>();
const emit = defineEmits<{ "update:modelValue": [value: FormNotifyAction] }>();

const TEXT_MAX = 1000;
const TITLE_MAX = 128;

function fieldText(event: Event): string {
  const field = event.target;
  return field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement ? field.value : "";
}

function change(part: Partial<FormNotifyAction>): void {
  emit("update:modelValue", { ...props.modelValue, ...part });
}
</script>

<template>
  <div class="fields">
    <p v-if="!available" class="note warn" data-test="notify-off">
      {{ t("automations.editor.notify.off") }}
      <RouterLink to="/benachrichtigungen">{{ t("automations.editor.notify.off_link") }}</RouterLink>
    </p>
    <label class="field">
      <span>{{ t("automations.editor.notify.title") }}</span>
      <input
        :value="modelValue.title"
        :maxlength="TITLE_MAX"
        :placeholder="t('automations.editor.notify.title_placeholder')"
        data-test="notify-title"
        @input="change({ title: fieldText($event) })"
      />
    </label>
    <label class="field">
      <span>{{ t("automations.editor.notify.text") }}</span>
      <textarea
        :value="modelValue.text"
        :maxlength="TEXT_MAX"
        rows="3"
        data-test="notify-text"
        @input="change({ text: fieldText($event) })"
      />
      <span class="help">{{ t("automations.editor.placeholders") }}</span>
    </label>
    <p class="help">{{ t("automations.editor.notify.help") }}</p>
  </div>
</template>

<style scoped>
.fields {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
textarea {
  resize: vertical;
}
</style>

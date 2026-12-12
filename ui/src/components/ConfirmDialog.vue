<script setup lang="ts">
import { nextTick, onMounted, ref } from "vue";
import { t } from "../text";

/**
 * A small question inside the page. It knows nothing about commands or outputs, so it can serve
 * other places too. "Cancel" has the focus when it opens: a stray Enter never confirms.
 */
/** `danger`: the answer deletes something; the question and its button are red. */
const props = defineProps<{ text: string; confirmLabel: string; cancelLabel?: string; danger?: boolean }>();
const emit = defineEmits<{ confirm: []; cancel: [] }>();

const cancelButton = ref<HTMLButtonElement | null>(null);

onMounted(async () => {
  await nextTick();
  cancelButton.value?.focus();
});
</script>

<template>
  <div
    class="dialog"
    :class="{ 'danger-question': props.danger }"
    role="alertdialog"
    :aria-label="props.text"
    data-test="confirm-dialog"
    @keydown.esc="emit('cancel')"
  >
    <p class="question">
      <b>{{ props.text }}</b>
    </p>
    <div class="buttons">
      <button ref="cancelButton" class="btn" type="button" data-test="confirm-cancel" @click="emit('cancel')">
        {{ props.cancelLabel ?? t("confirm.cancel") }}
      </button>
      <button class="btn" :class="props.danger ? 'danger' : 'primary'" type="button" data-test="confirm-ok" @click="emit('confirm')">
        {{ props.confirmLabel }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.dialog {
  grid-column: 1 / -1;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px 14px;
  background: var(--surface);
}
.question {
  margin: 0;
}
.buttons {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-top: 10px;
}
@media (max-width: 760px) {
  .buttons .btn {
    flex: 1 1 50%;
  }
}
</style>

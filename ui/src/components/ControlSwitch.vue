<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useControl, type ControlOutcome } from "../stores/control";
import { useSession } from "../stores/session";
import { t } from "../text";

const control = useControl();
const session = useSession();
const busy = ref(false);
const failed = ref<Extract<ControlOutcome, { ok: false }> | null>(null);

onMounted(() => void control.load());

const viewer = computed(() => session.role !== "operator");
const yaml = computed(() => control.doc !== null && !control.doc.editable);
const locked = computed(() => viewer.value || yaml.value || control.doc === null || busy.value);
const offUnsaved = computed(() => control.doc?.unsaved_off === true || failed.value?.offUnsaved === true);

async function pick(active: boolean): Promise<void> {
  if (locked.value || control.doc?.active === active) return;
  busy.value = true;
  failed.value = null;
  try {
    const outcome = await control.set(active);
    if (!outcome.ok) failed.value = outcome;
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <fieldset class="control" data-test="control-switch">
    <legend>{{ t("control.title") }}</legend>
    <div class="seg" role="group" :aria-label="t('control.title')">
      <button
        type="button"
        data-test="control-off"
        :aria-pressed="control.doc && !control.doc.active ? 'true' : 'false'"
        :disabled="locked"
        @click="pick(false)"
      >
        {{ t("control.off") }}
      </button>
      <button
        type="button"
        data-test="control-on"
        :aria-pressed="control.doc?.active ? 'true' : 'false'"
        :disabled="locked"
        @click="pick(true)"
      >
        {{ t("control.on") }}
      </button>
    </div>
    <p class="help">{{ t("control.help") }}</p>
    <p class="help">{{ t("control.security") }}</p>
    <p v-if="control.unavailable" class="note" data-test="control-unavailable">{{ t("control.unavailable") }}</p>
    <p v-else-if="viewer" class="note">{{ t("control.viewer") }}</p>
    <p v-else-if="yaml" class="note">{{ t("control.yaml") }}</p>
    <p v-if="offUnsaved" class="note bad" role="alert">{{ t("control.unsaved_off") }}</p>
    <p v-if="failed?.kind === 'stale'" class="note bad" role="alert">{{ t("control.stale") }}</p>
    <p v-else-if="failed?.kind === 'yaml'" class="note bad" role="alert">{{ t("control.yaml") }}</p>
    <p v-else-if="failed && !failed.offUnsaved" class="note bad" role="alert">{{ t("error.unknown") }}</p>
  </fieldset>
</template>

<style scoped>
.control {
  margin-top: 24px;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 10px 14px 12px;
}
.note {
  margin: 6px 0 0;
  font-size: 12.5px;
}
.note.bad {
  color: var(--bad, inherit);
}
</style>

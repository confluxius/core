<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter, type RouteLocationNormalized } from "vue-router";
import BatteryRows from "../components/battery/BatteryRows.vue";
import BusySpinner from "../components/BusySpinner.vue";
import ConfirmDialog from "../components/ConfirmDialog.vue";
import { useBatteryGroup, type LimitName } from "../stores/batteryGroup";
import { useSession } from "../stores/session";
import { t } from "../text";

const editor = useBatteryGroup();
const session = useSession();
const route = useRoute();
const router = useRouter();

const POINTS: readonly LimitName[] = ["hint", "warning", "clear"];
const isEditor = (to: RouteLocationNormalized) => to.name === "battery-group-new" || to.name === "battery-group-edit";
/** The group a route of this page names; null: a new one. */
const targetOf = (to: RouteLocationNormalized) =>
  to.name === "battery-group-edit" ? String(to.params.instance) : null;

/** Where the person wants to go in spite of unsaved changes. */
const leaving = ref<string | null>(null);
// the way out the person agreed to: the guard lets it pass once
let agreed: string | null = null;
function leave(): void {
  agreed = leaving.value;
  leaving.value = null;
  if (agreed !== null) void router.push(agreed);
}
const removeGuard = router.beforeEach((to, from) => {
  if (!isEditor(from) || !session.token || !editor.dirty) return true;
  if (agreed === to.fullPath) {
    agreed = null;
    return true;
  }
  leaving.value = to.fullPath;
  return false;
});
function holdUnload(event: BeforeUnloadEvent): void {
  if (editor.dirty && session.token) event.preventDefault();
}

onMounted(() => {
  window.addEventListener("beforeunload", holdUnload);
  void editor.load(targetOf(route));
});
onBeforeUnmount(() => {
  window.removeEventListener("beforeunload", holdUnload);
  removeGuard();
  editor.discard();
});
watch(
  () => route.fullPath,
  () => {
    if (isEditor(route) && targetOf(route) !== editor.instance) void editor.load(targetOf(route));
  },
);

const mute = computed(() => editor.notify && editor.sending === false);

async function save(): Promise<void> {
  const id = await editor.save();
  if (id === null) return;
  const query = editor.restartNeeded ? { neustart: "1" } : {};
  await router.push({ name: "battery-group", params: { instance: id }, query });
}
</script>

<template>
  <div class="battery-editor">
    <p><RouterLink :to="{ name: 'devices' }">{{ t("battery.back") }}</RouterLink></p>
    <h1>{{ t(editor.isNew ? "battery.editor.title.new" : "battery.editor.title.edit") }}</h1>

    <div v-if="editor.status !== 'ready'" data-test="battery-status" role="status">
      <p v-if="editor.status === 'loading'"><BusySpinner small /> {{ t("battery.loading") }}</p>
      <p v-else-if="editor.status === 'foreign'" class="note">{{ t("battery.foreign") }}</p>
      <p v-for="line in editor.failure" :key="line" class="note bad">{{ line }}</p>
    </div>

    <p v-else-if="editor.rows.length === 0" class="note" data-test="no-battery">
      {{ t("battery.editor.nothing") }}
      <RouterLink :to="{ name: 'add-device' }">{{ t("battery.editor.nothing.link") }}</RouterLink>
    </p>

    <form v-else class="form-stack" @submit.prevent="save">
      <p class="lead">{{ t(editor.isNew ? "battery.editor.lead" : "battery.editor.lead.edit", { name: editor.title }) }}</p>

      <fieldset class="group">
        <legend>{{ t("battery.editor.group.batteries") }}</legend>
        <label v-if="editor.isNew" class="field name">
          <span>{{ t("battery.editor.name") }}</span>
          <input v-model="editor.title" maxlength="80" autocomplete="off" data-test="battery-title" />
        </label>
        <p class="help">{{ t("battery.editor.batteries.help") }}</p>
        <BatteryRows />
      </fieldset>

      <fieldset v-if="editor.several" class="group">
        <legend>{{ t("battery.editor.group.wiring") }}</legend>
        <label class="option">
          <input v-model="editor.wiring" type="radio" name="wiring" value="parallel" data-test="wiring-parallel" />
          <span>{{ t("battery.editor.wiring.parallel") }}</span>
        </label>
        <label class="option">
          <input v-model="editor.wiring" type="radio" name="wiring" value="strands" data-test="wiring-strands" />
          <span>{{ t("battery.editor.wiring.strands") }}</span>
        </label>
        <p v-if="editor.strands" class="help">{{ t("battery.editor.wiring.help") }}</p>
        <p v-if="editor.errors.wiring && !editor.wiring" class="err" role="alert" data-test="error-wiring">{{ editor.errors.wiring }}</p>
      </fieldset>

      <fieldset class="group">
        <legend>{{ t("battery.editor.group.compare") }}</legend>
        <label class="field name">
          <span>{{ t("battery.editor.reference") }}</span>
          <select v-model="editor.reference" data-test="battery-reference">
            <option value="">{{ t("battery.editor.reference.none") }}</option>
            <option v-for="row in editor.references" :key="row.soc" :value="row.soc">
              {{ editor.nameOf(row) }}
            </option>
          </select>
        </label>
        <p v-if="editor.errors.reference" class="err" role="alert" data-test="error-reference">{{ editor.errors.reference }}</p>
        <template v-if="editor.reference">
          <label class="option">
            <input v-model="editor.notify" type="checkbox" data-test="battery-notify" />
            <span>{{ t("battery.editor.notify") }}</span>
          </label>
          <p v-if="mute" class="note warn" data-test="notifications-off">
            {{ t("battery.editor.notify.off") }}
            <RouterLink :to="{ name: 'notifications' }">{{ t("battery.editor.notify.link") }}</RouterLink>
          </p>
          <div class="limits">
            <label v-for="name in POINTS" :key="name" class="field">
              <span>{{ t(`battery.editor.limit.${name}`) }}</span>
              <input v-model="editor.limits[name]" inputmode="decimal" autocomplete="off" :aria-invalid="name in editor.errors" :data-test="`limit-${name}`" />
            </label>
            <label class="field">
              <span>{{ t("battery.editor.limit.hold_minutes") }}</span>
              <input v-model="editor.limits.hold_minutes" inputmode="numeric" autocomplete="off" :aria-invalid="'hold_minutes' in editor.errors" data-test="limit-hold_minutes" />
            </label>
          </div>
          <template v-for="name in ([...POINTS, 'hold_minutes'] as const)" :key="name">
            <p v-if="editor.errors[name]" class="err" role="alert" :data-test="`error-${name}`">
              {{ t(`battery.editor.limit.${name}`) }}: {{ editor.errors[name] }}
            </p>
          </template>
        </template>
        <label class="field short">
          <span>{{ t("battery.editor.limit.max_age_minutes") }}</span>
          <input v-model="editor.limits.max_age_minutes" inputmode="numeric" autocomplete="off" :aria-invalid="'max_age_minutes' in editor.errors" data-test="limit-max_age_minutes" />
        </label>
        <p class="help">{{ t("battery.editor.limit.max_age.help") }}</p>
        <p v-if="editor.errors.max_age_minutes" class="err" role="alert" data-test="error-max_age_minutes">{{ editor.errors.max_age_minutes }}</p>
      </fieldset>

      <div v-if="editor.failure.length" class="note bad" role="alert" data-test="battery-failure">
        <p v-for="line in editor.failure" :key="line">{{ line }}</p>
        <button v-if="editor.changedElsewhere" class="btn" type="button" data-test="battery-reload" @click="editor.load(editor.instance)">
          {{ t("battery.editor.reload") }}
        </button>
      </div>
      <ConfirmDialog
        v-if="leaving !== null"
        :text="t('battery.editor.leave')"
        :confirm-label="t('confirm.leave')"
        @confirm="leave"
        @cancel="leaving = null"
      />
      <div class="btn-row">
        <button class="btn primary" type="button" :disabled="editor.busy || editor.changedElsewhere" data-test="battery-save" @click="save">
          <BusySpinner v-if="editor.busy" small />
          {{ t("battery.editor.save") }}
        </button>
      </div>
    </form>
  </div>
</template>

<style scoped>
.battery-editor {
  max-width: 56rem;
}
fieldset {
  margin: 0;
}
.name {
  max-width: 26rem;
}
.option {
  display: flex;
  align-items: baseline;
  gap: 10px;
  font-weight: 400;
  cursor: pointer;
}
.option input {
  width: auto;
}
.limits {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr));
  gap: 12px 16px;
  align-items: end;
}
.short {
  max-width: 18rem;
}
.note,
.note p {
  margin: 0;
}
.note .btn {
  margin-top: 8px;
}
</style>

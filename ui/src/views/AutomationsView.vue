<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from "vue";
import { RouterLink } from "vue-router";
import { reasonText, resultText, resultTone, summary } from "../stores/automationText";
import { useAutomations } from "../stores/automations";
import { valueName, valueText, valueUnit } from "../stores/ruleNames";
import { useSession } from "../stores/session";
import { t } from "../text";

const automations = useAutomations();
const session = useSession();

onMounted(() => {
  automations.start();
  void automations.loadNames();
});
onBeforeUnmount(() => automations.stop());

const nameOf = (id: string): string => valueName(id, automations.entities, automations.devices);
const valueOf = (id: string, code: string): string => valueText(id, code, automations.entities);
const unitOf = (id: string): string => valueUnit(id, automations.entities);
const canSwitch = computed(() => session.role === "operator");
/** Rules in the file cannot be changed here; the others only by an operator. */
const canEdit = computed(() => canSwitch.value && !automations.fromYaml);

function lastFired(value: string | null): string {
  return value === null ? t("automations.never") : new Date(value).toLocaleString();
}

/** After a refused change the box must show the stored state again, whatever Vue thinks. */
async function toggle(id: string, stored: boolean, event: Event): Promise<void> {
  const box = event.target;
  if (!(box instanceof HTMLInputElement)) return;
  await automations.setEnabled(id, box.checked);
  const now = automations.items.find((item) => item.rule.id === id);
  box.checked = (now ? now.rule.enabled !== false : stored);
}

</script>

<template>
  <div class="automations">
    <div class="head">
      <h1>{{ t("automations.title") }}</h1>
      <RouterLink v-if="canEdit" class="btn primary" to="/automationen/neu" data-test="new-rule">
        {{ t("automations.editor.new") }}
      </RouterLink>
    </div>
    <p class="lead">{{ t("automations.lead") }}</p>

    <p v-if="automations.failed" class="note bad" role="alert" data-test="automations-failed">
      {{ t("automations.failed") }}
    </p>
    <p v-if="automations.stale" class="note warn" role="alert" data-test="automations-stale">
      {{ t("automations.stale") }}
    </p>
    <p v-if="automations.fromYaml" class="help" data-test="automations-yaml">{{ t("automations.from_yaml") }}</p>
    <p v-if="!automations.loaded && !automations.failed" class="help">{{ t("automations.loading") }}</p>
    <p v-else-if="automations.loaded && automations.items.length === 0" class="help" data-test="automations-empty">
      {{ t("automations.empty") }}
    </p>

    <fieldset v-if="automations.items.length > 0" class="group">
      <legend>{{ t("automations.group") }} <span class="n">{{ automations.items.length }}</span></legend>
    <ul class="list">
      <li v-for="item in automations.items" :key="item.rule.id" class="row" :data-test="`rule-${item.rule.id}`">
        <div class="name">
          <strong>{{ item.rule.name }}</strong>
          <RouterLink v-if="canEdit" class="edit" :to="`/automationen/${encodeURIComponent(item.rule.id)}`" :data-test="`edit-${item.rule.id}`">
            {{ t("automations.editor.edit") }}
          </RouterLink>
          <span class="dim" data-test="summary">{{ summary(item.rule, nameOf, valueOf, unitOf) }}</span>
          <span v-if="item.status && item.status.incomplete.length > 0" class="warnline" data-test="incomplete">
            {{ t("automations.incomplete") }}:
            {{ item.status.incomplete.map((reason) => t(`automations.incomplete.${reason}`)).join(", ") }}
          </span>
        </div>
        <div class="when dim">
          {{ t("automations.last") }}: {{ lastFired(item.status?.last_fired ?? null) }}
        </div>
        <div class="result">
          <span class="dot" :class="resultTone(item.status?.result ?? null)" aria-hidden="true" />
          <span data-test="result">{{ resultText(item.status?.result ?? null) }}</span>
          <span v-if="item.status?.reason" class="dim" data-test="reason">{{ reasonText(item.status.reason) }}</span>
        </div>
        <label
          v-if="canSwitch"
          class="switch"
          :title="automations.fromYaml ? t('automations.from_yaml_switch') : ''"
        >
          <input
            type="checkbox"
            :checked="item.rule.enabled !== false"
            :disabled="automations.fromYaml"
            :data-test="`enabled-${item.rule.id}`"
            @change="toggle(item.rule.id, item.rule.enabled !== false, $event)"
          />
          {{ t("automations.enabled") }}
        </label>
        <div v-else class="dim" data-test="state-only">
          {{ item.rule.enabled !== false ? t("automations.on") : t("automations.off") }}
        </div>
      </li>
    </ul>
    </fieldset>
  </div>
</template>

<style scoped>
.head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 14px;
}
.edit {
  font-size: 12.5px;
}
.head .btn {
  text-decoration: none;
}
.group {
  padding: 4px 0 0;
}
.list {
  list-style: none;
  padding: 0;
  margin: 0;
}
.row {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1.2fr) minmax(0, 1.4fr) auto;
  gap: 6px 14px;
  align-items: center;
  padding: 12px 14px;
}
.row + .row {
  border-top: 1px solid var(--line);
}
.name {
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow-wrap: anywhere;
}
.dim {
  font-size: 12.5px;
  color: var(--fg-dim);
}
.warnline {
  font-size: 12.5px;
  color: var(--warn);
}
.result {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 7px;
}
.dot {
  flex: none;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--ok);
}
.dot.warn {
  background: var(--warn);
}
.dot.bad {
  background: var(--bad);
}
.dot.idle {
  background: var(--fg-dim);
}
.switch {
  display: flex;
  align-items: center;
  justify-self: start;
  gap: 6px;
}
@media (max-width: 640px) {
  .row {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>

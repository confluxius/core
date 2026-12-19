<script setup lang="ts">
import { checkedOf } from "../eventTarget";
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import ConfirmDialog from "../components/ConfirmDialog.vue";
import ActionForm from "../components/rules/ActionForm.vue";
import MqttActionForm from "../components/rules/MqttActionForm.vue";
import NotifyActionForm from "../components/rules/NotifyActionForm.vue";
import ConditionForm from "../components/rules/ConditionForm.vue";
import TriggerForm from "../components/rules/TriggerForm.vue";
import { actionText, conditionText, formTriggerText } from "../stores/automationText";
import { valueName, valueText, valueUnit } from "../stores/ruleNames";
import { useAutomationEditor, type Section } from "../stores/automationEditor";
import { useAutomations } from "../stores/automations";
import { refusalOf, valueControlOf } from "../stores/outputView";
import { limitValid, type FormAction, type FormCond, type FormOutputAction, type FormTrigger } from "../stores/ruleForm";
import { useSession } from "../stores/session";
import { t } from "../text";

const LIMIT = 10;
const route = useRoute();
const router = useRouter();
const session = useSession();
const editor = useAutomationEditor();
const automations = useAutomations();

const ruleId = computed(() => (typeof route.params.id === "string" ? route.params.id : null));
const ask = ref<"delete" | "leave" | null>(null);
const menu = ref<"trigger" | "condition" | "action" | null>(null);
/** The cards whose fields are open, as "trigger-0"; a card that was just added opens. */
const opened = reactive<Record<string, boolean>>({});
const flip = (key: string) => (opened[key] = !opened[key]);
function forget(section: string): void {
  for (const key of Object.keys(opened)) if (key.startsWith(`${section}-`)) delete opened[key];
  // a mark of the server points at a place by number: with the cards moved it would be wrong
  if (editor.error?.section === section) editor.error = null;
}

async function load(): Promise<void> {
  for (const key of Object.keys(opened)) delete opened[key];
  await editor.open(ruleId.value);
  if (editor.unsupported) await automations.load();
}

onMounted(async () => {
  if (session.role !== "operator") {
    await router.replace("/automationen");
    return;
  }
  await load();
});

// the same page for another rule (or for a new one): read again, nothing stays from before
watch(ruleId, (now, before) => {
  if (now !== before && session.role === "operator") void load();
});

const form = computed(() => editor.form);
const editable = computed(() => editor.loaded && !editor.fromYaml && editor.unsupported === null);

const intervalBad = computed(() => {
  const n = form.value.minInterval;
  return !Number.isInteger(n) || n < 10 || n > 86400;
});

const complete = computed(() => {
  const f = form.value;
  const filled = (text: string) => text.trim() !== "";
  const triggerFine = (x: FormTrigger): boolean => {
    if (x.kind === "time") return filled(x.at);
    if (x.kind === "value") return filled(x.entity) && limitValid(x.op, x.limit);
    return true;
  };
  const conditionFine = (x: FormCond): boolean => {
    if (x.kind === "between") return filled(x.from) && filled(x.to);
    if (x.kind === "value") return filled(x.entity) && limitValid(x.op, x.limit);
    return true;
  };
  /** A value to set that the output's limits refuse cannot be saved. */
  const setRefused = (a: FormOutputAction): boolean => {
    const output = editor.outputs.find((o) => o.device_uid === a.device && o.key === a.output);
    const control = a.do === "set" && output && a.value !== null ? valueControlOf(output, editor.entities, null) : null;
    return control !== null && refusalOf(control, String(a.value)) !== null;
  };
  const outputFine = (a: FormOutputAction) =>
    a.device !== "" &&
    a.output !== "" &&
    a.do !== "" &&
    ((a.do !== "position" && a.do !== "level" && a.do !== "set") || a.value !== null) &&
    !setRefused(a);
  const actionFine = (a: FormAction): boolean => {
    if (a.kind === "notify") return a.text.trim() !== "";
    if (a.kind === "mqtt") return a.resource !== "" && a.topic.trim() !== "" && !/[+#]/.test(a.topic) && !a.topic.startsWith("$");
    return outputFine(a);
  };
  return (
    filled(f.name) &&
    !intervalBad.value &&
    f.triggers.length > 0 &&
    f.triggers.every(triggerFine) &&
    f.conditions.every(conditionFine) &&
    f.actions.length > 0 &&
    f.actions.every(actionFine)
  );
});

function addTrigger(kind: FormTrigger["kind"]): void {
  const fresh: Record<FormTrigger["kind"], FormTrigger> = {
    time: { kind: "time", at: "07:00", days: [] },
    sun: { kind: "sun", event: "sunset", offset: 0 },
    value: { kind: "value", entity: "", op: "below", limit: "", forMinutes: 0 },
  };
  form.value.triggers.push(fresh[kind]);
  opened[`trigger-${form.value.triggers.length - 1}`] = true;
  menu.value = null;
}

function addCondition(kind: FormCond["kind"]): void {
  const fresh: Record<FormCond["kind"], FormCond> = {
    value: { kind: "value", entity: "", op: "below", limit: "", negate: false },
    between: { kind: "between", from: "08:00", to: "18:00", negate: false },
    sun_is: { kind: "sun_is", is: "night", negate: false },
  };
  form.value.conditions.push(fresh[kind]);
  opened[`condition-${form.value.conditions.length - 1}`] = true;
  menu.value = null;
}

function addAction(kind: "output" | "notify" | "mqtt"): void {
  const firstBroker = editor.targets.brokers.length === 1 ? (editor.targets.brokers[0]?.id ?? "") : "";
  const fresh: Record<typeof kind, FormAction> = {
    output: { device: "", output: "", do: "", value: null },
    notify: { kind: "notify", title: "", text: "" },
    mqtt: { kind: "mqtt", resource: firstBroker, topic: "", payload: "", retain: false, qos: 0 },
  };
  form.value.actions.push(fresh[kind]);
  opened[`action-${form.value.actions.length - 1}`] = true;
  menu.value = null;
}

/** Swap an action with its neighbour; the open state of the cards is dropped with it. */
function move(i: number, by: -1 | 1): void {
  const list = form.value.actions;
  const other = i + by;
  if (other < 0 || other >= list.length) return;
  const [first, second] = [list[i], list[other]];
  if (first === undefined || second === undefined) return;
  list[i] = second;
  list[other] = first;
  forget("action");
}

function bad(section: Section, index: number): boolean {
  return editor.error?.section === section && editor.error.index === index;
}

const errorText = computed(() => {
  const found = editor.error;
  if (!found) return "";
  const key = `automations.editor.error.${found.code}`;
  const text = t(key);
  return text === key ? t("automations.editor.error.generic", { code: found.code }) : text;
});

async function save(): Promise<void> {
  if (await editor.save()) await router.push("/automationen");
}

function cancel(): void {
  if (editor.dirty) ask.value = "leave";
  else void router.push("/automationen");
}

async function confirmed(): Promise<void> {
  const which = ask.value;
  ask.value = null;
  if (which === "leave") await router.push("/automationen");
  if (which === "delete" && (await editor.remove())) await router.push("/automationen");
}

const switchedOn = computed(() => {
  const found = automations.items.find((item) => item.rule.id === ruleId.value);
  return found ? found.rule.enabled !== false : true;
});

async function toggleUnsupported(event: Event): Promise<void> {
  if (ruleId.value === null) return;
  await automations.setEnabled(ruleId.value, checkedOf(event));
}
const nameOf = (id: string): string => valueName(id, editor.entities, editor.devices);
const fieldValue = (id: string, code: string): string => valueText(id, code, editor.entities);
const unitOf = (id: string): string => valueUnit(id, editor.entities);
</script>

<template>
  <div class="editor">
    <h1>{{ ruleId === null ? t("automations.editor.title_new") : t("automations.editor.title_edit") }}</h1>

    <p v-if="!editor.loaded && !editor.error" class="help">{{ t("automations.editor.loading") }}</p>
    <p v-if="editor.error?.section === 'top'" class="note bad" role="alert" data-test="editor-error-top">
      {{ errorText }}
    </p>
    <p v-if="editor.stale" class="note warn" role="alert" data-test="editor-stale">{{ t("automations.editor.stale") }}</p>
    <p v-if="editor.replaced" class="note warn" role="alert" data-test="editor-replaced">{{ t("automations.editor.replaced") }}</p>
    <p v-if="editor.loaded && editor.fromYaml" class="help" data-test="editor-yaml">{{ t("automations.editor.yaml") }}</p>

    <template v-if="editor.loaded && editor.unsupported">
      <p class="help">{{ t("automations.editor.unsupported") }}</p>
      <pre class="raw" data-test="editor-unsupported">{{ JSON.stringify(editor.unsupported, null, 2) }}</pre>
      <label v-if="!editor.fromYaml" class="inline">
        <input type="checkbox" :checked="switchedOn" data-test="unsupported-enabled" @change="toggleUnsupported" />
        {{ t("automations.editor.active") }}
      </label>
    </template>

    <template v-else-if="editor.loaded">
      <fieldset class="block group" data-test="section-general">
        <legend>{{ t("automations.editor.general") }}</legend>
        <label class="field">
          <span>{{ t("automations.editor.name") }}</span>
          <input
            v-model="form.name"
            type="text"
            maxlength="80"
            :disabled="!editable"
            :placeholder="t('automations.editor.name_placeholder')"
            data-test="rule-name"
          />
        </label>
        <p v-if="editor.error?.section === 'name'" class="note bad" data-test="editor-error-name">{{ errorText }}</p>
        <label class="inline">
          <input v-model="form.enabled" type="checkbox" :disabled="!editable" data-test="rule-enabled" />
          {{ t("automations.editor.active") }}
        </label>
      </fieldset>

      <fieldset class="block group" data-test="section-trigger">
        <legend>{{ t("automations.editor.when") }}</legend>
        <p class="dim">{{ t("automations.editor.when_help") }}</p>
        <p v-if="editor.error?.section === 'trigger'" class="note bad" role="alert" data-test="editor-error-trigger">{{ errorText }}</p>
        <p v-if="form.triggers.length === 0" class="dim">{{ t("automations.editor.empty_trigger") }}</p>
        <ul class="cards">
          <li
            v-for="(trigger, i) in form.triggers"
            :key="`t${i}`"
            class="card"
            :data-test="`card-trigger-${i}`"
            :data-bad="bad('trigger', i) ? '' : undefined"
          >
            <div class="line">
              <span class="text">{{ formTriggerText(trigger, nameOf, fieldValue, unitOf) }}</span>
              <span v-if="editable" class="acts">
                <button class="btn" type="button" :aria-label="`${t('automations.editor.card_open')}: ${formTriggerText(trigger, nameOf, fieldValue, unitOf)}`" :data-test="`edit-trigger-${i}`" @click="flip(`trigger-${i}`)">
                  {{ opened[`trigger-${i}`] ? t("automations.editor.card_close") : t("automations.editor.card_open") }}
                </button>
                <button class="btn" type="button" :aria-label="`${t('automations.editor.remove')}: ${formTriggerText(trigger, nameOf, fieldValue, unitOf)}`" :data-test="`remove-trigger-${i}`" @click="form.triggers.splice(i, 1); forget('trigger')">
                  {{ t("automations.editor.remove") }}
                </button>
              </span>
            </div>
            <TriggerForm
              v-if="editable && opened[`trigger-${i}`]"
              :model-value="trigger"
              :has-location="editor.hasLocation"
              :entities="editor.entities"
              @update:model-value="form.triggers[i] = $event"
            />
          </li>
        </ul>
        <div v-if="editable" class="adder">
          <button
            class="btn"
            type="button"
            :disabled="form.triggers.length >= LIMIT"
            data-test="add-trigger"
            @click="menu = menu === 'trigger' ? null : 'trigger'"
          >
            + {{ t("automations.editor.add_trigger") }}
          </button>
          <span v-if="menu === 'trigger'" class="kinds">
            <button v-for="kind in ['time', 'sun', 'value'] as const" :key="kind" class="btn" type="button" :data-test="`add-trigger-${kind}`" @click="addTrigger(kind)">
              {{ t(`automations.editor.kind.${kind}`) }}
            </button>
          </span>
        </div>
      </fieldset>

      <fieldset class="block group" data-test="section-condition">
        <legend>{{ t("automations.editor.and_if") }}</legend>
        <p class="dim">{{ t("automations.editor.and_if_help") }}</p>
        <p v-if="editor.error?.section === 'condition'" class="note bad" role="alert" data-test="editor-error-condition">{{ errorText }}</p>
        <p v-if="form.conditions.length === 0" class="dim">{{ t("automations.editor.empty_condition") }}</p>
        <ul class="cards">
          <li
            v-for="(cond, i) in form.conditions"
            :key="`c${i}`"
            class="card"
            :data-test="`card-condition-${i}`"
            :data-bad="bad('condition', i) ? '' : undefined"
          >
            <div class="line">
              <span class="text">{{ conditionText(cond, nameOf, fieldValue, unitOf) }}</span>
              <span v-if="editable" class="acts">
                <button class="btn" type="button" :aria-label="`${t('automations.editor.card_open')}: ${conditionText(cond, nameOf, fieldValue, unitOf)}`" :data-test="`edit-condition-${i}`" @click="flip(`condition-${i}`)">
                  {{ opened[`condition-${i}`] ? t("automations.editor.card_close") : t("automations.editor.card_open") }}
                </button>
                <button class="btn" type="button" :aria-label="`${t('automations.editor.remove')}: ${conditionText(cond, nameOf, fieldValue, unitOf)}`" :data-test="`remove-condition-${i}`" @click="form.conditions.splice(i, 1); forget('condition')">
                  {{ t("automations.editor.remove") }}
                </button>
              </span>
            </div>
            <ConditionForm
              v-if="editable && opened[`condition-${i}`]"
              :model-value="cond"
              :entities="editor.entities"
              @update:model-value="form.conditions[i] = $event"
            />
          </li>
        </ul>
        <div v-if="editable" class="adder">
          <button
            class="btn"
            type="button"
            :disabled="form.conditions.length >= LIMIT"
            data-test="add-condition"
            @click="menu = menu === 'condition' ? null : 'condition'"
          >
            + {{ t("automations.editor.add_condition") }}
          </button>
          <span v-if="menu === 'condition'" class="kinds">
            <button v-for="kind in ['value', 'between', 'sun_is'] as const" :key="kind" class="btn" type="button" :data-test="`add-condition-${kind}`" @click="addCondition(kind)">
              {{ t(`automations.editor.kind.${kind}`) }}
            </button>
          </span>
        </div>
      </fieldset>

      <fieldset class="block group" data-test="section-action">
        <legend>{{ t("automations.editor.then") }}</legend>
        <p class="dim">{{ t("automations.editor.then_help") }}</p>
        <p v-if="editor.error?.section === 'action'" class="note bad" role="alert" data-test="editor-error-action">{{ errorText }}</p>
        <p v-if="form.actions.length === 0" class="dim">{{ t("automations.editor.empty_action") }}</p>
        <ul class="cards">
          <li
            v-for="(action, i) in form.actions"
            :key="`a${i}`"
            class="card"
            :data-test="`card-action-${i}`"
            :data-bad="bad('action', i) ? '' : undefined"
          >
            <div class="line">
              <span class="text">{{ actionText(action, editor.outputs, editor.devices, editor.entities) }}</span>
              <span v-if="editable" class="acts">
                <button v-if="i > 0" class="btn" type="button" :title="t('automations.editor.move_up')" :aria-label="t('automations.editor.move_up')" :data-test="`up-action-${i}`" @click="move(i, -1)">↑</button>
                <button v-if="i < form.actions.length - 1" class="btn" type="button" :title="t('automations.editor.move_down')" :aria-label="t('automations.editor.move_down')" :data-test="`down-action-${i}`" @click="move(i, 1)">↓</button>
                <button class="btn" type="button" :aria-label="`${t('automations.editor.card_open')}: ${actionText(action, editor.outputs, editor.devices, editor.entities)}`" :data-test="`edit-action-${i}`" @click="flip(`action-${i}`)">
                  {{ opened[`action-${i}`] ? t("automations.editor.card_close") : t("automations.editor.card_open") }}
                </button>
                <button class="btn" type="button" :aria-label="`${t('automations.editor.remove')}: ${actionText(action, editor.outputs, editor.devices, editor.entities)}`" :data-test="`remove-action-${i}`" @click="form.actions.splice(i, 1); forget('action')">
                  {{ t("automations.editor.remove") }}
                </button>
              </span>
            </div>
            <template v-if="editable && opened[`action-${i}`]">
              <NotifyActionForm
                v-if="action.kind === 'notify'"
                :model-value="action"
                :available="editor.targets.notify_available"
                @update:model-value="form.actions[i] = $event"
              />
              <MqttActionForm
                v-else-if="action.kind === 'mqtt'"
                :model-value="action"
                :brokers="editor.targets.brokers"
                @update:model-value="form.actions[i] = $event"
              />
              <ActionForm
                v-else
                :model-value="action"
                :outputs="editor.outputs" :devices="editor.devices" :entities="editor.entities"
                @update:model-value="form.actions[i] = $event"
              />
            </template>
          </li>
        </ul>
        <div v-if="editable" class="adder">
          <button
            class="btn"
            type="button"
            :disabled="form.actions.length >= LIMIT"
            data-test="add-action"
            @click="menu = menu === 'action' ? null : 'action'"
          >
            + {{ t("automations.editor.add_action") }}
          </button>
          <span v-if="menu === 'action'" class="kinds">
            <button v-for="kind in ['output', 'notify', 'mqtt'] as const" :key="kind" class="btn" type="button" :data-test="`add-action-${kind}`" @click="addAction(kind)">
              {{ t(`automations.editor.action_kind.${kind}`) }}
            </button>
          </span>
        </div>
      </fieldset>

      <details class="more" :open="intervalBad || undefined">
        <summary>{{ t("automations.editor.more") }}</summary>
        <label class="field">
          <span>{{ t("automations.editor.interval") }}</span>
          <input v-model.number="form.minInterval" type="number" min="10" max="86400" :disabled="!editable" data-test="rule-interval" />
        </label>
        <p v-if="intervalBad" class="note bad" data-test="interval-error">{{ t("automations.editor.interval_error") }}</p>
      </details>
    </template>

    <div class="buttons">
      <button v-if="editable" class="btn primary" type="button" :disabled="!complete || editor.saving" data-test="save" @click="save">
        {{ editor.saving ? t("automations.editor.saving") : t("automations.editor.save") }}
      </button>
      <button v-if="editor.loaded || editor.error" class="btn" type="button" data-test="cancel" @click="cancel">
        {{ t("automations.editor.cancel") }}
      </button>
      <button
        v-if="editor.loaded && !editor.fromYaml && ruleId !== null"
        class="btn danger"
        type="button"
        data-test="delete-rule"
        @click="ask = 'delete'"
      >
        {{ t("automations.editor.delete") }}
      </button>
    </div>

    <ConfirmDialog
      v-if="ask"
      :danger="ask === 'delete'"
      :text="ask === 'delete' ? t('automations.editor.delete_ask') : t('automations.editor.leave_ask')"
      :confirm-label="ask === 'delete' ? t('automations.editor.delete_confirm') : t('automations.editor.leave_confirm')"
      @confirm="confirmed"
      @cancel="ask = null"
    />
  </div>
</template>

<style scoped>
.editor {
  max-width: 760px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 12px 0;
}
.field input {
  max-width: 100%;
}
.inline {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  gap: 6px;
  margin: 8px 0;
}
.inline input {
  width: auto;
  flex: none;
}
.block {
  margin: 0 0 18px;
}
.dim {
  font-size: 12.5px;
  color: var(--fg-dim);
  margin: 2px 0 8px;
}
.cards {
  list-style: none;
  padding: 0;
  margin: 8px 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-2);
}
.card[data-bad] {
  border-color: var(--bad);
}
.line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 10px;
}
.acts {
  display: flex;
  gap: 6px;
}
.text {
  min-width: 0;
  overflow-wrap: anywhere;
}
.adder {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.kinds {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.more {
  margin: 14px 0;
}
.raw {
  overflow-x: auto;
  max-width: 100%;
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-2);
  font-size: 12.5px;
}
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 18px;
}
</style>

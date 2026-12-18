<script setup lang="ts">
import { computed } from "vue";
import type { AutomationTargets } from "../../api/types";
import type { FormMqttAction } from "../../stores/ruleForm";
import { t } from "../../text";

/** A message to an MQTT broker: broker, topic, content. Every edit is a new object. */
const props = defineProps<{ modelValue: FormMqttAction; brokers: AutomationTargets["brokers"] }>();
const emit = defineEmits<{ "update:modelValue": [value: FormMqttAction] }>();

const PAYLOAD_MAX = 1000;
const TOPIC_MAX = 256;

const gone = computed(
  () => props.modelValue.resource !== "" && !props.brokers.some((b) => b.id === props.modelValue.resource),
);
const offline = computed(() => props.brokers.find((b) => b.id === props.modelValue.resource)?.connected === false);
/** Wildcards and system topics are no topic to publish to. */
const topicBad = computed(() => /[+#]/.test(props.modelValue.topic) || props.modelValue.topic.startsWith("$"));

function fieldText(event: Event): string {
  const field = event.target;
  return field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement || field instanceof HTMLSelectElement
    ? field.value
    : "";
}

function change(part: Partial<FormMqttAction>): void {
  emit("update:modelValue", { ...props.modelValue, ...part });
}
</script>

<template>
  <div class="fields">
    <p v-if="brokers.length === 0" class="note warn" data-test="mqtt-none">{{ t("automations.editor.mqtt.none") }}</p>
    <label class="field">
      <span>{{ t("automations.editor.mqtt.broker") }}</span>
      <select :value="modelValue.resource" data-test="mqtt-broker" @change="change({ resource: fieldText($event) })">
        <option value="" disabled>{{ t("automations.editor.mqtt.broker_choose") }}</option>
        <option v-if="gone" :value="modelValue.resource">{{ modelValue.resource }}</option>
        <option v-for="b in brokers" :key="b.id" :value="b.id">{{ b.id }}</option>
      </select>
    </label>
    <p v-if="gone" class="note warn" data-test="mqtt-gone">{{ t("automations.editor.mqtt.gone") }}</p>
    <p v-else-if="offline" class="note" data-test="mqtt-offline">{{ t("automations.editor.mqtt.offline") }}</p>
    <label class="field">
      <span>{{ t("automations.editor.mqtt.topic") }}</span>
      <input
        :value="modelValue.topic"
        :maxlength="TOPIC_MAX"
        spellcheck="false"
        placeholder="haus/pumpe/set"
        data-test="mqtt-topic"
        @input="change({ topic: fieldText($event) })"
      />
    </label>
    <p v-if="topicBad" class="note warn" data-test="mqtt-topic-bad">{{ t("automations.editor.mqtt.topic_bad") }}</p>
    <label class="field">
      <span>{{ t("automations.editor.mqtt.payload") }}</span>
      <textarea
        :value="modelValue.payload"
        :maxlength="PAYLOAD_MAX"
        rows="2"
        spellcheck="false"
        data-test="mqtt-payload"
        @input="change({ payload: fieldText($event) })"
      />
      <span class="help">{{ t("automations.editor.mqtt.payload_help") }}</span>
    </label>
    <label class="check">
      <input type="checkbox" :checked="modelValue.retain" data-test="mqtt-retain" @change="change({ retain: !modelValue.retain })" />
      {{ t("automations.editor.mqtt.retain") }}
    </label>
    <p class="note warn" data-test="mqtt-warn">{{ t("automations.editor.mqtt.warn") }}</p>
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
.check {
  display: flex;
  align-items: center;
  gap: 8px;
}
.check input {
  width: auto;
}
textarea {
  resize: vertical;
}
</style>

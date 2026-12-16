<script setup lang="ts">
import { checkedOf } from "../../eventTarget";
import { useMqttDevice, type HeardTopic } from "../../stores/mqttDevice";
import { t } from "../../text";

defineProps<{ topics: HeardTopic[] }>();
const editor = useMqttDevice();

const checked = checkedOf;
</script>

<template>
  <ul class="heard">
    <li v-for="row in topics" :key="row.topic">
      <component :is="row.type ? 'label' : 'div'" class="line">
        <input
          v-if="row.type"
          :id="`heard-${row.topic}`"
          type="checkbox"
          :checked="editor.has(row.topic, '')"
          :data-test="`heard-${row.topic}`"
          @change="editor.pick(row.topic, '', row.type, checked($event))"
        />
        <code>{{ row.topic }}</code>
        <span class="payload">{{ row.text ?? t("mqtt.editor.unreadable") }}</span>
        <span v-if="row.retained" class="help">{{ t("mqtt.editor.retained") }}</span>
      </component>
      <ul v-if="row.fields.length">
        <li v-for="field in row.fields" :key="field.path">
          <label class="line">
            <input
              type="checkbox"
              :checked="editor.has(row.topic, field.path)"
              :data-test="`heard-${row.topic}#${field.path}`"
              @change="editor.pick(row.topic, field.path, field.type, checked($event))"
            />
            <code>{{ field.path }}</code>
            <span class="payload">{{ field.value }}</span>
          </label>
        </li>
      </ul>
    </li>
  </ul>
</template>

<style scoped>
.heard {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 22rem;
  overflow: auto;
}
.heard ul {
  list-style: none;
  padding-left: 1.8rem;
}
.line {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  padding: 3px 0;
}
.line input {
  width: auto;
}
.payload {
  color: var(--fg-dim);
  overflow-wrap: anywhere;
}
code {
  overflow-wrap: anywhere;
}
</style>

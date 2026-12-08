<script setup lang="ts">
import { computed } from "vue";
import { useRouter } from "vue-router";
import { useWizard } from "../../stores/wizard";
import { t } from "../../text";

const wizard = useWizard();
const router = useRouter();

/** Only plugins that declare how they are set up are offered. */
const offered = computed(() => wizard.plugins.filter((p) => p.setup !== undefined));
</script>

<template>
  <div>
    <h2>{{ t("wizard.kind.title") }}</h2>
    <p class="help">{{ t("wizard.kind.lead") }}</p>
    <div class="cards">
      <button
        v-for="plugin in offered"
        :key="plugin.id"
        class="card"
        type="button"
        :data-test="`kind-${plugin.id}`"
        @click="wizard.choosePlugin(plugin.id)"
      >
        <b>{{ plugin.name }}</b>
        <span v-if="plugin.description">{{ plugin.description }}</span>
      </button>
      <!-- the values of an MQTT device are chosen from what arrives: a page of its own -->
      <button class="card" type="button" data-test="kind-mqtt" @click="router.push({ name: 'mqtt-new' })">
        <b>{{ t("mqtt.kind.title") }}</b>
        <span>{{ t("mqtt.kind.help") }}</span>
      </button>
      <!-- computed values need no connection: they have a page of their own -->
      <button class="card" type="button" data-test="kind-computed" @click="router.push({ name: 'computed-new' })">
        <b>{{ t("computed.kind.title") }}</b>
        <span>{{ t("computed.kind.help") }}</span>
      </button>
      <!-- not among the offered ones: capture it and send it in, so that it can be added -->
      <button class="card" type="button" data-test="kind-missing" @click="router.push({ name: 'missing-device' })">
        <b>{{ t("missing.card.title") }}</b>
        <span>{{ t("missing.card.help") }}</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.cards {
  display: grid;
  gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  margin-top: 14px;
}
.card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  text-align: left;
  border: 1px solid var(--line);
  background: var(--surface-2);
  border-radius: 10px;
  padding: 14px 16px;
  cursor: pointer;
  color: inherit;
}
.card:hover:not(:disabled) {
  border-color: var(--accent);
}
.card:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.card span {
  font-size: 12.5px;
  color: var(--fg-dim);
}
</style>

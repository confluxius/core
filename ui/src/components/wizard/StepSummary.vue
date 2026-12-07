<script setup lang="ts">
import { computed } from "vue";
import { useWizard } from "../../stores/wizard";
import { t } from "../../text";

const wizard = useWizard();
const rows = computed(() => [
  [t("wizard.summary.name"), wizard.name],
  [t("wizard.summary.type"), wizard.plugins.find((p) => p.id === wizard.pluginId)?.name ?? wizard.pluginId],
  [
    t("wizard.summary.port"),
    wizard.attachmentKind === "network"
      ? wizard.chosenPreset
        ? wizard.chosenPreset.label
        : `${wizard.host.trim()}${wizard.portNumber ? `:${wizard.portNumber}` : ""}`
      : wizard.attachmentKind === "tcp"
        ? `${wizard.host.trim()}:${wizard.tcpPort ?? ""}${wizard.chosenTcpMode ? ` (${wizard.chosenTcpMode.label})` : ""}`
        : (wizard.resource?.device ?? wizard.existingResource),
  ],
  [
    t("wizard.summary.line"),
    wizard.resource?.baudrate
      ? `${wizard.resource.baudrate} ${wizard.resource.bytesize}${wizard.resource.parity}${wizard.resource.stopbits}`
      : "",
  ],
  [t("wizard.summary.format"), String(wizard.settings.format ?? "")],
  [t("wizard.summary.address"), wizard.address === null ? "" : String(wizard.address)],
  [t("wizard.summary.shared"), wizard.existingResource],
]);
</script>

<template>
  <div data-test="summary">
    <h2>{{ t("wizard.summary.title") }}</h2>
    <p class="help">{{ t("wizard.summary.lead") }}</p>
    <dl>
      <template v-for="[label, value] in rows" :key="label">
        <template v-if="value">
          <dt>{{ label }}</dt>
          <dd>{{ value }}</dd>
        </template>
      </template>
    </dl>
  </div>
</template>

<style scoped>
dl {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 6px 16px;
}
dt {
  color: var(--fg-dim);
}
dd {
  margin: 0;
  overflow-wrap: anywhere;
}
</style>

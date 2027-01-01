<script setup lang="ts">
import { asText } from "../../asText";
import { computed } from "vue";
import { useWizard } from "../../stores/wizard";
import { t } from "../../text";

const wizard = useWizard();
/** Where the device is reached: host and port, the preset, or the serial port. */
function whereText(): string {
  if (wizard.attachmentKind === "network") {
    if (wizard.chosenPreset) return wizard.chosenPreset.label;
    return wizard.portNumber ? `${wizard.host.trim()}:${wizard.portNumber}` : wizard.host.trim();
  }
  if (wizard.attachmentKind === "tcp") {
    const mode = wizard.chosenTcpMode ? ` (${wizard.chosenTcpMode.label})` : "";
    return `${wizard.host.trim()}:${wizard.tcpPort ?? ""}${mode}`;
  }
  if (wizard.attachmentKind === "bluetooth") return "Bluetooth";
  return wizard.resource?.device ?? wizard.existingResource;
}

/** The telegram format of a meter as the listen step shows it: SML, D0 (IEC 62056-21). */
function formatText(format: string): string {
  if (format === "sml") return "SML";
  if (format === "d0") return "D0 (IEC 62056-21)";
  return format;
}

const rows = computed(() => [
  [t("wizard.summary.name"), wizard.name],
  [t("wizard.summary.type"), wizard.plugins.find((p) => p.id === wizard.pluginId)?.name ?? wizard.pluginId],
  [
    t("wizard.summary.port"),
    whereText(),
  ],
  [
    t("wizard.summary.line"),
    wizard.resource?.baudrate && wizard.existingResource === ""
      ? `${wizard.resource.baudrate} ${wizard.resource.bytesize}${wizard.resource.parity}${wizard.resource.stopbits}`
      : "",
  ],
  [t("wizard.summary.format"), formatText(asText(wizard.settings.format))],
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

<script setup lang="ts">
import { computed } from "vue";
import HelpLink from "../HelpLink.vue";
import NetworkFields from "../NetworkFields.vue";
import { PLUGIN_HELP } from "../../help/topics";
import { useWizard } from "../../stores/wizard";
import { t } from "../../text";

const wizard = useWizard();
const topic = computed(() => PLUGIN_HELP[wizard.plugin?.id ?? ""] ?? null);

const portBad = computed(() => wizard.port.trim() !== "" && wizard.tcpPort === null);
</script>

<template>
  <div>
    <h2>{{ t("wizard.tcp.title") }}</h2>
    <p class="help">{{ t("wizard.tcp.lead") }}</p>
    <template v-if="wizard.tcpModes.length > 1">
      <h3 id="tcp-mode-title">{{ t("wizard.tcp.mode_title") }}</h3>
      <div role="radiogroup" class="modes" aria-labelledby="tcp-mode-title">
        <label v-for="mode in wizard.tcpModes" :key="mode.key">
          <input
            type="radio"
            name="tcp-mode"
            :checked="wizard.tcpMode === mode.key"
            :data-test="`tcp-mode-${mode.key}`"
            @change="wizard.tcpMode = mode.key"
          />
          {{ mode.label }}
        </label>
      </div>
    </template>
    <NetworkFields
      v-model:host="wizard.host"
      v-model:port="wizard.port"
      v-model:username="wizard.username"
      v-model:password="wizard.password"
      :auth="false"
      :default-port="wizard.suggestedPort"
      :port-bad="portBad"
      :host-label="t('wizard.network.host')"
      :host-help="t('wizard.tcp.host_help')"
      access-help=""
    />
    <p class="help">{{ t("wizard.tcp.port_help") }} <HelpLink v-if="topic" :topic="topic" /></p>
    <p v-if="wizard.tcpConflict" class="note bad" role="alert" data-test="tcp-conflict">
      {{ t("wizard.tcp.conflict", { id: wizard.tcpConflict }) }}
    </p>
  </div>
</template>

<style scoped>
.modes {
  display: grid;
  gap: 10px;
  margin: 8px 0 16px;
}
.modes label {
  display: flex;
  gap: 8px;
  align-items: center;
  font-weight: 400;
}
.modes input {
  width: auto;
}
</style>

<script setup lang="ts">
import { computed } from "vue";
import NetworkFields from "../NetworkFields.vue";
import { useWizard } from "../../stores/wizard";
import { t } from "../../text";

const wizard = useWizard();

const presets = computed(() => wizard.attachment?.presets ?? []);
const portBad = computed(() => wizard.port.trim() !== "" && wizard.portNumber === null);
</script>

<template>
  <div>
    <template v-if="presets.length > 1">
      <h2>{{ t("wizard.network.preset_title") }}</h2>
      <p class="help">{{ t("wizard.network.preset_lead") }}</p>
      <div role="radiogroup" class="presets" :aria-label="t('wizard.network.preset_title')">
        <label v-for="item in presets" :key="item.key">
          <input
            type="radio"
            name="preset"
            :checked="wizard.preset === item.key"
            :data-test="`preset-${item.key}`"
            @change="wizard.preset = item.key"
          />
          {{ item.label }}
        </label>
      </div>
    </template>
    <template v-else>
      <h2>{{ t("wizard.network.title") }}</h2>
      <p class="help">{{ t("wizard.network.lead") }}</p>
      <NetworkFields
        v-model:host="wizard.host"
        v-model:port="wizard.port"
        v-model:username="wizard.username"
        v-model:password="wizard.password"
        :auth="wizard.attachment?.auth === true"
        :default-port="wizard.attachment?.default_port ?? null"
        :port-bad="portBad"
        :host-label="t('wizard.network.host')"
        :host-help="t('wizard.network.host_help')"
        :access-help="t('wizard.network.access_help')"
      />
    </template>
  </div>
</template>

<style scoped>
.presets {
  display: grid;
  gap: 10px;
  margin: 12px 0;
}
.presets label {
  display: flex;
  gap: 8px;
  align-items: center;
  font-weight: 400;
}
.presets input {
  width: auto;
}
</style>

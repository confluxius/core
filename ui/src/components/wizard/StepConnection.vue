<script setup lang="ts">
import { computed } from "vue";
import { useWizard, variantName, type AttachmentKind } from "../../stores/wizard";
import { t } from "../../text";
import StepNetwork from "./StepNetwork.vue";
import StepPort from "./StepPort.vue";
import StepTcp from "./StepTcp.vue";

const wizard = useWizard();

const kinds = computed(() => wizard.attachment?.kinds ?? []);

function choose(kind: AttachmentKind): void {
  wizard.attachmentKind = kind;
  wizard.resource = null;
  wizard.existingResource = "";
  // a profile the person chose in the profile step stays; its variant follows the way of connecting
  // and a plugin with a single profile and no profile step has that one for every way
  const profiles = wizard.plugin?.profiles ?? [];
  const chosen = wizard.setup?.steps.includes("profile")
    ? profiles.find((p) => p.key === wizard.profile)
    : profiles.length === 1
      ? profiles[0]
      : undefined;
  wizard.profile = chosen?.key ?? "";
  wizard.variant = chosen ? variantName(chosen, kind) : "";
  wizard.host = "";
  wizard.port = "";
  wizard.tcpMode = "";
  wizard.tcpConflict = "";
  wizard.password = "";
  wizard.username = "";
  wizard.testResult = null;
  wizard.listenResult = null;
  wizard.preset = "";
  if (kind === "tcp") wizard.selectDefaultMode();
}
</script>

<template>
  <div>
    <template v-if="kinds.length > 1">
      <h2>{{ t("wizard.connection.title") }}</h2>
      <p class="help">{{ t("wizard.connection.lead") }}</p>
      <div role="radiogroup" class="kinds" :aria-label="t('wizard.connection.title')">
        <label v-for="kind in kinds" :key="kind">
          <input
            type="radio"
            name="attachment"
            :checked="wizard.attachmentKind === kind"
            :data-test="`attachment-${kind}`"
            @change="choose(kind)"
          />
          {{ t(`wizard.connection.kind.${kind}`) }}
        </label>
      </div>
    </template>
    <StepNetwork v-if="wizard.attachmentKind === 'network'" />
    <StepTcp v-else-if="wizard.attachmentKind === 'tcp'" />
    <StepPort v-else-if="wizard.attachmentKind === 'serial' || wizard.attachmentKind === 'serial_stream'" />
  </div>
</template>

<style scoped>
.kinds {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin: 12px 0 18px;
}
.kinds label {
  display: flex;
  gap: 8px;
  align-items: center;
  font-weight: 400;
}
.kinds input {
  width: auto;
}
</style>

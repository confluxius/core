<script setup lang="ts">
import BusySpinner from "../components/BusySpinner.vue";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import StepAddress from "../components/wizard/StepAddress.vue";
import StepProfile from "../components/wizard/StepProfile.vue";
import StepProfileCheck from "../components/wizard/StepProfileCheck.vue";
import StepBluetooth from "../components/wizard/StepBluetooth.vue";
import StepConnection from "../components/wizard/StepConnection.vue";
import StepForm from "../components/wizard/StepForm.vue";
import StepKind from "../components/wizard/StepKind.vue";
import StepListen from "../components/wizard/StepListen.vue";
import StepMulticast from "../components/wizard/StepMulticast.vue";
import StepName from "../components/wizard/StepName.vue";
import StepSummary from "../components/wizard/StepSummary.vue";
import StepTest from "../components/wizard/StepTest.vue";
import HelpLink from "../components/HelpLink.vue";
import WizardFrame from "../components/WizardFrame.vue";
import { visibleFields } from "../components/fieldVisibility";
import { PLUGIN_HELP } from "../help/topics";
import { useHelp } from "../stores/help";
import { useWizard, type CreateOutcome } from "../stores/wizard";
import { t, translateError, translateIssue } from "../text";

const wizard = useWizard();
const router = useRouter();
const failure = ref<string[] | null>(null);

/* before the help watcher below reads the plugin: the store keeps the last device when the wizard is left by the nav rail */
wizard.reset();

onMounted(async () => {
  await Promise.all([wizard.loadPlugins(), wizard.loadPorts()]);
});

const help = useHelp();
const pluginTopic = computed(() => PLUGIN_HELP[wizard.plugin?.id ?? ""] ?? null);
watch(pluginTopic, (topic) => help.setContext(topic), { immediate: true });
onBeforeUnmount(() => help.setContext(null));

const key = computed(() => wizard.steps[wizard.step] ?? "kind");

/** What the person sees in the step bar: the plugin's own title for its form steps. */
const labels = computed(() =>
  wizard.steps.map((s) => (s.startsWith("form:") ? (wizard.formStep(s)?.title ?? s) : t(`wizard.step.${s}`))),
);

function requiredMissing(): boolean {
  const declared = wizard.formStep(key.value);
  if (!declared) return false;
  return visibleFields(declared.fields, wizard.settings).some((f) => {
    if (!f.required || f.default !== null && f.default !== undefined) return false;
    const value = wizard.settings[f.name];
    return value === undefined || value === null || value === "";
  });
}

/** The connection step is complete for the way the device is attached. */
function connectionReady(): boolean {
  if (wizard.attachmentKind === "") return false;
  if (wizard.attachmentKind === "tcp") return wizard.tcpReady && wizard.tcpConflict === "";
  if (wizard.attachmentKind === "multicast" || wizard.attachmentKind === "bluetooth") return true;
  if (wizard.attachmentKind === "network") {
    if (wizard.attachment?.presets.length) return wizard.preset !== "";
    return wizard.host.trim() !== "" && wizard.portNumber !== null;
  }
  if (wizard.lineAdjustable && wizard.resource?.baudrate === undefined) return false;
  return Boolean(wizard.resource?.device);
}

/** A meter was heard, or at a multicast connection one was chosen or its serial typed; over
 * Bluetooth a battery was chosen or typed. */
function meterChosen(): boolean {
  if (wizard.attachmentKind === "bluetooth") return wizard.batteryReady;
  if (wizard.attachmentKind === "multicast") return wizard.address !== null && String(wizard.address) !== "";
  return wizard.listenResult?.found != null;
}

const canNext = computed(() => {
  if (key.value.startsWith("form:")) return !requiredMissing();
  switch (key.value) {
    case "connection":
      return connectionReady();
    case "detect":
      return meterChosen();
    case "address":
      return wizard.address !== null && String(wizard.address).trim() !== "" && wizard.addressHolder === null;
    case "test":
      // an unverified profile has a check step after the test: it tells why a failed test failed
      // (silent at night, wrong series) and offers to create the device anyway
      return wizard.testResult?.ok === true || wizard.testResult?.profile_check?.required === true;
    case "profile":
      return wizard.profile !== "";
    case "name":
      return wizard.name.trim() !== "";
    default:
      return true;
  }
});

/** Leaving the connection step of a tcp device: is a resource at this host and port there already?
 * Another way of using it is a conflict; the person stays and changes the entry. */
async function goNext(): Promise<void> {
  if (key.value === "connection" && wizard.attachmentKind === "tcp") {
    await wizard.matchTcpResource();
    if (wizard.tcpConflict !== "" || wizard.error) return;
  }
  if (key.value === "connection" && wizard.attachmentKind === "network") {
    await wizard.matchHttpResource();
    if (wizard.error) return;
  }
  wizard.next();
}

function cancel(): void {
  wizard.reset();
  void router.push({ name: "devices" });
}

function reasons(outcome: Exclude<CreateOutcome, { ok: true }>): string[] {
  switch (outcome.kind) {
    case "stale":
      return [t("wizard.create.stale")];
    case "invalid":
      return outcome.issues.map((i) => translateIssue(i).message);
    case "failed":
      if (outcome.code === "resource_unavailable") return [t("wizard.create.port_failed")];
      if (outcome.code?.startsWith("device_profile_")) return [t(`wizard.create.${outcome.code}`)];
      return [t("wizard.create.start_failed")];
    default:
      return [translateError({ code: outcome.error.code, params: outcome.error.params, message: outcome.error.message })];
  }
}

async function create(): Promise<void> {
  failure.value = null;
  const outcome = await wizard.create();
  if (outcome.ok) {
    await router.push({ name: "devices", query: { added: outcome.id, state: outcome.state } });
    wizard.reset();
    return;
  }
  failure.value = reasons(outcome);
}
</script>

<template>
  <div class="add-device">
    <h1>{{ t("wizard.title") }}</h1>
    <p class="lead">{{ t("wizard.lead") }}</p>
    <p v-if="pluginTopic" class="device-help"><HelpLink :topic="pluginTopic" /></p>
    <WizardFrame
      :steps="wizard.steps"
      :labels="labels"
      :current="wizard.step"
      :busy="wizard.busy"
      :can-next="canNext"
      :wide="key === 'kind'"
      @back="failure = null; wizard.back()"
      @next="goNext"
      @cancel="cancel"
    >
      <p v-if="wizard.error && key !== 'summary'" class="note bad" role="alert" data-test="wizard-error">
        {{ translateError({ code: wizard.error.code, params: wizard.error.params, message: wizard.error.message }) }}
      </p>
      <StepKind v-if="key === 'kind'" />
      <StepProfile v-else-if="key === 'profile'" />
      <StepConnection v-else-if="key === 'connection'" />
      <StepMulticast v-else-if="key === 'detect' && wizard.attachmentKind === 'multicast'" />
      <StepBluetooth v-else-if="key === 'detect' && wizard.attachmentKind === 'bluetooth'" />
      <StepListen v-else-if="key === 'detect'" :key="wizard.resource?.device" />
      <StepForm v-else-if="key.startsWith('form:')" :step="key" />
      <StepAddress v-else-if="key === 'address'" />
      <StepTest v-else-if="key === 'test'" />
      <StepProfileCheck v-else-if="key === 'check'" />
      <StepName v-else-if="key === 'name'" />
      <template v-else-if="key === 'summary'">
        <StepSummary />
        <div v-if="failure" class="note bad" role="alert" data-test="create-error">
          <p v-for="line in failure" :key="line">{{ line }}</p>
        </div>
      </template>
      <template #final>
        <button v-if="key === 'summary'" class="btn primary" type="button" :disabled="wizard.busy" data-test="create" @click="create">
          <BusySpinner v-if="wizard.busy" small />
          {{ t("wizard.create.button") }}
        </button>
      </template>
    </WizardFrame>
  </div>
</template>

<style scoped>
.device-help {
  margin: -12px 0 18px;
  font-size: 12.5px;
  color: var(--fg-dim);
}
</style>

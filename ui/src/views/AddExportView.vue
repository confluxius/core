<script setup lang="ts">
import { openOf } from "../eventTarget";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import BusySpinner from "../components/BusySpinner.vue";
import ChoiceRow from "../components/exports/ChoiceRow.vue";
import NetworkFields from "../components/NetworkFields.vue";
import SchemaForm from "../components/SchemaForm.vue";
import WizardFrame from "../components/WizardFrame.vue";
import { useDevices } from "../stores/devices";
import { exportDevices, useExports } from "../stores/exports";
import { EXPORT_STEPS, useExportWizard } from "../stores/exportWizard";
import { t } from "../text";

const wizard = useExportWizard();
const exports = useExports();
const devices = useDevices();
const router = useRouter();
const advancedOpen = ref(false);

wizard.reset();
onMounted(() => {
  devices.start();
  void exports.loadPlugins();
});
onBeforeUnmount(() => {
  wizard.reset();
  devices.stop();
});

const key = computed(() => EXPORT_STEPS[wizard.step] ?? "kind");
const labels = computed(() => EXPORT_STEPS.map((s) => t(`exports.step.${s}`)));
const shownDevices = computed(() => exportDevices());
// the wizard knows a target at a broker and one at a server; the pages of others use the full list
const offered = computed(() =>
  exports.plugins.filter((p) => ["broker", "server"].includes(p.setup?.attachment.kinds.join() ?? "")),
);
/** Where a text speaks of the broker, a server has its own. */
const own = (key: string) => t(wizard.server ? `${key}.server` : key);
const problem = (name: string | null) => t(`exports.test.problem.${wizard.server ? "server." : ""}${name}`);
const tested = computed(() => wizard.testResult?.ok === true);
const canNext = computed(() => key.value !== "connection" || (wizard.connectionComplete && tested.value));

watch(key, (step) => {
  if (step === "send") void wizard.readDevices();
});

// a part that is gone comes back closed
watch(
  () => wizard.hasAdvanced,
  (there) => {
    if (!there) advancedOpen.value = false;
  },
);

// a finding at a field that is folded away would not be seen
watch(
  () => wizard.fieldErrors,
  (errors) => {
    if (wizard.fieldsOf("advanced").some((f) => errors[f.name])) advancedOpen.value = true;
  },
);

function cancel(): void {
  wizard.reset();
  void router.push("/exporte");
}

async function create(): Promise<void> {
  const id = await wizard.create();
  if (id !== null) await router.push(`/exporte/ziel/${encodeURIComponent(id)}`);
}
</script>

<template>
  <div class="add-export">
    <h1>{{ t("exports.add.title") }}</h1>
    <p class="lead">{{ t("exports.add.lead") }}</p>
    <WizardFrame
      :steps="EXPORT_STEPS"
      :labels="labels"
      :current="wizard.step"
      :busy="wizard.busy || wizard.testing"
      :can-next="canNext"
      @back="wizard.failure = []; wizard.step -= 1"
      @next="wizard.step += 1"
      @cancel="cancel"
    >
      <template v-if="key === 'kind'">
        <h2>{{ t("exports.kind.title") }}</h2>
        <div class="cards">
          <button
            v-for="item in offered"
            :key="item.id"
            class="card"
            type="button"
            :data-test="`export-kind-${item.id}`"
            @click="advancedOpen = false; wizard.choosePlugin(item.id)"
          >
            <b>{{ item.name }}</b>
            <span v-if="item.description">{{ item.description }}</span>
          </button>
        </div>
      </template>

      <template v-else-if="key === 'connection'">
        <h2>{{ own("exports.connection.title") }}</h2>
        <div class="field">
          <label for="export-name">{{ t("exports.name") }}</label>
          <input id="export-name" v-model="wizard.name" maxlength="80" autocomplete="off" data-test="export-name" />
          <span class="help">{{ t("exports.name.help") }}</span>
        </div>
        <NetworkFields
          v-model:host="wizard.host"
          v-model:port="wizard.port"
          v-model:username="wizard.username"
          v-model:password="wizard.password"
          :auth="!wizard.server && wizard.plugin?.setup?.attachment.auth === true"
          :default-port="wizard.defaultPort"
          :port-bad="wizard.port.trim() !== '' && wizard.portNumber === null"
          :host-label="own('exports.host')"
          :host-help="own('exports.host.help')"
          :access-help="t('exports.access.help')"
          :host-error="wizard.fieldErrors.host"
        />
        <p v-if="wizard.passwordWithoutUser" class="err" role="alert">{{ t("exports.password_without_user") }}</p>
        <div class="settings">
          <SchemaForm
            :fields="wizard.fieldsOf('target')"
            :model-value="wizard.settings"
            :errors="wizard.fieldErrors"
            @update:model-value="wizard.setSettings($event)"
          />
        </div>
        <details
          v-if="wizard.hasAdvanced"
          class="settings"
          data-test="export-advanced"
          :open="advancedOpen"
          @toggle="advancedOpen = openOf($event)"
        >
          <summary>{{ t("exports.advanced") }}</summary>
          <SchemaForm
            :fields="wizard.fieldsOf('advanced')"
            :model-value="wizard.settings"
            :errors="wizard.fieldErrors"
            @update:model-value="wizard.setSettings($event)"
          />
        </details>

        <div class="test">
          <button
            class="btn"
            type="button"
            :disabled="wizard.testing || !wizard.testable"
            data-test="test-broker"
            @click="wizard.runTest()"
          >
            {{ t("exports.test") }}
          </button>
          <p v-if="wizard.testing" class="help" role="status" data-test="testing">
            <BusySpinner small /> {{ t("exports.test.running") }}
          </p>
          <p v-else-if="tested" class="note ok" role="status" data-test="test-ok">{{ own("exports.test.ok") }}</p>
          <template v-else-if="wizard.testResult">
            <p class="note bad" role="alert" data-test="test-problem">
              {{ problem(wizard.testResult.problem) }}
            </p>
            <p class="help">{{ own("exports.test.anyway.help") }}</p>
            <button
              class="btn"
              type="button"
              :disabled="!wizard.connectionComplete"
              data-test="anyway"
              @click="wizard.step += 1"
            >
              {{ t("exports.test.anyway") }}
            </button>
          </template>
        </div>
        <div v-if="wizard.failure.length" class="note bad" role="alert" data-test="create-failure">
          <p v-for="line in wizard.failure" :key="line">{{ line }}</p>
        </div>
      </template>

      <template v-else>
        <h2>{{ t("exports.send.title") }}</h2>
        <p class="help">{{ t("exports.send.lead") }}</p>
        <p v-if="wizard.server" class="help">{{ t("exports.delivery.recorded_only") }}</p>
        <label class="switch">
          <input v-model="wizard.newDevices" type="checkbox" data-test="new-devices" />
          <span>{{ t("exports.new_devices") }}</span>
        </label>
        <p v-if="wizard.devicesState === 'loading'" class="help" role="status" data-test="devices-loading">
          <BusySpinner small /> {{ t("exports.send.loading") }}
        </p>
        <div v-else-if="wizard.devicesState === 'failed'" class="note bad" role="alert" data-test="devices-failed">
          <p>{{ t("exports.send.failed") }}</p>
          <button class="btn" type="button" data-test="devices-retry" @click="wizard.readDevices()">
            {{ t("exports.send.retry") }}
          </button>
        </div>
        <ul v-else class="list">
          <li v-for="device in shownDevices" :key="device.uid">
            <ChoiceRow
              :id="device.uid"
              :label="device.name"
              :detail="device.group"
              :own="devices.entitiesOf(device.uid)"
              :model-value="wizard.choiceOf(device.uid)"
              @update:model-value="wizard.picks = { ...wizard.picks, [device.uid]: $event }"
            />
          </li>
        </ul>
        <div v-if="wizard.failure.length" class="note bad" role="alert" data-test="create-failure">
          <p v-for="line in wizard.failure" :key="line">{{ line }}</p>
        </div>
      </template>

      <template #final>
        <button
          v-if="key === 'send'"
          class="btn primary"
          type="button"
          :disabled="wizard.busy || wizard.devicesState !== 'ready'"
          data-test="create-export"
          @click="create"
        >
          <BusySpinner v-if="wizard.busy" small />
          {{ t("exports.save") }}
        </button>
      </template>
    </WizardFrame>
  </div>
</template>

<style scoped>
.add-export {
  max-width: 48rem;
}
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
.card:hover {
  border-color: var(--accent);
}
.card span {
  font-size: 12.5px;
  color: var(--fg-dim);
}
.field,
.settings,
.test {
  margin-top: 14px;
}
.switch {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-top: 10px;
}
.switch input {
  width: 1.1rem;
  height: 1.1rem;
  min-width: 0;
  margin: 0;
}
.list {
  list-style: none;
  padding: 0;
  margin: 12px 0;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-2);
}
.list li {
  padding: 10px 14px;
}
.list li + li {
  border-top: 1px solid var(--line);
}
</style>

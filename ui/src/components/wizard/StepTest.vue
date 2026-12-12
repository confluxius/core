<script setup lang="ts">
import BusySpinner from "../BusySpinner.vue";
import { computed, onMounted } from "vue";
import { useWizard } from "../../stores/wizard";
import { rolesFromTest } from "../roles";
import { t } from "../../text";
import type { TestEntity } from "../../api/types";
import { testValue } from "../../stores/display";
import { shownValue } from "../shownValue";

const wizard = useWizard();
/** A value of the test as the device page writes it: named codes, yes/no, number format. */
function shownTest(entity: TestEntity): string {
  const value = testValue(entity, t);
  return value ? shownValue(value) : "–";
}

const skipped = computed(() => wizard.existingResource !== "");
const result = computed(() => wizard.testResult);
const profile = computed(() => {
  const plugin = wizard.plugins.find((p) => p.id === wizard.pluginId);
  return plugin?.profiles?.find((p) => p.key === wizard.profile);
});
/** Only an inverter (solar power) is expected to be silent at night; a network device always
 * answers, and its test failing has another reason. */
const quietAtNight = computed(() => wizard.attachmentKind !== "network" && profile.value?.produces_pv === true);
const identity = computed(() => (result.value?.identity ?? null) as Record<string, string | null> | null);
/** What does not fit between the device and the chosen class. A firmware the profile cannot read
 * is no reason to warn: most devices give it in a form no profile knows. */
const WARNED = ["model_mismatch", "firmware_out_of_range"];
const warnings = computed(() => {
  const checks = (result.value?.identity as { checks?: string[] } | null | undefined)?.checks ?? [];
  return WARNED.filter((code) => checks.includes(code));
});

async function run(): Promise<void> {
  await wizard.runTest();
  const answer = wizard.testResult;
  if (!answer?.ok) return;
  wizard.roles = rolesFromTest(answer.entities);
}

onMounted(() => {
  if (!skipped.value && !wizard.testResult) void run();
  // the name of the kind of device, and on a bus its address: "Eastron-Zähler (SDM) 2"
  if (!wizard.name) wizard.name = `${wizard.plugin?.name ?? ""} ${wizard.address ?? ""}`.trim();
});
</script>

<template>
  <div>
    <h2>{{ t("wizard.test.title") }}</h2>
    <p v-if="wizard.httpShared" class="note" data-test="http-shared">
      {{ t("wizard.network.shared", { id: wizard.httpShared }) }}
    </p>
    <p v-if="wizard.checkImpossible" class="note bad" role="alert" data-test="test-unverified-busy">
      {{ t("wizard.test.unverified_busy") }}
    </p>
    <p v-else-if="skipped" class="note" data-test="test-skipped">{{ t("wizard.test.skipped") }}</p>
    <p v-else-if="wizard.busy" class="help working" role="status" data-test="testing">
      <BusySpinner />{{ t("wizard.test.running") }}
    </p>
    <template v-else-if="result?.ok">
      <p>{{ t("wizard.test.ok") }}</p>
      <dl v-if="identity" data-test="identity">
        <dt>{{ t("wizard.test.model") }}</dt>
        <dd>{{ identity.model }}</dd>
        <template v-if="identity.firmware">
          <dt>{{ t("wizard.test.firmware") }}</dt>
          <dd>{{ identity.firmware }}</dd>
        </template>
        <template v-if="identity.serial">
          <dt>{{ t("wizard.test.serial") }}</dt>
          <dd>{{ identity.serial }}</dd>
        </template>
        <template v-if="profile">
          <dt>{{ t("wizard.test.profile") }}</dt>
          <dd>{{ profile.manufacturer }} {{ profile.model }}</dd>
        </template>
      </dl>
      <p
        v-for="code in warnings"
        :key="code"
        class="note warn"
        role="status"
        :data-test="`identity-warning-${code}`"
      >
        {{ t(`wizard.test.check.${code}`) }}
      </p>
      <ul class="values" data-test="test-values">
        <li v-for="entity in result.entities" :key="entity.point">
          <span>{{ entity.name_text ?? entity.point }}</span>
          <b class="data">{{ shownTest(entity) }}</b>
        </li>
      </ul>
    </template>
    <div v-else-if="result" data-test="test-failed">
      <p>{{ t("wizard.test.failed") }}</p>
      <p v-if="result.problem" class="note bad" role="alert" data-test="test-problem">
        {{ t(`wizard.test.problem.${result.problem}`) }}
      </p>
      <p v-if="quietAtNight" class="help" data-test="test-night">{{ t("wizard.test.night") }}</p>
      <div class="row">
        <button class="btn" type="button" data-test="retry-test" @click="run()">{{ t("wizard.test.retry") }}</button>
        <button
          v-if="wizard.attachmentKind !== 'network' && !result.profile_check"
          class="btn"
          type="button"
          data-test="create-anyway"
          @click="wizard.next()"
        >
          {{ t("wizard.test.anyway") }}
        </button>
      </div>
    </div>
    <p v-else-if="wizard.error" class="help">{{ t("wizard.test.error") }}</p>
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
}
.values {
  list-style: none;
  padding: 0;
  display: grid;
  gap: 6px;
}
.values li {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  border-bottom: 1px solid var(--line);
  padding: 4px 0;
}
.row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
</style>

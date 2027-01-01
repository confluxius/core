<script setup lang="ts">
import { textsOf } from "../../guards";
import BusySpinner from "../BusySpinner.vue";
import { computed, onMounted } from "vue";
import { useWizard } from "../../stores/wizard";
import { rolesFromTest } from "../roles";
import { t } from "../../text";
import type { TestEntity } from "../../api/types";
import { testValue } from "../../stores/display";
import { shownValue } from "../shownValue";
import { radioFix } from "../bluetoothText";

const wizard = useWizard();
/** A value of the test as the device page writes it: named codes, yes/no, number format. */
function shownTest(entity: TestEntity): string {
  const value = testValue(entity, t);
  return value ? shownValue(value) : "–";
}

const result = computed(() => wizard.testResult);
/** The problems whose plain text speaks of a bus or a network. */
const BATTERY_PROBLEMS: ReadonlySet<string> = new Set(["timeout", "not_a_device", "unreachable"]);
/** Which variant of the text of a problem fits the connection; "" for the plain one. A silent
 * device on a new serial line often has other line settings; on a line in use they are right. */
function problemVariant(problem: string): string {
  if (wizard.attachmentKind === "bluetooth") return BATTERY_PROBLEMS.has(problem) ? "_bluetooth" : "";
  if (wizard.attachmentKind === "tcp" && problem === "not_a_device") return "_unit";
  if (wizard.attachmentKind !== "serial" || problem !== "timeout") return "";
  return wizard.existingResource ? "_shared" : "_serial";
}
/** The text of why the test failed. */
const problemText = computed(() => {
  const problem = result.value?.problem;
  const fix = problem ? radioFix(problem) : "";
  if (fix) {
    const reason = t(`error.${problem}`);
    return `${reason} ${fix}`;
  }
  return problem ? t(`wizard.test.problem.${problem}${problemVariant(problem)}`) : "";
});
/** The devices that use the connection now (the name of the connection may be that of one that
 * was removed since); empty when they are not known. */
const sharedWith = computed(() => [...new Set(wizard.takenAddresses.map((taken) => taken.title))]);
/** The note on the shared connection; its verb follows how many devices read over it. */
const sharedText = computed(() => {
  const devices = sharedWith.value;
  if (devices.length === 0) return t("wizard.test.shared_any");
  const key = devices.length === 1 ? "wizard.test.shared" : "wizard.test.shared_many";
  return t(key, { devices: devices.join(", ") });
});
const profile = computed(() => {
  const plugin = wizard.plugins.find((p) => p.id === wizard.pluginId);
  return plugin?.profiles?.find((p) => p.key === wizard.profile);
});
/** Only an inverter (solar power) is expected to be silent at night; a network device always
 * answers, and its test failing has another reason. */
const quietAtNight = computed(() => wizard.attachmentKind !== "network" && profile.value?.produces_pv === true);
const identity = computed(() => result.value?.identity ?? null);
/** "Create anyway" after a failed test: not for a network device (its test failing has another
 * reason), and for an unverified profile only at a connection a running device uses already: that
 * connection works, so the device itself is silent (at night) or its address is wrong. */
const anyway = computed(
  () => wizard.attachmentKind !== "network" && (!result.value?.profile_check || wizard.existingResource !== ""),
);
/** What does not fit between the device and the chosen class. A firmware the profile cannot read
 * is no reason to warn: most devices give it in a form no profile knows. */
const WARNED = ["model_mismatch", "firmware_out_of_range"];
const warnings = computed(() => {
  const checks = textsOf(result.value?.identity?.checks);
  return WARNED.filter((code) => checks.includes(code));
});

async function run(): Promise<void> {
  await wizard.runTest();
  const answer = wizard.testResult;
  if (!answer?.ok) return;
  wizard.roles = rolesFromTest(answer.entities);
}

onMounted(() => {
  if (!wizard.testResult) void run();
  // the name of the kind of device, and on a bus its address: "Eastron-Zähler (SDM) 2"
  // the address of a multicast device is its serial number: the name gets the last four digits
  // only, because it goes into the id, the log and the messages that leave the house
  if (wizard.attachmentKind === "bluetooth") {
    wizard.name ||= wizard.batteryName;
    return;
  }
  const address = String(wizard.address ?? "");
  const shown = wizard.attachmentKind === "multicast" ? address.slice(-4) : address;
  wizard.name ||= `${wizard.plugin?.name ?? ""} ${shown}`.trim();
});
</script>

<template>
  <div>
    <h2>{{ t("wizard.test.title") }}</h2>
    <p v-if="wizard.httpShared" class="note" data-test="http-shared">
      {{ t("wizard.network.shared", { id: wizard.httpShared }) }}
    </p>
    <p v-if="wizard.existingResource" class="note" data-test="test-shared">
      {{ sharedText }}
    </p>
    <p v-if="wizard.busy" class="help working" role="status" data-test="testing">
      <BusySpinner />{{ t("wizard.test.running") }}
    </p>
    <template v-else-if="result?.ok">
      <p>{{ t(wizard.plugin?.kind === "service" ? "wizard.test.ok_service" : "wizard.test.ok") }}</p>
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
      <p v-for="text in result.hint_texts ?? []" :key="text" class="note" role="status" data-test="test-hint">
        {{ text }}
      </p>
      <ul class="values" data-test="test-values">
        <li v-for="entity in result.entities" :key="entity.point">
          <span>{{ entity.name_text ?? entity.point }}</span>
          <b class="data">{{ shownTest(entity) }}</b>
        </li>
      </ul>
    </template>
    <div v-else-if="result" data-test="test-failed">
      <!-- the reason says it all; without one the plain fact stands alone -->
      <p v-if="problemText" class="note bad" role="alert" data-test="test-problem">{{ problemText }}</p>
      <p v-else class="note bad" role="alert">{{ t("wizard.test.failed") }}</p>
      <p v-if="quietAtNight" class="help" data-test="test-night">{{ t("wizard.test.night") }}</p>
      <div class="row">
        <button class="btn" type="button" data-test="retry-test" @click="run()">{{ t("wizard.test.retry") }}</button>
        <button
          v-if="anyway"
          class="btn"
          type="button"
          data-test="create-anyway"
          @click="wizard.createAnyway()"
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

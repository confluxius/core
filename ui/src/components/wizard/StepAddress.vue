<script setup lang="ts">
import { fieldValue } from "../../eventTarget";
import BusySpinner from "../BusySpinner.vue";
import HelpLink from "../HelpLink.vue";
import { PLUGIN_HELP } from "../../help/topics";
import { computed, onMounted, ref } from "vue";
import { useSession } from "../../stores/session";
import { useWizard } from "../../stores/wizard";
import { t } from "../../text";

const wizard = useWizard();
const topic = computed(() => PLUGIN_HELP[wizard.plugin?.id ?? ""] ?? null);
const session = useSession();
/** A tcp device has a unit id, not an address on a bus the platform could ask. */
const tcp = computed(() => wizard.attachmentKind === "tcp");
/** The address in the field is the factory one that the profile suggests. */
const suggested = computed(() => wizard.suggestedAddress !== null && wizard.address === wizard.suggestedAddress);

onMounted(() => void wizard.loadTakenAddresses());

const LAST_ADDRESS = 8;
const querying = ref(false);
const queried = ref(false);
const found = ref<number[]>([]);

function onInput(event: Event): void {
  const text = fieldValue(event).trim();
  const parsed = Number(text);
  if (text === "") wizard.address = null;
  else wizard.address = Number.isInteger(parsed) ? parsed : text;
}

/** Asks every address of the bus once. Only on an explicit click: this sends on the bus. */
async function queryBus(): Promise<void> {
  querying.value = true;
  queried.value = false;
  found.value = [];
  try {
    for (let address = 1; address <= LAST_ADDRESS; address += 1) {
      const body = { ...wizardBody(), address };
      try {
        const answer = await session.api.send<{ ok: boolean }>("POST", "/api/v1/setup/test", body);
        if (answer.ok) found.value = [...found.value, address];
      } catch {
        // an address that does not answer is not an error here
      }
    }
  } finally {
    querying.value = false;
    queried.value = true;
  }
  const [only] = found.value;
  if (found.value.length === 1 && only !== undefined) wizard.address = only;
}

function wizardBody(): Record<string, unknown> {
  const body: Record<string, unknown> = {
    plugin: wizard.pluginId,
    resource: wizard.resource,
    settings: wizard.settings,
  };
  if (wizard.profile) body.profile = wizard.profile;
  if (wizard.variant) body.variant = wizard.variant;
  return body;
}
</script>

<template>
  <div>
    <h2>{{ t(tcp ? "wizard.address.unit_title" : "wizard.address.title") }}</h2>
    <p class="help">{{ t(tcp ? "wizard.address.unit_lead" : "wizard.address.lead") }}</p>
    <div class="field">
      <label for="wizard-address">{{ t(tcp ? "wizard.address.unit_label" : "wizard.address.label") }}</label>
      <input
        id="wizard-address"
        inputmode="numeric"
        autocomplete="off"
        :value="wizard.address ?? ''"
        data-test="address-input"
        @input="onInput"
      />
      <span class="help"
        >{{ t(tcp ? "wizard.address.unit_help" : "wizard.address.help") }} <HelpLink v-if="topic" :topic="topic"
      /></span>
      <span v-if="suggested" class="help" data-test="address-suggested">{{ t("wizard.address.suggested") }}</span>
    </div>
    <p v-if="wizard.addressHolder" class="note bad" data-test="address-taken">
      {{
        t(tcp ? "wizard.address.taken_unit" : "wizard.address.taken", {
          address: wizard.addressHolder.address,
          device: wizard.addressHolder.title,
        })
      }}
    </p>
    <div v-if="!tcp && wizard.existingResource === ''" class="query">
      <p class="note warn" data-test="bus-warning">{{ t("wizard.address.bus_warning") }}</p>
      <button class="btn" type="button" :disabled="querying" data-test="query-bus" @click="queryBus">
        <BusySpinner v-if="querying" small />
        {{ querying ? t("wizard.address.querying") : t("wizard.address.query") }}
      </button>
      <div v-if="queried" data-test="bus-found">
        <p v-if="found.length > 0">
          {{ t("wizard.address.found") }}
          <button v-for="address in found" :key="address" class="btn small" type="button" @click="wizard.address = address">
            {{ address }}
          </button>
        </p>
        <p v-else class="help">{{ t("wizard.address.none") }}</p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.query {
  margin-top: 18px;
  display: grid;
  gap: 10px;
  justify-items: start;
}
</style>

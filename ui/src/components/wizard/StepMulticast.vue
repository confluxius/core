<script setup lang="ts">
import BusySpinner from "../BusySpinner.vue";
import { computed, onMounted, ref } from "vue";
import { useWizard } from "../../stores/wizard";
import { t } from "../../text";

const wizard = useWizard();

const items = computed(() => wizard.multicastResult?.items ?? []);
// coming back to this step: a serial typed before is shown again in the field
const kept = wizard.address === null ? "" : String(wizard.address);
const kept_typed = kept !== "" && !(wizard.multicastResult?.items ?? []).some((i) => i.address === kept);
const manual = ref(kept_typed);
const typed = ref(kept_typed ? kept : "");
const answered = computed(() => wizard.multicastResult !== null);
const failed = computed(() => !answered.value && !wizard.busy && wizard.error !== null);
const none = computed(() => answered.value && items.value.length === 0);
const showField = computed(() => manual.value || none.value || failed.value);
const MAX_SERIAL = 0xffffffff; // the packets carry it in 32 bits
const serialBad = computed(() => {
  if (typed.value === "") return false;
  const serial = Number(typed.value);
  return !/^\d{1,10}$/.test(typed.value) || serial === 0 || serial > MAX_SERIAL;
});

/** The serial never shows in full: the last four digits tell the meters apart. */
function tail(serial: string): string {
  return serial.slice(-4);
}

function choose(serial: string): void {
  typed.value = "";
  manual.value = false;
  wizard.address = serial;
}

function type(value: string): void {
  typed.value = value.trim();
  wizard.address = typed.value !== "" && !serialBad.value ? String(Number(typed.value)) : null;
}

function openField(): void {
  manual.value = true;
  wizard.address = null;
}

async function listen(): Promise<void> {
  await wizard.listenMulticast();
  // a serial that is one of the senders is chosen in the list, not typed
  if (items.value.some((i) => i.address === wizard.address)) {
    typed.value = "";
    manual.value = false;
  }
}

async function run(): Promise<void> {
  wizard.address = null;
  typed.value = "";
  await listen();
}

onMounted(() => {
  if (!wizard.multicastResult) void listen();
});
</script>

<template>
  <div>
    <h2>{{ t("wizard.multicast.title") }}</h2>
    <p v-if="wizard.busy" class="help working" role="status" data-test="listening">
      <BusySpinner />{{ t("wizard.multicast.running") }}
    </p>
    <template v-else-if="answered || failed">
      <p v-if="failed" class="help" data-test="listen-error">{{ t("wizard.multicast.failed") }}</p>
      <div v-else-if="items.length > 0" data-test="senders">
        <p>{{ t("wizard.multicast.found") }}</p>
        <div role="radiogroup" class="senders" :aria-label="t('wizard.multicast.found')">
          <label v-for="item in items" :key="item.address" :data-test="`sender-row-${item.address}`">
            <input
              type="radio"
              name="sender"
              :value="item.address"
              :checked="wizard.address === item.address"
              :disabled="item.taken_by !== ''"
              :data-test="`sender-${item.address}`"
              @change="choose(item.address)"
            />
            <span>
              <b>{{ item.label }}</b>
              <span class="data">{{ ` ${t("wizard.multicast.serial", { tail: tail(item.address) })}` }}</span>
              <span class="dim">{{ ` ${item.summary}` }}</span>
              <span v-if="item.taken_by !== ''" class="dim" data-test="taken">{{
                ` ${t("wizard.multicast.taken", { name: item.taken_by })}`
              }}</span>
            </span>
          </label>
        </div>
        <p v-if="wizard.multicastResult?.truncated" class="help">{{ t("wizard.multicast.truncated") }}</p>
      </div>
      <div v-else class="none" data-test="no-meter">
        <p>{{ t("wizard.multicast.none") }}</p>
      </div>
      <div class="row">
        <button class="btn" type="button" data-test="retry-multicast" @click="run()">
          {{ t("wizard.multicast.retry") }}
        </button>
        <button v-if="!showField" class="btn link" type="button" data-test="manual-serial" @click="openField()">
          {{ t("wizard.multicast.manual") }}
        </button>
      </div>
      <div v-if="showField" class="manual">
        <label for="serial-input">{{ t("wizard.multicast.serial_label") }}</label>
        <input
          id="serial-input"
          :value="typed"
          type="text"
          inputmode="numeric"
          autocomplete="off"
          data-test="serial-input"
          @input="type(($event.target as HTMLInputElement).value)"
        />
        <p v-if="serialBad" class="note bad" role="alert" data-test="serial-bad">{{ t("wizard.multicast.serial_bad") }}</p>
        <p v-else class="help">{{ t("wizard.multicast.serial_help") }}</p>
      </div>
    </template>
  </div>
</template>

<style scoped>
.senders {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 12px 0;
}
.senders label {
  display: flex;
  gap: 8px;
  align-items: baseline;
  font-weight: 400;
}
.senders input {
  width: auto;
}
.dim {
  color: var(--fg-dim);
}
.manual {
  margin-top: 14px;
}
.row {
  display: flex;
  gap: 16px;
  align-items: center;
  flex-wrap: wrap;
}
</style>

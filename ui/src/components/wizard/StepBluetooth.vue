<script setup lang="ts">
import BusySpinner from "../BusySpinner.vue";
import { computed, onMounted, ref } from "vue";
import { fieldValue } from "../../eventTarget";
import { useWizard } from "../../stores/wizard";
import { t } from "../../text";
import { nameTail, radioFix } from "../bluetoothText";

const wizard = useWizard();

const items = computed(() => wizard.bluetoothResult?.items ?? []);
const others = computed(() => wizard.bluetoothResult?.others ?? 0);
const answered = computed(() => wizard.bluetoothResult !== null);
const none = computed(() => answered.value && items.value.length === 0);
const fix = computed(() => (wizard.error ? radioFix(wizard.error.code) : ""));

// coming back to this step: an address typed before is shown again in the field
const kept = wizard.address === null ? "" : String(wizard.address);
const keptTyped = kept !== "" && !items.value.some((item) => item.address === kept);
const manual = ref(keptTyped);
const typed = ref(keptTyped ? kept : "");
const ADDRESS = /^(?:[0-9A-F]{2}:){5}[0-9A-F]{2}$/;
const bad = computed(() => typed.value !== "" && !ADDRESS.test(typed.value.toUpperCase()));
const models = computed(() => wizard.plugin?.profiles ?? []);

const noneText = computed(() =>
  others.value === 0 ? t("wizard.bluetooth.nothing") : t("wizard.bluetooth.others", { count: others.value }),
);

function choose(address: string, profile: string): void {
  typed.value = "";
  manual.value = false;
  wizard.chooseBattery(address, profile);
}

function type(value: string): void {
  typed.value = value.trim();
  wizard.address = typed.value !== "" && !bad.value ? typed.value.toUpperCase() : null;
}

function openField(): void {
  manual.value = true;
  wizard.chooseBattery(null, "");
}

async function run(): Promise<void> {
  manual.value = false;
  typed.value = "";
  wizard.chooseBattery(null, "");
  await wizard.searchBluetooth();
}

onMounted(() => {
  if (!wizard.bluetoothResult && kept === "") void run();
});
</script>

<template>
  <div>
    <h2>{{ t("wizard.bluetooth.title") }}</h2>
    <p v-if="wizard.busy" class="help working" role="status" data-test="searching">
      <BusySpinner />{{ t("wizard.bluetooth.running") }}
    </p>
    <template v-else>
      <p v-if="fix" class="note warn" data-test="bluetooth-fix">{{ fix }}</p>
      <div v-if="items.length > 0" data-test="batteries">
        <p>{{ t("wizard.bluetooth.found") }}</p>
        <div role="radiogroup" class="batteries" :aria-label="t('wizard.bluetooth.found')">
          <label v-for="(item, index) in items" :key="item.address" :data-test="`battery-row-${index}`">
            <input
              type="radio"
              name="battery"
              :value="index"
              :checked="wizard.address === item.address"
              :disabled="item.taken_by !== ''"
              :data-test="`battery-${index}`"
              @change="choose(item.address, item.profile)"
            />
            <span>
              <b>{{ item.label }}</b>
              <span class="data">{{ ` …${nameTail(item.name)}` }}</span>
              <span class="dim">{{ ` ${t(`wizard.bluetooth.signal.${item.signal}`)}` }}</span>
              <span v-if="item.taken_by !== ''" class="dim">{{
                ` · ${t("wizard.bluetooth.taken", { name: item.taken_by })}`
              }}</span>
            </span>
          </label>
        </div>
        <p class="help">{{ t("wizard.bluetooth.missing_one") }}</p>
      </div>
      <div v-else-if="none" data-test="no-battery">
        <p>{{ t("wizard.bluetooth.none") }}</p>
        <p class="help">{{ noneText }}</p>
      </div>
      <div class="row">
        <button class="btn" type="button" data-test="retry-bluetooth" @click="run()">
          {{ t("wizard.bluetooth.retry") }}
        </button>
        <button v-if="!manual" class="btn link" type="button" data-test="manual-battery" @click="openField()">
          {{ t("wizard.bluetooth.manual") }}
        </button>
      </div>
      <div v-if="manual" class="manual">
        <label for="battery-address">{{ t("wizard.bluetooth.address_label") }}</label>
        <input
          id="battery-address"
          :value="typed"
          type="text"
          autocomplete="off"
          spellcheck="false"
          data-test="battery-address"
          @input="type(fieldValue($event))"
        />
        <p v-if="bad" class="note bad" role="alert" data-test="address-bad">{{ t("wizard.bluetooth.address_bad") }}</p>
        <p v-else-if="wizard.batteryHolder" class="note bad" role="alert" data-test="address-taken">
          {{ t("wizard.bluetooth.taken", { name: wizard.batteryHolder }) }}
        </p>
        <p v-else class="help">{{ t("wizard.bluetooth.address_help") }}</p>
        <label for="battery-model">{{ t("wizard.bluetooth.model_label") }}</label>
        <select
          id="battery-model"
          :value="wizard.profile"
          data-test="battery-model"
          @change="wizard.chooseBattery(wizard.address, fieldValue($event))"
        >
          <option value="" disabled>{{ t("wizard.bluetooth.model_choose") }}</option>
          <option v-for="model in models" :key="model.key" :value="model.key">
            {{ model.manufacturer }} {{ model.model }}
          </option>
        </select>
      </div>
    </template>
  </div>
</template>

<style scoped>
.batteries {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 12px 0;
}
.batteries label {
  display: flex;
  gap: 8px;
  align-items: baseline;
  font-weight: 400;
}
.batteries input {
  flex: none;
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

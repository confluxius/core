<script setup lang="ts">
import BusySpinner from "../BusySpinner.vue";
import { computed, ref, watch } from "vue";
import type { SerialPortInfo } from "../../api/types";
import { useWizard } from "../../stores/wizard";
import { t } from "../../text";
import { wholeNumber } from "../../wholeNumber";
import LineFields from "../LineFields.vue";

const wizard = useWizard();
const selected = computed(() => wizard.resource?.device ?? "");

/** The typed baud rate; the connection has it only while it is one the platform takes. */
const typedBaudrate = ref("");
watch(selected, () => (typedBaudrate.value = String(wizard.resource?.baudrate ?? "")), { immediate: true });
const baudrate = computed({
  get: () => typedBaudrate.value,
  set: (text: string) => {
    typedBaudrate.value = text;
    wizard.setLine({ baudrate: wholeNumber(text, 50, 4_000_000) ?? undefined });
  },
});
const parity = computed({
  get: () => wizard.resource?.parity ?? "N",
  set: (value: string) => wizard.setLine({ parity: value }),
});
const stopbits = computed({
  get: () => wizard.resource?.stopbits ?? 1,
  set: (value: number) => wizard.setLine({ stopbits: value }),
});

function busyBy(port: SerialPortInfo): string {
  if (port.busy === null) return "";
  return port.busy.startsWith("resource:")
    ? port.busy.slice("resource:".length).replace(/_port$/, "")
    : t("wizard.port.other_process");
}

/** The kind of adapter; an internal UART has none. */
function kind(port: SerialPortInfo): string {
  return port.description || t("wizard.port.internal");
}

/** What a person can tell adapters apart by: an own name from /dev, else the kind of adapter. */
function title(port: SerialPortInfo): string {
  return port.names?.length ? port.names.join(", ") : kind(port);
}

/** A Schüco bus is shared by several inverters: a port that a resource uses can be used on. */
function reusable(port: SerialPortInfo): boolean {
  return wizard.attachment?.shared === true && port.busy?.startsWith("resource:") === true && port.busy_adapter === wizard.attachment.adapter;
}

function blocked(port: SerialPortInfo): boolean {
  return port.busy !== null && !reusable(port);
}
</script>

<template>
  <div>
    <h2>{{ t("wizard.port.title") }}</h2>
    <p class="help">{{ t("wizard.port.lead") }}</p>
    <ul class="ports" role="radiogroup" :aria-label="t('wizard.port.title')">
      <li v-for="port in wizard.ports" :key="port.device" :data-test="`port-row-${port.device}`" :class="{ busy: blocked(port) }">
        <label>
          <input
            type="radio"
            name="port"
            :value="port.device"
            :checked="selected === port.device"
            :disabled="blocked(port)"
            :data-test="`port-${port.device}`"
            @change="wizard.choosePort(port)"
          />
          <span class="what">
            <b>{{ title(port) }}</b>
            <span v-if="port.names?.length">{{ kind(port) }}</span>
            <span v-if="port.serial">{{ t("wizard.port.serial", { serial: port.serial }) }}</span>
            <span v-if="port.usb_port" data-test="usb-socket">{{ t("wizard.port.usb_socket", { socket: port.usb_port }) }}</span>
            <span class="tech data">{{ port.path }}</span>
            <span v-if="reusable(port)" class="reuse">{{ t("wizard.port.reuse", { by: busyBy(port) }) }}</span>
            <span v-else-if="port.busy !== null" class="why">{{ t("wizard.port.busy", { by: busyBy(port) }) }}</span>
          </span>
        </label>
      </li>
    </ul>
    <p v-if="wizard.ports.length === 0" class="help" data-test="no-ports">{{ t("wizard.port.none") }}</p>
    <button class="btn small" type="button" :disabled="wizard.busy" data-test="refresh-ports" @click="wizard.loadPorts()">
      <BusySpinner v-if="wizard.busy" small />
      {{ t("wizard.port.refresh") }}
    </button>
    <LineFields
      v-if="wizard.lineAdjustable"
      v-model:baudrate="baudrate"
      v-model:parity="parity"
      v-model:stopbits="stopbits"
      class="line-settings"
      id-prefix="wizard"
    >
      <p class="help">{{ t("wizard.port.line_help") }}</p>
    </LineFields>
  </div>
</template>

<style scoped>
.ports {
  list-style: none;
  padding: 0;
  margin: 12px 0;
  display: grid;
  gap: 8px;
}
.ports li {
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-2);
}
.ports li.busy {
  opacity: 0.55;
}
.ports label {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  padding: 12px 14px;
  font-weight: 400;
  cursor: pointer;
}
.ports input {
  width: auto;
  margin-top: 4px;
}
.what {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  font-size: 13px;
  color: var(--fg-dim);
}
.what b {
  color: var(--fg);
  overflow-wrap: anywhere;
}
.why {
  color: var(--warn);
}
.line-settings {
  margin-top: 18px;
}
.tech {
  font-size: 12px;
}
.reuse {
  color: var(--ok);
}
</style>

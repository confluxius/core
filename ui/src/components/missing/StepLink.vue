<script setup lang="ts">
import { computed, ref } from "vue";
import {
  emptyRange,
  MAX_REGISTERS,
  sentConnection,
  SUNSPEC_LEAST,
  typedRegisters,
  useSubmission,
  type ConnectionChoice,
} from "../../stores/submission";
import { t } from "../../text";
import BusySpinner from "../BusySpinner.vue";
import ConfirmDialog from "../ConfirmDialog.vue";

const store = useSubmission();
const choices = ["serial_listen", "serial_request", "pi_query", "modbus_tcp", "modbus_rtu", "http", "other", "unknown"] as const;
const plate = ["plate_type", "plate_ports", "plate_manual", "plate_private"] as const;
const MAX_URLS = 5;
const MAX_RANGES = 20;

/** A change that would throw captures away waits here for the answer. */
const pending = ref<ConnectionChoice>("");

const piSerial = computed(() => store.connection === "pi_query" && store.params.piVia === "serial");
const piNetwork = computed(() => store.connection === "pi_query" && store.params.piVia === "network");
const serial = computed(() => ["serial_listen", "serial_request", "modbus_rtu"].includes(store.connection) || piSerial.value);
const modbus = computed(() => store.connection === "modbus_tcp" || store.connection === "modbus_rtu");
const network = computed(() => store.connection === "modbus_tcp" || store.connection === "http" || piNetwork.value);

/** What the typed ranges leave for the search for SunSpec; null when it says nothing new. */
const sunspecLeft = computed(() => {
  const typed = typedRegisters(store.params.ranges);
  if (!store.params.sunspec || !typed || typed > MAX_REGISTERS) return null;
  return MAX_REGISTERS - typed;
});

function choose(choice: ConnectionChoice): void {
  if (store.draft && sentConnection(choice) !== sentConnection(store.connection)) {
    pending.value = choice;
    return;
  }
  store.connection = choice;
}

function change(): void {
  store.discard();
  store.connection = pending.value;
  pending.value = "";
}
</script>

<template>
  <div class="form-stack">
    <h2>{{ t("missing.link.title") }}</h2>
    <div role="radiogroup" class="choices" :aria-label="t('missing.link.title')">
      <label v-for="choice in choices" :key="choice" class="choice">
        <input
          type="radio"
          name="missing-connection"
          :checked="(pending || store.connection) === choice"
          :data-test="`connection-${choice}`"
          @change="choose(choice)"
        />
        {{ t(`missing.link.${choice}`) }}
      </label>
    </div>
    <ConfirmDialog
      v-if="pending"
      :text="t('missing.link.change')"
      :confirm-label="t('missing.link.change_ok')"
      @confirm="change"
      @cancel="pending = ''"
    />

    <p v-if="store.busy" class="help working" role="status" data-test="link-checking">
      <BusySpinner />{{ t("missing.link.checking") }}
    </p>

    <div v-if="store.linkProblem" class="note" role="status" data-test="link-problem-box">
      <p data-test="link-problem">{{ t(`missing.link.problem_${store.linkProblem}`) }}</p>
      <p data-test="link-skip">{{ t("missing.link.skip") }}</p>
    </div>

    <div v-if="store.connection === 'unknown'" class="note" data-test="plate-hints">
      <p>{{ t("missing.link.plate") }}</p>
      <ul>
        <li v-for="hint in plate" :key="hint">{{ t(`missing.link.${hint}`) }}</li>
      </ul>
    </div>

    <p v-if="network" class="help">{{ t("missing.link.one_connection") }}</p>

    <p v-if="store.connection === 'serial_listen'" class="help" data-test="listen-help">{{ t("missing.link.listen_help") }}</p>
    <p v-if="store.connection === 'serial_request'" class="help" data-test="request-help">{{ t("missing.link.request_help") }}</p>

    <template v-if="store.connection === 'pi_query'">
      <p class="help" data-test="pi-help">{{ t("missing.link.pi_help") }}</p>
      <div role="radiogroup" class="choices" :aria-label="t('missing.link.pi_via')">
        <label class="choice">
          <input v-model="store.params.piVia" type="radio" name="missing-pi-via" value="serial" data-test="pi-via-serial" />
          {{ t("missing.link.pi_serial") }}
        </label>
        <label class="choice">
          <input v-model="store.params.piVia" type="radio" name="missing-pi-via" value="network" data-test="pi-via-network" />
          {{ t("missing.link.pi_network") }}
        </label>
      </div>
    </template>

    <fieldset v-if="serial" class="group">
      <legend>{{ t("missing.link.ports") }}</legend>
      <label v-for="port in store.ports" :key="port.device" class="choice">
        <input
          v-model="store.params.device"
          type="radio"
          name="missing-port"
          :value="port.path"
          :disabled="port.busy !== null"
          :data-test="`port-${port.device}`"
        />
        <span>
          <b v-if="port.names?.length">{{ port.names.join(", ") }}</b>
          {{ port.description || port.device }}
          <span v-if="port.usb_port">{{ t("wizard.port.usb_socket", { socket: port.usb_port }) }}</span>
          <span class="data">{{ port.path }}</span>
          <span v-if="port.busy !== null" class="help">{{ t("missing.link.port_busy") }}</span>
        </span>
      </label>
      <p v-if="store.ports.length === 0" class="help">{{ t("missing.link.no_ports") }}</p>
      <div class="btn-row">
        <button class="btn small" type="button" data-test="refresh-ports" @click="store.loadPorts()">
          {{ t("missing.link.refresh") }}
        </button>
      </div>
    </fieldset>

    <div v-if="piSerial" class="field">
      <label for="missing-pi-baudrate">{{ t("missing.link.baudrate") }}</label>
      <input id="missing-pi-baudrate" v-model="store.params.piBaudrate" class="data" inputmode="numeric" data-test="pi-baudrate" />
    </div>
    <template v-if="piNetwork">
      <div class="field">
        <label for="missing-pi-host">{{ t("missing.link.pi_host") }}</label>
        <input id="missing-pi-host" v-model="store.params.host" class="data" maxlength="300" data-test="pi-host" />
      </div>
      <div class="field">
        <label for="missing-pi-port">{{ t("missing.link.port") }}</label>
        <input id="missing-pi-port" v-model="store.params.piPort" class="data" inputmode="numeric" data-test="pi-port" />
      </div>
    </template>

    <template v-if="store.connection === 'modbus_tcp'">
      <div class="field">
        <label for="missing-host">{{ t("missing.link.host") }}</label>
        <input id="missing-host" v-model="store.params.host" class="data" maxlength="300" data-test="host" />
      </div>
      <div class="field">
        <label for="missing-port">{{ t("missing.link.port") }}</label>
        <input id="missing-port" v-model="store.params.port" class="data" inputmode="numeric" data-test="tcp-port" />
      </div>
    </template>

    <div v-if="store.connection === 'modbus_rtu' || store.connection === 'serial_request'" class="row">
      <div class="field">
        <label for="missing-baudrate">{{ t("missing.link.baudrate") }}</label>
        <input id="missing-baudrate" v-model="store.params.baudrate" class="data" inputmode="numeric" data-test="baudrate" />
      </div>
      <div class="field">
        <label for="missing-bytesize">{{ t("missing.link.bytesize") }}</label>
        <select id="missing-bytesize" v-model="store.params.bytesize" data-test="bytesize">
          <option :value="7">7</option>
          <option :value="8">8</option>
        </select>
      </div>
      <div class="field">
        <label for="missing-parity">{{ t("missing.link.parity") }}</label>
        <select id="missing-parity" v-model="store.params.parity" data-test="parity">
          <option value="N">N</option>
          <option value="E">E</option>
          <option value="O">O</option>
        </select>
      </div>
      <div class="field">
        <label for="missing-stopbits">{{ t("missing.link.stopbits") }}</label>
        <select id="missing-stopbits" v-model="store.params.stopbits" data-test="stopbits">
          <option :value="1">1</option>
          <option :value="2">2</option>
        </select>
      </div>
    </div>

    <template v-if="modbus">
      <div class="field">
        <label for="missing-unit">{{ t("missing.link.unit") }}</label>
        <input id="missing-unit" v-model="store.params.unit" class="data" inputmode="numeric" data-test="unit" />
      </div>
      <fieldset class="group">
        <legend>{{ t("missing.link.ranges") }}</legend>
        <p class="help" data-test="ranges-help">{{ t("missing.link.ranges_help") }}</p>
        <div v-for="(range, index) in store.params.ranges" :key="index" class="row">
          <select v-model="range.table" :aria-label="t('missing.link.table')" :data-test="`range-table-${index}`">
            <option value="holding">{{ t("missing.link.holding") }}</option>
            <option value="input">{{ t("missing.link.input") }}</option>
          </select>
          <input
            v-model="range.start"
            class="data"
            inputmode="numeric"
            :placeholder="t('missing.link.start')"
            :aria-label="t('missing.link.start')"
            :data-test="`range-start-${index}`"
          />
          <input
            v-model="range.count"
            class="data"
            inputmode="numeric"
            :placeholder="t('missing.link.count')"
            :aria-label="t('missing.link.count')"
            :data-test="`range-count-${index}`"
          />
        </div>
        <div class="btn-row">
          <button
            class="btn small"
            type="button"
            :disabled="store.params.ranges.length >= MAX_RANGES"
            data-test="add-range"
            @click="store.params.ranges.push(emptyRange())"
          >
            {{ t("missing.link.add_range") }}
          </button>
        </div>
        <label class="choice">
          <input v-model="store.params.sunspec" type="checkbox" data-test="sunspec" />
          {{ t("missing.link.sunspec") }}
        </label>
        <p class="help" data-test="sunspec-help">{{ t("missing.link.sunspec_help") }}</p>
        <p v-if="sunspecLeft !== null && sunspecLeft < SUNSPEC_LEAST" class="note" data-test="sunspec-none">
          {{ t("missing.link.sunspec_none", { max: MAX_REGISTERS }) }}
        </p>
        <p v-else-if="sunspecLeft !== null" class="help" data-test="sunspec-left">
          {{ t("missing.link.sunspec_left", { max: MAX_REGISTERS, left: sunspecLeft }) }}
        </p>
      </fieldset>
    </template>

    <label v-if="store.connection === 'modbus_rtu'" class="choice">
      <input v-model="store.params.soleMaster" type="checkbox" data-test="sole-master" />
      {{ t("missing.link.sole_master") }}
    </label>

    <template v-if="store.connection === 'http'">
      <p class="note">{{ t("missing.link.http_warning") }}</p>
      <fieldset class="group">
        <legend>{{ t("missing.link.urls") }}</legend>
        <input
          v-for="(_, index) in store.params.urls"
          :key="index"
          v-model="store.params.urls[index]"
          class="data"
          type="url"
          placeholder="http://"
          :aria-label="t('missing.link.urls')"
          :data-test="`url-${index}`"
        />
        <p class="help" data-test="url-help">{{ t("missing.link.url_help") }}</p>
        <p v-if="store.urlProblem" class="note bad" role="alert" data-test="url-problem">
          {{ t(`missing.link.url_${store.urlProblem}`) }}
        </p>
        <div class="btn-row">
          <button
            class="btn small"
            type="button"
            :disabled="store.params.urls.length >= MAX_URLS"
            data-test="add-url"
            @click="store.params.urls.push('')"
          >
            {{ t("missing.link.add_url") }}
          </button>
        </div>
      </fieldset>
      <div class="field">
        <label for="missing-username">{{ t("missing.link.username") }}</label>
        <input id="missing-username" v-model="store.params.username" autocomplete="off" maxlength="300" data-test="username" />
      </div>
      <div class="field">
        <label for="missing-password">{{ t("missing.link.password") }}</label>
        <input
          id="missing-password"
          v-model="store.params.password"
          type="password"
          autocomplete="off"
          maxlength="300"
          data-test="password"
        />
      </div>
    </template>
  </div>
</template>

<style scoped>
.choices {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.choice {
  display: flex;
  gap: 8px;
  align-items: center;
  font-weight: 400;
}
.choice input {
  width: auto;
}
.row {
  display: grid;
  gap: 8px;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
}
</style>

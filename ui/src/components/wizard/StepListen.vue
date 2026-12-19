<script setup lang="ts">
import { textsOf } from "../../guards";
import BusySpinner from "../BusySpinner.vue";
import { computed, onMounted } from "vue";
import { pointName, useWizard } from "../../stores/wizard";
import { t } from "../../text";

const wizard = useWizard();

const found = computed(() => wizard.listenResult?.found ?? null);

/** A value the meter sends, by name where the wizard knows it: `1-0:1.8.0*255` is "Bezug gesamt (1.8.0)";
 * an unknown one keeps its short code (C.D.E). */
function valueText(code: string): string {
  const point = pointName(code);
  const text = t(`wizard.point.${point}`);
  if (text !== `wizard.point.${point}`) return text;
  // obis_A_B_C_D_E_F: the short code is C.D.E
  const parts = point.split("_");
  return parts.length === 7 ? parts.slice(3, 6).join(".") : code;
}

async function run(): Promise<void> {
  const device = wizard.resource?.device;
  if (!device) return;
  await wizard.listen(device);
  const result = wizard.listenResult?.found;
  if (!result || !wizard.resource) return;
  wizard.resource = {
    ...wizard.resource,
    baudrate: result.baudrate,
    bytesize: result.bytesize,
    parity: result.parity,
    stopbits: result.stopbits,
  };
  wizard.settings = result.format === "sml" || result.format === "d0" ? { format: result.format } : {};
  const plugin = wizard.plugins.find((p) => p.id === wizard.pluginId);
  const known = textsOf(result.known);
  const roles: Record<string, string> = {};
  for (const code of known) {
    const point = pointName(code);
    const role = plugin?.suggested_roles[point];
    if (role) roles[point] = role;
  }
  wizard.roles = roles;
  if (!wizard.name) {
    const maker = typeof result.manufacturer === "string" ? result.manufacturer : "";
    wizard.name = t("wizard.listen.default_name", { maker }).trim();
  }
}

onMounted(() => {
  if (!wizard.listenResult) void run();
});

function format(): string {
  return found.value?.format === "d0" ? "D0 (IEC 62056-21)" : "SML";
}

const causes = ["cause_head", "cause_wire", "cause_baud", "cause_busy"] as const;
</script>

<template>
  <div>
    <h2>{{ t("wizard.listen.title") }}</h2>
    <p v-if="wizard.busy" class="help working" role="status" data-test="listening">
      <BusySpinner />{{ t("wizard.listen.running") }}
    </p>
    <div v-else-if="found" class="found" data-test="found">
      <p>{{ t("wizard.listen.found") }}</p>
      <dl>
        <dt>{{ t("wizard.listen.format") }}</dt>
        <dd>{{ format() }}</dd>
        <dt>{{ t("wizard.listen.line") }}</dt>
        <dd class="data">{{ found.baudrate }} {{ found.bytesize }}{{ found.parity }}{{ found.stopbits }}</dd>
        <template v-if="found.server_id">
          <dt>{{ t("wizard.listen.server_id") }}</dt>
          <dd class="data">{{ found.server_id }}</dd>
        </template>
        <template v-if="found.manufacturer">
          <dt>{{ t("wizard.listen.maker") }}</dt>
          <dd>{{ found.manufacturer }}</dd>
        </template>
        <dt>{{ t("wizard.listen.values") }}</dt>
        <dd class="data">{{ Array.isArray(found.known) ? found.known.map(valueText).join(", ") : "" }}</dd>
      </dl>
    </div>
    <div v-else-if="wizard.listenResult" class="none" data-test="no-telegram">
      <p>{{ t("wizard.listen.none") }}</p>
      <ul>
        <li v-for="cause in causes" :key="cause">{{ t(`wizard.listen.${cause}`) }}</li>
      </ul>
    </div>
    <p v-else-if="wizard.error" class="help" data-test="listen-error">{{ t("wizard.listen.failed") }}</p>
    <button v-if="!wizard.busy && !found" class="btn" type="button" data-test="retry-listen" @click="run()">
      {{ t("wizard.listen.retry") }}
    </button>
  </div>
</template>

<style scoped>
dl {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 6px 16px;
  margin: 10px 0 0;
}
dt {
  color: var(--fg-dim);
}
dd {
  margin: 0;
  overflow-wrap: anywhere;
}
.none ul {
  padding-left: 20px;
  color: var(--fg-dim);
}
</style>

<script setup lang="ts">
import { t } from "../text";

/** Address, port and, where the other end asks for it, the access: what a network device and a
 * broker are reached by. */
defineProps<{
  auth: boolean;
  defaultPort: number | null;
  portBad: boolean;
  hostLabel: string;
  hostHelp: string;
  accessHelp: string;
  hostError?: string;
}>();
const host = defineModel<string>("host", { required: true });
const port = defineModel<string>("port", { required: true });
const username = defineModel<string>("username", { required: true });
const password = defineModel<string>("password", { required: true });
</script>

<template>
  <div class="network-fields">
    <div class="field">
      <label for="net-host">{{ hostLabel }}</label>
      <input
        id="net-host"
        v-model="host"
        maxlength="253"
        autocomplete="off"
        :aria-invalid="hostError ? 'true' : undefined"
        data-test="net-host"
      />
      <span class="help">{{ hostHelp }}</span>
      <span v-if="hostError" class="err" role="alert" data-test="net-host-error">{{ hostError }}</span>
    </div>
    <div class="field">
      <label for="net-port">{{ t("wizard.network.port") }}</label>
      <input
        id="net-port"
        v-model="port"
        inputmode="numeric"
        :placeholder="defaultPort ? String(defaultPort) : ''"
        :aria-invalid="portBad ? 'true' : undefined"
        autocomplete="off"
        data-test="net-port"
      />
      <span v-if="portBad" class="err" role="alert" data-test="net-port-bad">{{ t("wizard.network.port_bad") }}</span>
    </div>
    <template v-if="auth">
      <h3>{{ t("wizard.network.access") }}</h3>
      <p class="help">{{ accessHelp }}</p>
      <div class="field">
        <label for="net-user">{{ t("wizard.network.username") }}</label>
        <input id="net-user" v-model="username" autocomplete="off" data-test="net-username" />
      </div>
      <div class="field">
        <label for="net-password">{{ t("wizard.network.password") }}</label>
        <input id="net-password" v-model="password" type="password" autocomplete="new-password" data-test="net-password" />
      </div>
    </template>
  </div>
</template>

<style scoped>
h3 {
  margin: 22px 0 4px;
  font-size: 15px;
}
.field {
  margin-top: 12px;
}
</style>

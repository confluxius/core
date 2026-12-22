<script setup lang="ts">
import { computed, ref } from "vue";
import { useRouter } from "vue-router";
import { ApiError } from "../api/client";
import GateLayout from "../components/GateLayout.vue";
import MasterEditor from "../components/MasterEditor.vue";
import RestartButton from "../components/RestartButton.vue";
import RestoreSetup from "../components/RestoreSetup.vue";
import { storedSetupCode } from "../prefs";
import { problemText } from "../restoreText";
import { useSession } from "../stores/session";
import { t, translateError } from "../text";

const session = useSession();
const router = useRouter();
const step = ref(1);
const code = ref("");
const name = ref("");
const password = ref("");
const error = ref("");
const passwordError = ref(false);
const busy = ref(false);
/** What was saved in the second step applies only after a restart. */
const restartNeeded = ref(false);
/** The server closes the setup from the network with the first user; a setup under way goes on. */
const local = computed(() => session.settingUp || session.start?.setup_local !== false);
/** A restore under way goes on after a reload. */
const resumed = session.start?.restore?.confirmed === true || storedSetupCode.read() !== null;
const mode = ref<"choice" | "new" | "restore">(resumed ? "restore" : "choice");
const failed = computed(() => session.start?.restore?.failed ?? null);
/** A backup without users was put in place: the first setup goes on, on its data. */
const applied = computed(() => session.start?.restore?.applied === true);

/** The text beside the form follows the step: the code is only asked for in the first. */
const aside = computed(() => {
  if (step.value === 2) return { heading: t("setup.heading_master"), text: t("setup.tagline_master") };
  if (step.value === 3) return { heading: t("setup.heading_done"), text: t("setup.tagline_done") };
  return { heading: t(mode.value === "new" ? "setup.heading" : "setup.heading_welcome"), text: t("setup.tagline") };
});

async function createUser(): Promise<void> {
  busy.value = true;
  error.value = "";
  passwordError.value = false;
  try {
    await session.setup(code.value, name.value, password.value);
    step.value = 2;
  } catch (error_) {
    if (error_ instanceof ApiError) {
      passwordError.value = error_.code === "password_too_short";
      error.value = translateError({ code: error_.code, params: error_.params, message: error_.message });
    } else {
      error.value = t("error.unknown");
    }
  } finally {
    busy.value = false;
  }
}

function saved(restartRequired: boolean): void {
  restartNeeded.value = restartRequired;
  step.value = 3;
}

async function finish(): Promise<void> {
  session.finishSetup();
  await router.push({ name: "devices" });
}
</script>

<template>
  <GateLayout :heading="aside.heading" :text="aside.text">
    <template v-if="!local">
      <h1>{{ t("setup.title") }}</h1>
      <p class="note" role="status">{{ t("setup.not_local") }}</p>
    </template>
    <template v-else-if="step === 1 && mode === 'choice'">
      <div>
        <h1>{{ t("setup.title") }}</h1>
        <p class="lead tight">{{ t("setup.choice_lead") }}</p>
      </div>
      <p v-if="failed" class="err" role="alert" data-test="restore-failed">{{ t("restore.failed") }} {{ problemText(failed) }}</p>
      <p v-else-if="applied" class="note" role="status" data-test="restore-applied">{{ t("restore.applied_without_users") }}</p>
      <button class="choice" type="button" data-test="choose-new" @click="mode = 'new'">
        <strong>{{ t("setup.choose_new") }}</strong>
        <span class="help">{{ t("setup.choose_new_help") }}</span>
      </button>
      <button class="choice" type="button" data-test="choose-restore" @click="mode = 'restore'">
        <strong>{{ t("setup.choose_restore") }}</strong>
        <span class="help">{{ t("setup.choose_restore_help") }}</span>
      </button>
    </template>
    <RestoreSetup v-else-if="step === 1 && mode === 'restore'" @back="mode = 'choice'" />
    <template v-else-if="step === 1">
      <ol class="steps" :aria-label="t('setup.steps')">
        <li class="on" aria-current="step">1 {{ t("setup.step_user") }}</li>
        <li>2 {{ t("setup.step_master") }}</li>
        <li>3 {{ t("setup.step_devices") }}</li>
      </ol>
      <div>
        <h1>{{ t("setup.user_title") }}</h1>
        <p class="lead tight">{{ t("setup.user_lead") }}</p>
      </div>
      <form class="stack" @submit.prevent="createUser">
        <div class="field">
          <label for="setup-code">{{ t("setup.code") }}</label>
          <input id="setup-code" v-model="code" class="data code" autocomplete="off" autocapitalize="characters" spellcheck="false" required />
          <span class="help">{{ t("setup.code_help") }}</span>
        </div>
        <div class="field">
          <label for="setup-name">{{ t("login.name") }}</label>
          <input id="setup-name" v-model="name" autocomplete="username" autocapitalize="none" spellcheck="false" required />
        </div>
        <div class="field">
          <label for="setup-password">{{ t("login.password") }}</label>
          <input
            id="setup-password"
            v-model="password"
            type="password"
            autocomplete="new-password"
            required
            :aria-invalid="passwordError ? 'true' : 'false'"
            aria-describedby="setup-password-help"
          />
          <span id="setup-password-help" class="help">{{ t("setup.password_help") }}</span>
        </div>
        <p v-if="error" class="err" role="alert">{{ error }}</p>
        <button class="btn primary big" type="submit" :disabled="busy">{{ t("setup.create") }}</button>
        <button class="btn" type="button" data-test="back" :disabled="busy" @click="mode = 'choice'">{{ t("restore.back") }}</button>
      </form>
    </template>
    <template v-else-if="step === 2">
      <ol class="steps" :aria-label="t('setup.steps')">
        <li>1 {{ t("setup.step_user") }}</li>
        <li class="on" aria-current="step">2 {{ t("setup.step_master") }}</li>
        <li>3 {{ t("setup.step_devices") }}</li>
      </ol>
      <div>
        <h1>{{ t("setup.master_title") }}</h1>
        <p class="lead tight">{{ t("setup.master_lead") }}</p>
      </div>
      <MasterEditor :show-browser="false" @saved="saved" />
    </template>
    <template v-else>
      <ol class="steps" :aria-label="t('setup.steps')">
        <li>1 {{ t("setup.step_user") }}</li>
        <li>2 {{ t("setup.step_master") }}</li>
        <li class="on" aria-current="step">3 {{ t("setup.step_devices") }}</li>
      </ol>
      <div>
        <h1>{{ t("setup.devices_title") }}</h1>
        <p class="lead tight">{{ t("setup.devices_lead") }}</p>
      </div>
      <template v-if="restartNeeded">
        <p class="note" role="status" data-test="setup-restart">{{ t("setup.restart_needed") }}</p>
        <RestartButton />
      </template>
      <button class="btn primary big" type="button" data-test="setup-finish" @click="finish">{{ t("setup.finish") }}</button>
    </template>
  </GateLayout>
</template>

<style scoped>
.stack {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.tight {
  margin: 0;
}
.big {
  padding: 11px;
}
.choice {
  display: flex;
  flex-direction: column;
  gap: 4px;
  text-align: left;
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 14px 16px;
  cursor: pointer;
}
.choice:hover {
  border-color: var(--accent);
}
.code {
  letter-spacing: 0.12em;
  text-align: center;
  font-size: 18px;
}
.steps {
  display: flex;
  gap: 8px;
  list-style: none;
  padding: 0;
  margin: 0;
  font-size: 12.5px;
  color: var(--fg-dim);
}
.steps li {
  flex: 1;
  padding-bottom: 5px;
  border-bottom: 2px solid var(--line);
}
.steps li.on {
  border-color: var(--accent);
  color: var(--fg);
  font-weight: 600;
}
</style>

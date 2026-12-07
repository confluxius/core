<script setup lang="ts">
import BusySpinner from "../components/BusySpinner.vue";
import { ref } from "vue";
import { useRouter } from "vue-router";
import { ApiError } from "../api/client";
import GateLayout from "../components/GateLayout.vue";
import { useSession } from "../stores/session";
import { t, translateError } from "../text";

const session = useSession();
const router = useRouter();
const name = ref("");
const password = ref("");
const remember = ref(false);
const error = ref("");
const busy = ref(false);

async function submit(): Promise<void> {
  busy.value = true;
  error.value = "";
  try {
    await session.login(name.value, password.value, remember.value);
    await router.push({ name: "overview" });
  } catch (caught) {
    error.value =
      caught instanceof ApiError
        ? translateError({ code: caught.code, params: caught.params, message: caught.message })
        : t("error.unknown");
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <GateLayout :heading="t('login.heading')" :text="t('login.tagline')">
    <div>
      <h1>{{ t("login.title") }}</h1>
      <p class="lead tight">{{ t("login.lead") }}</p>
    </div>
    <p v-if="session.expired" class="note" role="status">{{ t("login.expired") }}</p>
    <form class="stack" @submit.prevent="submit">
      <div class="field">
        <label for="login-name">{{ t("login.name") }}</label>
        <input id="login-name" v-model="name" autocomplete="username" autocapitalize="none" spellcheck="false" required />
      </div>
      <div class="field">
        <label for="login-password">{{ t("login.password") }}</label>
        <input id="login-password" v-model="password" type="password" autocomplete="current-password" required />
      </div>
      <label class="check" for="login-remember">
        <input id="login-remember" v-model="remember" type="checkbox" />
        {{ t("login.remember") }}
      </label>
      <p v-if="error" class="err" role="alert">{{ error }}</p>
      <button class="btn primary big" type="submit" :disabled="busy">
        <BusySpinner v-if="busy" small />{{ t("login.submit") }}
      </button>
    </form>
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
.check {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 400;
}
.check input {
  width: auto;
}
.big {
  padding: 11px;
}
</style>

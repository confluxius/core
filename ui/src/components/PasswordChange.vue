<script setup lang="ts">
import { reactive, ref } from "vue";
import { ApiError } from "../api/client";
import { useSession } from "../stores/session";
import { t, translateError } from "../text";
import BusySpinner from "./BusySpinner.vue";

/** The password of the own account. The other devices of the account are signed out by the server. */
const MIN_LENGTH = 12;
const session = useSession();
const form = reactive({ current: "", next: "", repeat: "" });
const errors = reactive({ current: "", next: "", repeat: "" });
const general = ref("");
const done = ref(false);
const busy = ref(false);

function clearIssues(): void {
  errors.current = errors.next = errors.repeat = general.value = "";
  done.value = false;
}

function valid(): boolean {
  if (form.next.length < MIN_LENGTH) errors.next = t("account.password.too_short");
  else if (form.next !== form.repeat) errors.repeat = t("account.password.mismatch");
  return !errors.next && !errors.repeat;
}

function refused(caught: unknown): void {
  if (!(caught instanceof ApiError)) {
    general.value = t("error.unknown");
    return;
  }
  const text = translateError({ code: caught.code, params: caught.params, message: caught.message });
  if (caught.code === "password_wrong") errors.current = text;
  else if (caught.code === "password_too_short" || caught.code === "password_unchanged") errors.next = text;
  else general.value = text;
}

async function submit(): Promise<void> {
  clearIssues();
  if (!valid()) return;
  busy.value = true;
  try {
    await session.api.send("POST", "/api/v1/auth/password", { current: form.current, new: form.next });
    form.current = form.next = form.repeat = "";
    done.value = true;
  } catch (caught) {
    refused(caught);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <fieldset class="group" data-test="password-section">
    <legend>{{ t("account.password.title") }}</legend>
    <form class="form-stack" data-test="password-form" @submit.prevent="submit">
      <div class="field">
        <label for="account-current">{{ t("account.password.current") }}</label>
        <input
          id="account-current"
          v-model="form.current"
          type="password"
          autocomplete="current-password"
          required
          :aria-invalid="errors.current ? 'true' : 'false'"
        />
        <span v-if="errors.current" class="err" data-test="issue-current">{{ errors.current }}</span>
      </div>
      <div class="field">
        <label for="account-new">{{ t("account.password.new") }}</label>
        <input
          id="account-new"
          v-model="form.next"
          type="password"
          autocomplete="new-password"
          required
          :aria-invalid="errors.next ? 'true' : 'false'"
        />
        <span v-if="errors.next" class="err" data-test="issue-new">{{ errors.next }}</span>
        <span v-else class="help">{{ t("account.password.hint") }}</span>
      </div>
      <div class="field">
        <label for="account-repeat">{{ t("account.password.repeat") }}</label>
        <input
          id="account-repeat"
          v-model="form.repeat"
          type="password"
          autocomplete="new-password"
          required
          :aria-invalid="errors.repeat ? 'true' : 'false'"
        />
        <span v-if="errors.repeat" class="err" data-test="issue-repeat">{{ errors.repeat }}</span>
      </div>
      <p v-if="general" class="err" role="alert">{{ general }}</p>
      <p v-if="done" class="note" role="status" data-test="password-done">{{ t("account.password.done") }}</p>
      <div>
        <button class="btn primary" type="submit" :disabled="busy">
          <BusySpinner v-if="busy" small />{{ t("account.password.submit") }}
        </button>
      </div>
    </form>
  </fieldset>
</template>

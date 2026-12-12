<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ApiError } from "../api/client";
import { copyText } from "../clipboard";
import type { Role, TokenItem } from "../api/types";
import { useSession } from "../stores/session";
import { t, translateError } from "../text";
import ConfirmDialog from "./ConfirmDialog.vue";

/** Access for other programs. The secret of a new token lives only in this component. The
 * sign-ins of browsers belong to a user; access for programs belongs to none. */
const session = useSession();
const tokens = ref<TokenItem[]>([]);
const error = ref("");
const label = ref("");
const role = ref<Role>("viewer");
const labelIssue = ref("");
const busy = ref(false);
const secret = ref<string | null>(null);
const copied = ref<boolean | null>(null);
const revoking = ref<TokenItem | null>(null);

function describe(caught: unknown): string {
  return caught instanceof ApiError
    ? translateError({ code: caught.code, params: caught.params, message: caught.message })
    : t("error.unknown");
}

async function load(): Promise<void> {
  try {
    const all = (await session.api.get<{ items: TokenItem[] }>("/api/v1/auth/tokens")).items;
    tokens.value = all.filter((item) => item.user === null);
  } catch (caught) {
    error.value = describe(caught);
  }
}

async function create(): Promise<void> {
  if (busy.value) return;
  labelIssue.value = error.value = "";
  const name = label.value.trim();
  if (name === "") {
    labelIssue.value = t("account.tokens.label_needed");
    return;
  }
  busy.value = true;
  try {
    const made = await session.api.send<TokenItem & { token: string }>("POST", "/api/v1/auth/tokens", {
      role: role.value,
      label: name,
    });
    secret.value = made.token;
    copied.value = null;
    label.value = "";
    await load();
  } catch (caught) {
    error.value = describe(caught);
  } finally {
    busy.value = false;
  }
}

async function copy(): Promise<void> {
  if (secret.value !== null) copied.value = await copyText(secret.value);
}

async function revoke(): Promise<void> {
  const item = revoking.value;
  revoking.value = null;
  if (item === null) return;
  error.value = "";
  try {
    await session.api.send("DELETE", `/api/v1/auth/tokens/${item.id}`);
  } catch (caught) {
    error.value = describe(caught);
  }
  await load();
}

function day(stamp: string | null): string {
  return stamp === null ? "–" : stamp.slice(0, 10);
}

onMounted(load);
</script>

<template>
  <div data-test="tokens-section">
  <fieldset class="group">
    <legend>{{ t("account.tokens.title") }}</legend>
    <p class="lead tight">{{ t("account.tokens.lead") }}</p>
    <p v-if="error" class="err" role="alert" data-test="tokens-error">{{ error }}</p>
    <div v-if="secret !== null" class="note" role="status">
      <p>{{ t("account.tokens.once") }}</p>
      <code data-test="token-secret">{{ secret }}</code>
      <div class="btn-row">
        <button class="btn small" type="button" data-test="token-copy" @click="copy">{{ t("account.tokens.copy") }}</button>
        <button class="btn small" type="button" data-test="token-hide" @click="secret = null">{{ t("account.tokens.hide") }}</button>
      </div>
      <p v-if="copied !== null" class="help" role="status" data-test="token-copy-result">
        {{ t(copied ? "account.tokens.copied" : "account.tokens.copy_failed") }}
      </p>
    </div>
    <ConfirmDialog
      v-if="revoking"
      danger
      :text="t('account.tokens.ask_revoke', { label: revoking.label })"
      :confirm-label="t('account.tokens.revoke')"
      @confirm="revoke"
      @cancel="revoking = null"
    />
    <table v-if="tokens.length > 0" class="table">
      <thead>
        <tr>
          <th>{{ t("account.tokens.label") }}</th>
          <th>{{ t("account.users.role") }}</th>
          <th>{{ t("account.tokens.created") }}</th>
          <th>{{ t("account.tokens.used") }}</th>
          <th>{{ t("account.tokens.expires") }}</th>
          <th />
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in tokens" :key="item.id" :data-test="`token-row-${item.id}`">
          <td>{{ item.label }}</td>
          <td>{{ t(`account.role.${item.role}`) }}</td>
          <td>{{ day(item.created_at) }}</td>
          <td>{{ day(item.last_used_at) }}</td>
          <td>{{ item.expires_at === null ? t("account.tokens.never") : day(item.expires_at) }}</td>
          <td>
            <button class="btn small" type="button" :data-test="`revoke-${item.id}`" @click="revoking = item">
              {{ t("account.tokens.revoke") }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-else class="help">{{ t("account.tokens.none") }}</p>

  </fieldset>

  <fieldset class="group">
    <legend>{{ t("account.tokens.create") }}</legend>
    <form class="form-stack" data-test="token-form" @submit.prevent="create">
      <div class="field">
        <label for="new-token-label">{{ t("account.tokens.label") }}</label>
        <input id="new-token-label" v-model="label" autocomplete="off" />
        <span v-if="labelIssue" class="err" data-test="issue-token-label">{{ labelIssue }}</span>
      </div>
      <div class="field">
        <label for="new-token-role">{{ t("account.users.role") }}</label>
        <select id="new-token-role" v-model="role">
          <option value="viewer">{{ t("account.role.viewer") }}</option>
          <option value="operator">{{ t("account.role.operator") }}</option>
        </select>
      </div>
      <div><button class="btn primary" type="submit" :disabled="busy">{{ t("account.tokens.create") }}</button></div>
    </form>
  </fieldset>
  </div>
</template>

<style scoped>
.note > * + * {
  margin-top: 10px;
}
.note code {
  display: block;
  word-break: break-all;
  padding: 8px 10px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 8px;
}
</style>

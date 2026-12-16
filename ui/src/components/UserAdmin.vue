<script setup lang="ts">
import { isOneOf } from "../guards";
import { fieldValue } from "../eventTarget";
import { computed, onMounted, reactive, ref } from "vue";
import { ApiError } from "../api/client";
import { ROLES, type Role, type UserItem } from "../api/types";
import { useSession } from "../stores/session";
import { t, translateError } from "../text";
import ConfirmDialog from "./ConfirmDialog.vue";

/** The users of the platform; only an operator sees this. Every change goes to the server at once. */
const MIN_LENGTH = 12;
const session = useSession();
const users = ref<UserItem[]>([]);
const error = ref("");
const created = reactive<{ name: string; password: string; role: Role }>({ name: "", password: "", role: "viewer" });
const createErrors = reactive({ name: "", password: "" });
type Question =
  | { kind: "disable" | "delete"; name: string }
  | { kind: "role"; name: string; role: string };
const asking = ref<Question | null>(null);
const editing = ref<string | null>(null);
const newPassword = ref("");
const passwordIssue = ref("");

const question = computed(() => {
  const what = asking.value;
  if (what === null) return null;
  if (what.kind === "role") {
    return t("account.users.ask_role", { name: what.name, role: t(`account.role.${what.role}`) });
  }
  return t(`account.users.ask_${what.kind}`, { name: what.name });
});

const confirmLabel = computed(() => {
  const kind = asking.value?.kind;
  return t(kind === "role" ? "account.users.change_role" : `account.users.${kind}`);
});

function describe(caught: unknown): string {
  return caught instanceof ApiError
    ? translateError({ code: caught.code, params: caught.params, message: caught.message })
    : t("error.unknown");
}

async function load(): Promise<void> {
  try {
    users.value = (await session.api.get<{ items: UserItem[] }>("/api/v1/auth/users")).items;
  } catch (error_) {
    error.value = describe(error_);
  }
}

async function change(name: string, body: Record<string, unknown>): Promise<boolean> {
  error.value = "";
  try {
    await session.api.send("PATCH", `/api/v1/auth/users/${encodeURIComponent(name)}`, body);
    await load();
    return true;
  } catch (error_) {
    error.value = describe(error_);
    await load();
    return false;
  }
}

/** A new role is saved only after the question: it logs that user out everywhere. */
function askRole(user: UserItem, event: Event): void {
  const role = fieldValue(event);
  if (!isOneOf(ROLES, role)) return;
  asking.value = role === user.role ? null : { kind: "role", name: user.name, role };
}

/** The chosen role while its question is open, else the saved one. */
function shownRole(user: UserItem): string {
  const what = asking.value;
  return what?.kind === "role" && what.name === user.name ? what.role : user.role;
}

async function create(): Promise<void> {
  createErrors.name = createErrors.password = error.value = "";
  if (created.password.length < MIN_LENGTH) {
    createErrors.password = t("account.password.too_short");
    return;
  }
  try {
    await session.api.send("POST", "/api/v1/auth/users", {
      name: created.name,
      password: created.password,
      role: created.role,
    });
    created.name = created.password = "";
    created.role = "viewer";
    await load();
  } catch (error_) {
    const text = describe(error_);
    if (error_ instanceof ApiError && error_.code === "user_exists") createErrors.name = text;
    else if (error_ instanceof ApiError && error_.code === "password_too_short") createErrors.password = text;
    else error.value = text;
  }
}

async function confirmed(): Promise<void> {
  const what = asking.value;
  asking.value = null;
  if (what === null) return;
  if (what.kind === "role") {
    await change(what.name, { role: what.role });
    return;
  }
  if (what.kind === "disable") {
    await change(what.name, { disabled: true });
    return;
  }
  error.value = "";
  try {
    await session.api.send("DELETE", `/api/v1/auth/users/${encodeURIComponent(what.name)}`);
  } catch (error_) {
    error.value = describe(error_);
  }
  await load();
}

function openPassword(name: string): void {
  editing.value = name;
  newPassword.value = "";
  passwordIssue.value = "";
}

async function savePassword(name: string): Promise<void> {
  passwordIssue.value = "";
  if (newPassword.value.length < MIN_LENGTH) {
    passwordIssue.value = t("account.password.too_short");
    return;
  }
  if (await change(name, { password: newPassword.value })) editing.value = null;
}

onMounted(load);
</script>

<template>
  <div data-test="users-section">
  <fieldset class="group">
    <legend>{{ t("account.users.title") }}</legend>
    <p v-if="error" class="err" role="alert" data-test="users-error">{{ error }}</p>
    <ConfirmDialog
      v-if="question"
      :danger="asking?.kind === 'delete'"
      :text="question"
      :confirm-label="confirmLabel"
      @confirm="confirmed"
      @cancel="asking = null"
    />
    <table class="table">
      <thead>
        <tr>
          <th>{{ t("account.users.name") }}</th>
          <th>{{ t("account.users.role") }}</th>
          <th>{{ t("account.users.state") }}</th>
          <th />
        </tr>
      </thead>
      <tbody>
        <template v-for="user in users" :key="user.name">
          <tr :data-test="`user-row-${user.name}`">
            <td>{{ user.name }}</td>
            <td>
              <select
                :data-test="`role-${user.name}`"
                :value="shownRole(user)"
                :disabled="user.name === session.name"
                :aria-label="t('account.users.role')"
                @change="askRole(user, $event)"
              >
                <option value="viewer">{{ t("account.role.viewer") }}</option>
                <option value="operator">{{ t("account.role.operator") }}</option>
              </select>
            </td>
            <td>{{ user.disabled ? t("account.users.locked") : t("account.users.active") }}</td>
            <td class="actions">
              <button
                class="btn small"
                type="button"
                :data-test="`password-open-${user.name}`"
                :disabled="user.name === session.name"
                @click="openPassword(user.name)"
              >
                {{ t("account.users.set_password") }}
              </button>
              <button
                v-if="user.disabled"
                class="btn small"
                type="button"
                :data-test="`enable-${user.name}`"
                @click="change(user.name, { disabled: false })"
              >
                {{ t("account.users.enable") }}
              </button>
              <button
                v-else
                class="btn small"
                type="button"
                :data-test="`disable-${user.name}`"
                :disabled="user.name === session.name"
                @click="asking = { kind: 'disable', name: user.name }"
              >
                {{ t("account.users.disable") }}
              </button>
              <button
                class="btn small"
                type="button"
                :data-test="`delete-${user.name}`"
                :disabled="user.name === session.name"
                @click="asking = { kind: 'delete', name: user.name }"
              >
                {{ t("account.users.delete") }}
              </button>
            </td>
          </tr>
          <tr v-if="editing === user.name">
            <td colspan="4">
              <div class="field">
                <label :for="`pw-${user.name}`">{{ t("account.users.new_password_for", { name: user.name }) }}</label>
                <input
                  :id="`pw-${user.name}`"
                  v-model="newPassword"
                  type="password"
                  autocomplete="new-password"
                  :data-test="`password-input-${user.name}`"
                />
                <span v-if="passwordIssue" class="err" :data-test="`issue-password-${user.name}`">{{ passwordIssue }}</span>
                <span v-else class="help">{{ t("account.users.password_note") }}</span>
              </div>
              <button class="btn primary small" type="button" :data-test="`password-save-${user.name}`" @click="savePassword(user.name)">
                {{ t("account.users.save_password") }}
              </button>
            </td>
          </tr>
        </template>
      </tbody>
    </table>

  </fieldset>

  <fieldset class="group">
    <legend>{{ t("account.users.create") }}</legend>
    <form class="form-stack" data-test="create-form" @submit.prevent="create">
      <div class="field">
        <label for="new-user-name">{{ t("account.users.name") }}</label>
        <input id="new-user-name" v-model="created.name" autocomplete="off" autocapitalize="none" required />
        <span v-if="createErrors.name" class="err" data-test="issue-new-name">{{ createErrors.name }}</span>
      </div>
      <div class="field">
        <label for="new-user-password">{{ t("account.password.new") }}</label>
        <input id="new-user-password" v-model="created.password" type="password" autocomplete="new-password" required />
        <span v-if="createErrors.password" class="err" data-test="issue-new-password">{{ createErrors.password }}</span>
        <span v-else class="help">{{ t("account.password.hint") }}</span>
      </div>
      <div class="field">
        <label for="new-user-role">{{ t("account.users.role") }}</label>
        <select id="new-user-role" v-model="created.role">
          <option value="viewer">{{ t("account.role.viewer") }}</option>
          <option value="operator">{{ t("account.role.operator") }}</option>
        </select>
      </div>
      <div><button class="btn primary" type="submit">{{ t("account.users.create") }}</button></div>
    </form>
  </fieldset>
  </div>
</template>

<style scoped>
.actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
</style>

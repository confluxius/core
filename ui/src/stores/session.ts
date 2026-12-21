import { defineStore } from "pinia";
import { useHealth } from "./health";
import { computed, ref } from "vue";
import { ApiClient } from "../api/client";
import type { LoginReply, Me, Role, UiStart } from "../api/types";
import { storedToken } from "../prefs";
import { startLanguage } from "../i18n";
import { language } from "../text";

export const useSession = defineStore("session", () => {
  const token = ref<string | null>(storedToken.read());
  const role = ref<Role | null>(null);
  /** The name of the account; empty for a token without a user. */
  const name = ref<string | null>(null);
  const start = ref<UiStart | null>(null);
  /** True after the server refused the token: the login page says why the user is back. */
  const expired = ref(false);
  /** True from the creation of the first user until the setup is finished. */
  const settingUp = ref(false);
  /** True for a viewer: the pages show what they hold but offer no change (the server refuses it anyway). */
  const readOnly = computed(() => role.value === "viewer");

  function forget(): void {
    token.value = null;
    role.value = null;
    name.value = null;
    storedToken.clear();
  }

  function expire(): void {
    forget();
    expired.value = true;
  }

  const api = new ApiClient({
    token: () => token.value,
    onUnauthorized: expire,
    onWritten: () => useHealth().refresh(),
  });

  function applyLanguage(): void {
    if (start.value) language.value = startLanguage(start.value);
  }

  async function loadStart(): Promise<void> {
    start.value = await api.get<UiStart>("/api/v1/ui/start");
    applyLanguage();
  }

  async function ensureStart(): Promise<void> {
    if (start.value === null) await loadStart();
  }

  async function login(name: string, password: string, remember: boolean): Promise<void> {
    const reply = await api.send<LoginReply>("POST", "/api/v1/auth/login", { name, password });
    token.value = reply.token;
    role.value = reply.role;
    expired.value = false;
    storedToken.write(reply.token, remember);
    await loadName();
  }

  /** The name of the account; a failure leaves it empty and the login stands. */
  async function loadName(): Promise<void> {
    try {
      const me = await api.get<Me>("/api/v1/auth/me");
      name.value = me.name ?? null;
    } catch {
      name.value = null;
    }
  }

  /**
   * Read who we are again after a reload. Any failure leaves the role unknown, which counts as
   * "not an operator"; a 401 logs out through the client.
   */
  async function loadRole(): Promise<void> {
    try {
      const me = await api.get<Me>("/api/v1/auth/me");
      role.value = me.role;
      name.value = me.name;
    } catch {
      role.value = null;
    }
  }

  async function logout(): Promise<void> {
    try {
      await api.send("POST", "/api/v1/auth/logout");
    } catch {
      // the server may be gone or the token already invalid; the session ends either way
    }
    forget();
  }

  async function setup(code: string, name: string, password: string): Promise<void> {
    await api.send("POST", "/api/v1/auth/setup", { code, name, password });
    await login(name, password, false);
    settingUp.value = true;
    await loadStart();
  }

  function finishSetup(): void {
    settingUp.value = false;
  }

  return {
    token, role, name, readOnly, start, expired, settingUp, api, expire,
    loadStart, ensureStart, login, loadRole, logout, setup, finishSetup,
  };
});

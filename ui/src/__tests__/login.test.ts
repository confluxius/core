import { instance } from "./helpers";
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import LoginView from "../views/LoginView.vue";

function reply(status: number, body?: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const START = { language: "de", setup_pending: false, setup_local: true, version: "1" };

async function open(fetchMock: ReturnType<typeof vi.fn>) {
  vi.stubGlobal("fetch", fetchMock);
  const pinia = createPinia();
  setActivePinia(pinia);
  const router = createAppRouter(createMemoryHistory());
  await router.push("/anmelden");
  await router.isReady();
  const wrapper = mount(LoginView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return { wrapper, router };
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("login view", () => {
  it("shows translated error for login_invalid without revealing the name", async () => {
    const body = { error: { code: "login_invalid", params: {}, message: "Invalid login" } };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(200, START))
      .mockResolvedValueOnce(reply(401, body));
    const { wrapper } = await open(fetchMock);
    await wrapper.get("#login-name").setValue("someone");
    await wrapper.get("#login-password").setValue("wrong");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    const alert = wrapper.get("[role=alert]").text();
    expect(alert).toContain("Name oder Passwort");
    expect(alert).not.toContain("someone");
  });

  it("keeps typed values after a failed login", async () => {
    const body = { error: { code: "login_invalid", params: {}, message: "x" } };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(200, START))
      .mockResolvedValueOnce(reply(401, body));
    const { wrapper } = await open(fetchMock);
    await wrapper.get("#login-name").setValue("someone");
    await wrapper.get("#login-password").setValue("wrong");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(instance(wrapper.get("#login-name").element, HTMLInputElement).value).toBe("someone");
    expect(instance(wrapper.get("#login-password").element, HTMLInputElement).value).toBe("wrong");
  });

  it("uses the platform language from start", async () => {
    const fetchMock = vi.fn().mockResolvedValue(reply(200, { ...START, language: "en" }));
    const { wrapper } = await open(fetchMock);
    expect(wrapper.get("label[for=login-name]").text()).toBe("Username");
  });

  it("a successful login goes to the device list", async () => {
    const login = { token: "t", role: "operator", expires_at: "2026-11-24T00:00:00Z" };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(200, START))
      .mockResolvedValueOnce(reply(200, login));
    const { wrapper, router } = await open(fetchMock);
    await wrapper.get("#login-name").setValue("admin");
    await wrapper.get("#login-password").setValue("pw");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe("/uebersicht"));
    expect(useSession().token).toBe("t");
  });

  it("a network failure is explained", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reply(200, START))
      .mockRejectedValueOnce(new TypeError("Failed to fetch"));
    const { wrapper } = await open(fetchMock);
    await wrapper.get("#login-name").setValue("a");
    await wrapper.get("#login-password").setValue("b");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(wrapper.get("[role=alert]").text()).toContain("erreichbar");
  });
});

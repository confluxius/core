import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { language } from "../text";
import SetupView from "../views/SetupView.vue";

function reply(status: number, body?: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const base = { language: "de", setup_local: true, version: "1" };

async function boot(start: object, path: string, token: string | null = null) {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(200, start)));
  if (token) sessionStorage.setItem("confluxius.token", token);
  const pinia = createPinia();
  setActivePinia(pinia);
  const router = createAppRouter(createMemoryHistory());
  await router.push(path);
  await router.isReady();
  return { pinia, router };
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("route guard", () => {
  it("redirects to setup while setup_pending", async () => {
    const { router } = await boot({ ...base, setup_pending: true }, "/anmelden");
    expect(router.currentRoute.value.path).toBe("/einrichtung");
  });

  it("sends a visitor without a token to the login", async () => {
    const { router } = await boot({ ...base, setup_pending: false }, "/geraete");
    expect(router.currentRoute.value.path).toBe("/anmelden");
  });

  it("lets a logged in user in and keeps them off the login page", async () => {
    const { router } = await boot({ ...base, setup_pending: false }, "/anmelden", "tok");
    expect(router.currentRoute.value.path).toBe("/uebersicht");
  });

  it("the setup page is closed once a user exists", async () => {
    const { router } = await boot({ ...base, setup_pending: false }, "/einrichtung");
    expect(router.currentRoute.value.path).toBe("/anmelden");
  });
});

describe("setup view", () => {
  it("non-local client sees the where-is-the-code hint", async () => {
    const start = { ...base, setup_pending: true, setup_local: false };
    const { pinia, router } = await boot(start, "/einrichtung");
    const wrapper = mount(SetupView, { global: { plugins: [pinia, router] } });
    await flushPromises();
    expect(wrapper.text()).toContain("setup-code.txt");
    expect(wrapper.find("input").exists()).toBe(false);
  });

  it("shows the explained password rule when the server refuses a short password", async () => {
    const start = { ...base, setup_pending: true };
    const { pinia, router } = await boot(start, "/einrichtung");
    const wrapper = mount(SetupView, { global: { plugins: [pinia, router] } });
    await flushPromises();
    await wrapper.get("[data-test=choose-new]").trigger("click");
    const body = { error: { code: "password_too_short", params: {}, message: "short" } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(422, body)));
    await wrapper.get("#setup-code").setValue("K7M2-PX9R-W4TD");
    await wrapper.get("#setup-name").setValue("admin");
    await wrapper.get("#setup-password").setValue("kurz");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(wrapper.get("#setup-password").attributes("aria-invalid")).toBe("true");
    expect(wrapper.text()).toContain("zu kurz");
  });
});

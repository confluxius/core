import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import AppShell from "../components/AppShell.vue";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import { mockApi, reply, START } from "./helpers";

const HEALTH = { status: "ok", mode: "normal", version: "1" };

const UPDATE = { current: "0.1.0", latest: null, newer: false, checked_at: null, url: null, enabled: true };

async function open(
  health: Response | (() => Response | Promise<Response>),
  update: Response = reply(200, UPDATE),
) {
  const api = mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/health": health,
    "GET /api/v1/system/update": update,
    "POST /api/v1/auth/logout": reply(204),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/stammdaten");
  await router.isReady();
  const wrapper = mount(AppShell, {
    slots: { default: "<p data-test=content>inhalt</p>" },
    global: { plugins: [pinia, router] },
  });
  await flushPromises();
  return { wrapper, router, api };
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("app shell", () => {
  it("the top bar carries the appearance switch", async () => {
    const { wrapper } = await open(reply(200, HEALTH));
    expect(wrapper.find("header [data-test=theme-switch]").exists()).toBe(true);
  });

  it("the backup page is a real link and nothing is locked any more", async () => {
    const { wrapper } = await open(reply(200, HEALTH));
    expect(wrapper.get("a[href='/sicherung']").text()).toContain("Sicherung");
    expect(wrapper.find("[data-test=nav-locked]").exists()).toBe(false);
  });

  it("the notifications stand after the automations", async () => {
    const { wrapper } = await open(reply(200, HEALTH));
    const links = wrapper.findAll("nav a").map((a) => a.attributes("href"));
    expect(links.indexOf("/benachrichtigungen")).toBe(links.indexOf("/automationen") + 1);
    expect(wrapper.get("a[href='/benachrichtigungen'] path").attributes("d")).not.toBe("");
  });

  it("the overview and the account page are real links", async () => {
    const { wrapper } = await open(reply(200, HEALTH));
    expect(wrapper.find("a[href='/uebersicht']").exists()).toBe(true);
    expect(wrapper.find("a[href='/konto']").exists()).toBe(true);
  });

  it("active entries are real links and the current page is marked", async () => {
    const { wrapper } = await open(reply(200, HEALTH));
    const current = wrapper.get("a[aria-current=page]");
    expect(current.attributes("href")).toBe("/stammdaten");
    expect(wrapper.find("a[href='/geraete']").exists()).toBe(true);
  });

  it("the running version stands behind the name in the side navigation", async () => {
    const { wrapper } = await open(reply(200, HEALTH));
    const word = wrapper.get("nav .brand .word");
    expect(word.text()).toBe("confluxiusv0.1.0");
    expect(word.get("[data-test=running-version]").text()).toBe("v0.1.0");
  });

  it("without an answer about the version the navigation shows only the name", async () => {
    const { wrapper } = await open(reply(200, HEALTH), reply(503, { detail: "x" }));
    expect(wrapper.find("[data-test=running-version]").exists()).toBe(false);
    expect(wrapper.get("nav .brand .word").text()).toBe("confluxius");
  });

  it("the version is asked once for the page, not per view", async () => {
    const { api } = await open(reply(200, HEALTH));
    const asked = api.calls.filter((c) => c.key === "GET /api/v1/system/update").length;
    expect(asked).toBe(1);
  });

  it("shows the slot and the overall state", async () => {
    const { wrapper } = await open(reply(200, HEALTH));
    expect(wrapper.get("[data-test=content]").text()).toBe("inhalt");
    expect(wrapper.get("[data-test=health]").text()).toContain("Alles in Ordnung");
  });

  it("a degraded platform is named, not only coloured", async () => {
    const { wrapper } = await open(reply(200, { ...HEALTH, status: "degraded" }));
    expect(wrapper.get("[data-test=health]").text()).toContain("Eingeschränkt");
  });

  it("connection lost shown in top bar", async () => {
    const { wrapper } = await open(() => {
      throw new TypeError("Failed to fetch");
    });
    expect(wrapper.get("[data-test=health]").text()).toContain("Verbindung unterbrochen");
  });

  it("sign out ends the session and returns to the login", async () => {
    const { wrapper, router } = await open(reply(200, HEALTH));
    await wrapper.get("[data-test=logout]").trigger("click");
    await flushPromises();
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe("/anmelden"));
    expect(useSession().token).toBeNull();
  });
});

describe("the order of the menu", () => {
  it("has the overview first, the exports and automations under the devices, and the log at the end", async () => {
    const { wrapper } = await open(reply(200, HEALTH));
    expect(wrapper.findAll("nav a").map((a) => a.attributes("href"))).toEqual([
      "/uebersicht", "/auswertung", "/geraete", "/exporte", "/automationen", "/benachrichtigungen", "/stammdaten", "/konto", "/sicherung", "/protokoll",
    ]);
  });
});

describe("the width of the page", () => {
  it("is wider only where many tiles stand side by side (the choice of the device type)", async () => {
    const { wrapper, router } = await open(reply(200, HEALTH));
    expect(wrapper.get("main.page").classes()).not.toContain("wide");
    await router.push("/geraete/neu");
    await flushPromises();
    expect(wrapper.get("main.page").classes()).toContain("wide");
  });
});

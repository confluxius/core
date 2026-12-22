import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import RestartBar from "../components/RestartBar.vue";
import RestartButton from "../components/RestartButton.vue";
import { useHealth } from "../stores/health";
import { useSession } from "../stores/session";
import { language } from "../text";
import { mockApi, reply, START } from "./helpers";

const HEALTH = "GET /api/v1/health";
const WRITE = "PUT /api/v1/config/master";

function health(restart: boolean) {
  return reply(200, { status: "ok", mode: "normal", version: "1", config_version: { restart_required: restart } });
}

let mounted: VueWrapper[] = [];

function platform(restart: () => boolean, extra: Record<string, Response> = {}) {
  const api = mockApi({
    [HEALTH]: () => health(restart()),
    [WRITE]: reply(200, { ok: true }),
    "POST /api/v1/system/restart": reply(200, { ok: true }),
    ...extra,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().start = { ...START, language: "de", restart_available: true };
  return { api, pinia };
}

function show(component: typeof RestartBar | typeof RestartButton, pinia: ReturnType<typeof createPinia>) {
  const wrapper = mount(component, { global: { plugins: [pinia] } });
  mounted.push(wrapper);
  return wrapper;
}

async function polling() {
  useHealth().start();
  await flushPromises();
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  mounted.forEach((w) => w.unmount());
  mounted = [];
  useHealth().stop();
  vi.unstubAllGlobals();
});

describe("the bar for a waiting restart", () => {
  it("is there only while something waits", async () => {
    let waits = false;
    const { pinia } = platform(() => waits);
    const bar = show(RestartBar, pinia);
    await polling();
    expect(bar.find("[data-test=restart-bar]").exists()).toBe(false);
    waits = true;
    await useHealth().poll();
    await flushPromises();
    expect(bar.get("[data-test=restart-bar]").text()).toContain("Eine Änderung wirkt erst nach einem Neustart.");
    // the way on is the main button here, not one of many
    expect(bar.get("[data-test=restart-button]").classes()).toContain("primary");
  });

  it("appears after a change without waiting for the next poll", async () => {
    let waits = false;
    const { pinia } = platform(() => waits);
    const bar = show(RestartBar, pinia);
    await polling();
    waits = true;
    await useSession().api.send("PUT", "/api/v1/config/master", {});
    await flushPromises();
    expect(bar.find("[data-test=restart-bar]").exists()).toBe(true);
  });

  it("asks nothing after a change while nobody watches the state", async () => {
    const { api } = platform(() => false);
    await useSession().api.send("PUT", "/api/v1/config/master", {});
    await flushPromises();
    expect(api.calls.map((c) => c.key)).toEqual([WRITE]);
  });

  it("replaces the buttons of the pages while it shows", async () => {
    let waits = false;
    const { pinia } = platform(() => waits);
    const button = show(RestartButton, pinia);
    await polling();
    expect(button.find("[data-test=restart-button]").exists()).toBe(true);
    waits = true;
    await useHealth().poll();
    await flushPromises();
    expect(button.find("[data-test=restart-button]").exists()).toBe(false);
  });

  it("offers no button to someone who may only look", async () => {
    const { pinia } = platform(() => true);
    useSession().role = "viewer";
    const bar = show(RestartBar, pinia);
    await polling();
    expect(bar.find("[data-test=restart-bar]").exists()).toBe(true);
    expect(bar.find("[data-test=restart-button]").exists()).toBe(false);
  });

  it("stays while the platform restarts, whatever the state says meanwhile", async () => {
    let waits = true;
    const { pinia } = platform(() => waits);
    const bar = show(RestartBar, pinia);
    await polling();
    await bar.get("[data-test=restart-button]").trigger("click");
    await flushPromises();
    waits = false;
    await useHealth().poll();
    await flushPromises();
    expect(bar.find("[data-test=restarting]").exists()).toBe(true);
  });
});

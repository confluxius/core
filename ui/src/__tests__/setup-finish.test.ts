import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import SetupView from "../views/SetupView.vue";
import { masterDoc, mockApi, reply, START, ZONES } from "./helpers";

let mounted: VueWrapper | null = null;

/** The first-time setup up to its last step; `restart` is what saving the master data says. */
async function finished(restart: boolean, lastStep = 3) {
  mockApi({
    "GET /api/v1/ui/start": reply(200, { ...START, setup_pending: true, restart_available: false }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/config/timezones": reply(200, ZONES),
    "PUT /api/v1/config/master": reply(200, { ok: true, revision: 3, restart_required: restart }),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  const router = createAppRouter(createMemoryHistory());
  await router.push("/einrichtung");
  await router.isReady();
  vi.spyOn(useSession(), "setup").mockResolvedValue();
  const wrapper = mount(SetupView, { global: { plugins: [pinia, router] } });
  mounted = wrapper;
  await flushPromises();
  await wrapper.get("[data-test=choose-new]").trigger("click");
  await wrapper.get("form").trigger("submit");
  await flushPromises();
  if (lastStep === 3) {
    await wrapper.get("form").trigger("submit");
    await flushPromises();
  }
  return { wrapper, router };
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the last step of the first-time setup", () => {
  it("says that the setup is done and where a device is added", async () => {
    const { wrapper } = await finished(false);
    expect(wrapper.get("h1").text()).toBe("Einrichtung abgeschlossen");
    expect(wrapper.get("li[aria-current=step]").text()).toContain("Fertig");
    expect(wrapper.text()).toContain("+ Gerät einrichten");
    expect(wrapper.get("[data-test=setup-finish]").text()).toBe("Zur Geräteliste");
    expect(wrapper.find("[data-test=setup-restart]").exists()).toBe(false);
    expect(wrapper.find("[data-test=restart-hint]").exists()).toBe(false);
  });

  it("speaks of a restart only when one is needed, and that one can go on before it", async () => {
    const { wrapper } = await finished(true);
    const note = wrapper.get("[data-test=setup-restart]").text();
    expect(note).toContain("Neustart");
    expect(note).toContain("weitermachen");
    expect(note).not.toContain("systemctl");
    expect(wrapper.find("[data-test=restart-hint]").exists()).toBe(true);
  });
});

describe("the text beside the first-time setup", () => {
  const aside = (w: VueWrapper) => w.get(".side").text();

  it("asks for the code only in the first step", async () => {
    const { wrapper } = await finished(false, 2);
    expect(aside(wrapper)).toContain("Stammdaten");
    expect(aside(wrapper)).not.toContain("Einmalcode");
  });

  it("says that the setup is done in the last step", async () => {
    const { wrapper } = await finished(false);
    expect(aside(wrapper)).toContain("abgeschlossen");
    expect(aside(wrapper)).not.toContain("Einmalcode");
  });
});

describe("the first-time setup from the home network", () => {
  it("goes on with the master data although the server closes the setup with the first user", async () => {
    let created = false;
    mockApi({
      "GET /api/v1/ui/start": () => reply(200, { ...START, setup_pending: !created, setup_local: !created }),
      "POST /api/v1/auth/setup": () => {
        created = true;
        return reply(201, {});
      },
      "POST /api/v1/auth/login": reply(200, { token: "tok", role: "operator" }),
      "GET /api/v1/auth/me": reply(200, { name: "admin", role: "operator" }),
      "GET /api/v1/config/master": reply(200, masterDoc()),
      "GET /api/v1/config/timezones": reply(200, ZONES),
    });
    const pinia = createPinia();
    setActivePinia(pinia);
    const router = createAppRouter(createMemoryHistory());
    await router.push("/einrichtung");
    await router.isReady();
    const wrapper = mount(SetupView, { global: { plugins: [pinia, router] } });
    mounted = wrapper;
    await flushPromises();
    await wrapper.get("[data-test=choose-new]").trigger("click");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(useSession().start?.setup_local).toBe(false);
    expect(wrapper.text()).not.toContain("setup-code.txt");
    expect(wrapper.get("li[aria-current=step]").text()).toContain("Stammdaten");
  });
});

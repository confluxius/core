import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import DevicesView from "../views/DevicesView.vue";
import { mockApi, reply, START } from "./helpers";

const DEVICES = {
  items: [
    { uid: "d1", integration: "dev", instance: "a", device_key: "k1", name: "Dach", manufacturer: "Example", model: "EX", firmware: null },
  ],
};

async function open(state: string | undefined) {
  mockApi({
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/entities": reply(200, { items: [] }),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, {
      items: [{ id: "a", plugin: "dev", state: "running", ...(state ? { profile_check_state: state } : {}) }],
    }),
    "GET /api/v1/ui/start": reply(200, START),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete");
  await router.isReady();
  const wrapper = mount(DevicesView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return wrapper;
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("the state of the profile check in the list of devices", () => {
  it("says nothing where no check is needed or the platform does not tell", async () => {
    expect((await open("not_required")).find("[data-test=profile-check-d1]").exists()).toBe(false);
    expect((await open(undefined)).find("[data-test=profile-check-d1]").exists()).toBe(false);
  });

  it("tells that a confirmed profile is read only", async () => {
    const note = (await open("confirmed")).get("[data-test=profile-check-d1]");
    expect(note.text()).toContain("bestätigt");
    expect(note.text()).toContain("nur Lesen");
  });

  it("suggests a new check after a changed firmware, calmly", async () => {
    const note = (await open("firmware_changed")).get("[data-test=profile-check-d1]");
    expect(note.text()).toContain("Firmware");
    expect(note.classes()).not.toContain("bad");
  });

  it("suggests a check of an unconfirmed profile, calmly", async () => {
    const note = (await open("unconfirmed")).get("[data-test=profile-check-d1]");
    expect(note.text()).toContain("noch nicht am Gerät geprüft");
    expect(note.text()).toContain("Display");
    expect(note.classes()).not.toContain("bad");
  });
});

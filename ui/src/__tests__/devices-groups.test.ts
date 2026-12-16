import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import DevicesView from "../views/DevicesView.vue";
import { mockApi, reply, START, defined } from "./helpers";

const DEVICES = {
  items: [
    { uid: "d1", integration: "meter", device_key: "k1", name: "Iskra", manufacturer: "Iskraemeco", model: "", firmware: null },
    { uid: "d2", integration: "meter", device_key: "k2", name: "Landis", manufacturer: "Landis+Gyr", model: "", firmware: null },
    { uid: "d3", integration: "shelly", device_key: "k3", name: "Licht", manufacturer: "Shelly", model: "", firmware: null },
  ],
};
const INTEGRATIONS = {
  items: [
    { id: "iskra", plugin: "meter", state: "running" },
    { id: "landis", plugin: "meter", state: "running" },
    { id: "licht", plugin: "shelly", state: "running" },
  ],
};

async function open(devices = DEVICES) {
  mockApi({
    "GET /api/v1/devices": reply(200, devices),
    "GET /api/v1/entities": reply(200, { items: [] }),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, INTEGRATIONS),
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

describe("device groups", () => {
  it("each visible group is a fieldset with its title and count in the legend", async () => {
    const wrapper = await open();
    const frames = wrapper.findAll("fieldset.group");
    expect(frames).toHaveLength(2);
    const meter = defined(frames.find((f) => f.attributes("data-plugin") === "meter"));
    expect(meter.element.firstElementChild?.tagName).toBe("LEGEND");
    expect(meter.get("legend .n").text()).toBe("2");
    expect(meter.get("legend").text()).toMatch(/\S+\s+2$/);
    expect(meter.findAll("li.row")).toHaveLength(2);
    expect(wrapper.find("section.group h2").exists()).toBe(false);
  });

  it("a filtered list shows only the frame of that group", async () => {
    const wrapper = await open();
    await defined(wrapper.findAll(".chip").find((c) => c.text().includes("Shelly") || c.text().toLowerCase().includes("shelly"))).trigger("click");
    expect(wrapper.findAll("fieldset.group")).toHaveLength(1);
  });

  it("an empty list shows the hint and no frame", async () => {
    const wrapper = await open({ items: [] });
    expect(wrapper.find("fieldset").exists()).toBe(false);
    expect(wrapper.find("p.help").exists()).toBe(true);
  });
});

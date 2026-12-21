import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, getActivePinia, setActivePinia, type Pinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { h } from "vue";
import { createMemoryHistory } from "vue-router";
import AppShell from "../components/AppShell.vue";
import { createAppRouter } from "../router";
import { useHelp } from "../stores/help";
import { useSession } from "../stores/session";
import AddDeviceView from "../views/AddDeviceView.vue";
import { masterDoc, mockApi, reply, SETUP_SHELLY, START } from "./helpers";

const PLUGINS = {
  items: [
    { id: "growatt", name: "Growatt", form: [], suggested_roles: {}, setup: SETUP_SHELLY },
    { id: "unmapped", name: "Ohne Hilfe", form: [], suggested_roles: {}, setup: SETUP_SHELLY },
  ],
};

async function open(existing?: Pinia) {
  mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, PLUGINS),
    "GET /api/v1/system/ports": reply(200, { ports: [] }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
  });
  const pinia = existing ?? createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete/neu");
  await router.isReady();
  const wrapper = mount(AddDeviceView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return wrapper;
}

const mounted: VueWrapper[] = [];

afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount();
});

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});

describe("the wizard names the help of the chosen device", () => {
  it("sets the context of the plugin, shows a link, and clears it on leaving", async () => {
    const wrapper = await open();
    const help = useHelp();
    expect(help.context).toBeNull();
    expect(wrapper.find("[data-test=help-more]").exists()).toBe(false);

    await wrapper.get("[data-test=kind-growatt]").trigger("click");
    await flushPromises();
    expect(help.context).toEqual({ page: "geraet-einrichten", anchor: "growatt-wechselrichter" });
    await wrapper.get("[data-test=help-more]").trigger("click");
    expect(help.topic).toEqual(help.context);

    wrapper.unmount();
    expect(help.context).toBeNull();
  });

  it("sets no context and shows no link for a plugin without a section", async () => {
    const wrapper = await open();
    await wrapper.get("[data-test=kind-unmapped]").trigger("click");
    await flushPromises();
    expect(useHelp().context).toBeNull();
    expect(wrapper.find("[data-test=help-more]").exists()).toBe(false);
  });

  it("starts without the context of a device left through the nav rail", async () => {
    const first = await open();
    await first.get("[data-test=kind-growatt]").trigger("click");
    await flushPromises();
    const pinia = getActivePinia();
    first.unmount(); // the wizard store keeps the plugin: leaving by the rail does not reset it
    const help = useHelp();
    help.open({ page: "uebersicht" });
    await open(pinia);
    expect(help.context).toBeNull();
    expect(help.topic).toEqual({ page: "uebersicht" });
  });

  it("the ? button of the shell opens the section of the chosen device", async () => {
    mockApi({
      "GET /api/v1/ui/start": reply(200, START),
      "GET /api/v1/setup/plugins": reply(200, PLUGINS),
      "GET /api/v1/system/ports": reply(200, { ports: [] }),
      "GET /api/v1/config/master": reply(200, masterDoc()),
      "GET /api/v1/integrations": reply(200, { items: [] }),
      "GET /api/v1/health": reply(200, { status: "ok", mode: "normal", version: "1" }),
      "GET /api/v1/system/update": reply(503, { detail: "x" }),
    });
    const pinia = createPinia();
    setActivePinia(pinia);
    const help = useHelp();
    useSession().token = "tok";
    const router = createAppRouter(createMemoryHistory());
    await router.push("/geraete/neu");
    await router.isReady();
    const wrapper = mount(
      { render: () => h(AppShell, null, { default: () => h(AddDeviceView) }) },
      { global: { plugins: [pinia, router] } },
    );
    mounted.push(wrapper);
    await flushPromises();
    await wrapper.get("[data-test=kind-growatt]").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test=help-button]").trigger("click");
    expect(help.topic).toEqual({ page: "geraet-einrichten", anchor: "growatt-wechselrichter" });
  });
});

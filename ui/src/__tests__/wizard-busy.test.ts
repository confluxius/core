import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { masterDoc, mockApi, reply, SETUP_METER, START } from "./helpers";

const PLUGINS = { items: [{ id: "meter", name: "Zähler", form: [], suggested_roles: {}, profiles: [], setup: SETUP_METER }] };
const PORTS = {
  ports: [{ device: "/dev/ttyUSB0", path: "p0", vendor_id: null, product_id: null, serial: null, description: "Lesekopf", busy: null }],
};

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("wizard waiting indicator", () => {
  it("shows a spinner while the platform listens, and removes it afterwards", async () => {
    let finish: (value: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => {
      finish = resolve;
    });
    mockApi({
      "GET /api/v1/ui/start": reply(200, START),
      "GET /api/v1/setup/plugins": reply(200, PLUGINS),
      "GET /api/v1/system/ports": reply(200, PORTS),
      "GET /api/v1/config/master": reply(200, masterDoc()),
      "GET /api/v1/integrations": reply(200, { items: [] }),
      "POST /api/v1/system/listen": () => pending,
    });
    const pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    const router = createAppRouter(createMemoryHistory());
    await router.push("/geraete/neu");
    await router.isReady();
    const wrapper = mount(AddDeviceView, { global: { plugins: [pinia, router] } });
    await flushPromises();
    await wrapper.get("[data-test=kind-meter]").trigger("click");
    await flushPromises();
    await wrapper.get("[data-test='port-/dev/ttyUSB0']").setValue(true);
    await wrapper.get("[data-test=wizard-next]").trigger("click");
    await flushPromises();
    const waiting = wrapper.get("[data-test=listening]");
    expect(waiting.find("[data-test=spinner]").exists()).toBe(true);
    expect(waiting.attributes("role")).toBe("status");
    finish(reply(200, { found: null, tried: [], items: [] }));
    await flushPromises();
    expect(wrapper.find("[data-test=spinner]").exists()).toBe(false);
  });
});

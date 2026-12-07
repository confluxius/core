import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { attachment, masterDoc, mockApi, reply, START } from "./helpers";

const TCP = { key: "modbus_tcp", adapter: "modbus_tcp", serial_bus: false, label: "Modbus TCP", default_port: 502 };
const RTU = { key: "rtu_over_tcp", adapter: "modbus_rtu", serial_bus: true, label: "RTU über TCP", default_port: 8899 };

// a plugin with one profile and no profile step, as the Growatt plugin is
function plugin(kinds: string[]) {
  return {
    id: "growatt",
    name: "Growatt",
    form: [],
    suggested_roles: {},
    setup: {
      attachment: attachment("serial", { adapter: "modbus_rtu", kinds, tcp_modes: [TCP, RTU] }),
      steps: ["connection", "address", "test", "name"],
    },
    profiles: [
      {
        key: "mic_min_tl_x",
        manufacturer: "Growatt",
        model: "MIC/MIN TL-X",
        variants: [{ name: "modbus", defaults: {} }],
        verification: "unverified",
      },
    ],
  };
}

async function open(kinds: string[]) {
  mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, { items: [plugin(kinds)] }),
    "GET /api/v1/system/ports": reply(200, { ports: [] }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
    "GET /api/v1/setup/resources": reply(200, { items: [] }),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete/neu");
  await router.isReady();
  const wrapper = mount(AddDeviceView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  const wizard = useWizard();
  wizard.choosePlugin("growatt");
  await flushPromises();
  return { wrapper, wizard };
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("a plugin with a single profile and no profile step", () => {
  it("carries the profile and its variant when the person picks the network", async () => {
    const { wrapper, wizard } = await open(["serial", "tcp"]);
    await wrapper.get("[data-test=attachment-tcp]").setValue(true);
    expect(wizard.profile).toBe("mic_min_tl_x");
    expect(wizard.variant).toBe("modbus");
  });

  it("carries them when the plugin offers the network only", async () => {
    const { wizard } = await open(["tcp"]);
    expect(wizard.attachmentKind).toBe("tcp");
    expect(wizard.profile).toBe("mic_min_tl_x");
    expect(wizard.variant).toBe("modbus");
  });

  it("carries them when the person picks the serial line", async () => {
    const { wrapper, wizard } = await open(["serial", "tcp"]);
    await wrapper.get("[data-test=attachment-serial]").setValue(true);
    expect(wizard.profile).toBe("mic_min_tl_x");
    expect(wizard.variant).toBe("modbus");
  });
});

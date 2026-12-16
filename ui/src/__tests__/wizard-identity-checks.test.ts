import type { TestResult } from "../api/types";
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { masterDoc, mockApi, reply, SETUP_SCHUECO, START } from "./helpers";

const PLUGINS = {
  items: [
    {
      id: "schueco_inverter",
      name: "Wechselrichter",
      form: [],
      suggested_roles: {},
      setup: SETUP_SCHUECO,
      profiles: [],
    },
  ],
};

function tested(checks?: string[]): TestResult {
  return {
    ok: true,
    problem: null,
    state: "ok",
    device: {},
    identity: { model: "5400", firmware: "1.2", serial: null, ...(checks === undefined ? {} : { checks }) },
    entities: [],
    items: [],
  };
}

async function atTest(checks?: string[]) {
  mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, PLUGINS),
    "GET /api/v1/system/ports": reply(200, { ports: [] }),
    "GET /api/v1/config/master": reply(200, masterDoc()),
    "GET /api/v1/integrations": reply(200, { items: [] }),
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
  wizard.choosePlugin("schueco_inverter");
  wizard.resource = { kind: "serial", device: "/dev/ttyUSB0", adapter: "schueco" };
  wizard.address = 1;
  await flushPromises(); // the watch of the connection data runs now, not after the result is set
  wizard.testResult = tested(checks);
  wizard.step = wizard.steps.indexOf("test");
  await flushPromises();
  return { wrapper, wizard };
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("the warnings of the identity check at the test step", () => {
  it("warns when the model does not fit the chosen class", async () => {
    const { wrapper } = await atTest(["model_mismatch"]);
    expect(wrapper.get("[data-test=identity-warning-model_mismatch]").text()).toContain("nicht zu dieser Geräteklasse");
  });

  it("warns when the firmware is out of range", async () => {
    const { wrapper } = await atTest(["firmware_out_of_range"]);
    expect(wrapper.get("[data-test=identity-warning-firmware_out_of_range]").text()).toContain("Firmware");
  });

  it("shows both warnings when both apply", async () => {
    const { wrapper } = await atTest(["model_mismatch", "firmware_out_of_range"]);
    expect(wrapper.findAll("[data-test^=identity-warning-]")).toHaveLength(2);
  });

  it("says nothing for an unknown firmware", async () => {
    const { wrapper } = await atTest(["firmware_unknown"]);
    expect(wrapper.find("[data-test^=identity-warning-]").exists()).toBe(false);
  });

  it("says nothing when the checks are empty or missing", async () => {
    expect((await atTest([])).wrapper.find("[data-test^=identity-warning-]").exists()).toBe(false);
    expect((await atTest()).wrapper.find("[data-test^=identity-warning-]").exists()).toBe(false);
  });

  it("does not block going on", async () => {
    const { wrapper, wizard } = await atTest(["model_mismatch"]);
    expect(wizard.testResult?.ok).toBe(true);
    expect(wrapper.get("[data-test=wizard-next]").attributes("disabled")).toBeUndefined();
  });
});

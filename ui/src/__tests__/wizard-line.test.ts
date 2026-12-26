import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import type { SerialPortInfo } from "../api/types";
import StepSummary from "../components/wizard/StepSummary.vue";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useWizard } from "../stores/wizard";
import { language } from "../text";
import AddDeviceView from "../views/AddDeviceView.vue";
import { attachment, instance, masterDoc, mockApi, reply, START } from "./helpers";

const FIELDS = ["baudrate", "parity", "stopbits"];

function port(name: string, extra: Partial<SerialPortInfo> = {}): SerialPortInfo {
  return { device: `/dev/${name}`, path: name, vendor_id: null, product_id: null, serial: null, description: name, busy: null, ...extra };
}

/** The connection step of a meter (SDM630: 9600 8N1 by its profile) with a free and a used port. */
async function open(adapter = "modbus_rtu") {
  const defaults = { baudrate: 9600, bytesize: 8, parity: "N", stopbits: 1, address: 1 };
  const plugin = {
    id: "zaehler",
    name: "Zähler",
    form: [],
    suggested_roles: {},
    setup: { attachment: attachment("serial", { adapter, kinds: ["serial"], shared: true }), steps: ["connection", "address", "test", "name"] },
    profiles: [{ key: "sdm630", manufacturer: "Eastron", model: "SDM630", variants: [{ name: "serial", defaults }] }],
  };
  mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/setup/plugins": reply(200, { items: [plugin] }),
    "GET /api/v1/system/ports": reply(200, {
      ports: [port("frei"), port("andere"), port("bus", { busy: "resource:bus1", busy_adapter: adapter })],
    }),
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
  wizard.choosePlugin("zaehler");
  await flushPromises();
  return { wrapper, wizard };
}

type W = Awaited<ReturnType<typeof open>>["wrapper"];

const choose = (wrapper: W, name: string) => wrapper.get(`[data-test="port-/dev/${name}"]`).setValue(true);
const shown = (wrapper: W) => FIELDS.filter((f) => wrapper.find(`[data-test=${f}]`).exists());
const locked = (wrapper: W) => wrapper.get("[data-test=wizard-next]").attributes("disabled") !== undefined;
const baudrate = (wrapper: W) => instance(wrapper.get("[data-test=baudrate]").element, HTMLInputElement).value;

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("the line settings of a Modbus device on a serial port", () => {
  it("are asked once a port is chosen, filled in from the profile", async () => {
    const { wrapper } = await open();
    expect(shown(wrapper)).toEqual([]);
    await choose(wrapper, "frei");
    expect(shown(wrapper)).toEqual(FIELDS);
    expect(baudrate(wrapper)).toBe("9600");
    expect(locked(wrapper)).toBe(false);
  });

  it("stand together in a titled group", async () => {
    const { wrapper } = await open();
    await choose(wrapper, "frei");
    for (const field of FIELDS) {
      expect(wrapper.get(`[data-test=${field}]`).element.closest("fieldset")?.querySelector("legend")?.textContent).toBe("Einstellungen der Leitung");
    }
  });

  it("go to the connection as they were typed", async () => {
    const { wrapper, wizard } = await open();
    await choose(wrapper, "frei");
    await wrapper.get("[data-test=baudrate]").setValue("19200");
    await wrapper.get("[data-test=parity]").setValue("E");
    await wrapper.get("[data-test=stopbits]").setValue(2);
    expect(wizard.resource).toEqual({
      kind: "serial", adapter: "modbus_rtu", device: "/dev/frei", baudrate: 19200, bytesize: 8, parity: "E", stopbits: 2,
    });
  });

  it.each(["", "schnell", "49", "4000001", "96.5"])("keep the person at the step while the baud rate is %j", async (text) => {
    const { wrapper } = await open();
    await choose(wrapper, "frei");
    await wrapper.get("[data-test=baudrate]").setValue(text);
    expect(locked(wrapper)).toBe(true);
    expect(baudrate(wrapper)).toBe(text);
    await wrapper.get("[data-test=baudrate]").setValue("19200");
    expect(locked(wrapper)).toBe(false);
  });

  it("make an earlier test void when they change", async () => {
    const { wrapper, wizard } = await open();
    await choose(wrapper, "frei");
    wizard.testResult = { ok: true, state: "ok", entities: [], items: [] };
    await wrapper.get("[data-test=baudrate]").setValue("19200");
    expect(wizard.testResult).toBeNull();
  });

  it("are still there after a look at the next step", async () => {
    const { wrapper, wizard } = await open();
    await choose(wrapper, "frei");
    await wrapper.get("[data-test=baudrate]").setValue("19200");
    wizard.next();
    await flushPromises();
    await wrapper.get("[data-test=wizard-back]").trigger("click");
    expect(baudrate(wrapper)).toBe("19200");
  });

  it("start from the profile again at another port", async () => {
    const { wrapper } = await open();
    await choose(wrapper, "frei");
    await wrapper.get("[data-test=baudrate]").setValue("19200");
    await choose(wrapper, "andere");
    expect(baudrate(wrapper)).toBe("9600");
  });

  it("are neither asked nor claimed for a line another device uses already", async () => {
    const { wrapper } = await open();
    await choose(wrapper, "bus");
    expect(shown(wrapper)).toEqual([]);
    expect(locked(wrapper)).toBe(false);
    expect(mount(StepSummary).text()).not.toContain("9600");
  });

  it("are not asked where the protocol fixes them", async () => {
    const { wrapper } = await open("schueco");
    await choose(wrapper, "frei");
    expect(shown(wrapper)).toEqual([]);
    expect(locked(wrapper)).toBe(false);
  });
});

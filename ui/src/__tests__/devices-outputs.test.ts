import { createPinia, setActivePinia } from "pinia";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useDevices } from "../stores/devices";
import { useSession } from "../stores/session";
import { mockApi, reply } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

const BASE = {
  "GET /api/v1/devices": reply(200, { items: [] }),
  "GET /api/v1/entities": reply(200, { items: [] }),
  "GET /api/v1/states": reply(200, { items: [] }),
  "GET /api/v1/integrations": reply(200, { items: [] }),
};
const ITEM = {
  device_uid: "d1", device_key: "AABB", instance: "hof", key: "relay_0", kind: "switch", editable: true,
  attached_choices: ["socket"], settings: { allowed: true, attached: "socket", confirm: false, name: "" },
  withdrawn: false, blocked: null, values: [],
};

function store() {
  setActivePinia(createPinia());
  useSession().token = "tok";
  return useDevices();
}

describe("outputs in the device store", () => {
  it("reads the outputs with the devices", async () => {
    mockApi({ ...BASE, "GET /api/v1/outputs": reply(200, { control_active: true, items: [ITEM] }) });
    const devices = store();
    await devices.loadAll();
    expect(devices.controlActive).toBe(true);
    expect(devices.outputs).toHaveLength(1);
    expect(devices.outputsOf("d1")).toHaveLength(1);
    expect(devices.outputsOf("other")).toEqual([]);
  });

  it("a failing outputs read keeps the device list and offers nothing", async () => {
    mockApi({
      ...BASE,
      "GET /api/v1/devices": reply(200, {
        items: [{ uid: "d1", integration: "x", device_key: "k", name: "A", manufacturer: null, model: null }],
      }),
      "GET /api/v1/outputs": reply(503, { error: { code: "unavailable", params: {}, message: "x" } }),
    });
    const devices = store();
    await devices.loadAll();
    expect(devices.devices).toHaveLength(1);
    expect(devices.outputs).toEqual([]);
    expect(devices.controlActive).toBe(false);
  });
});

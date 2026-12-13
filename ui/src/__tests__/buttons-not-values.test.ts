import { createPinia, setActivePinia } from "pinia";
import { afterEach, describe, expect, it, vi } from "vitest";
import { listValues } from "../stores/display";
import { useDevices, type EntityRecord } from "../stores/devices";
import { pointRows } from "../stores/exportSelection";
import { useSession } from "../stores/session";
import { mockApi, nth, reply } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

const ent = (point: string, type: string, extra: Partial<EntityRecord> = {}): EntityRecord => ({
  uid: `s:d:${point}`,
  entity_id: `switch.${point}`,
  device_uid: "s:d",
  point,
  entity_type: type,
  unit: null,
  measurement_class: null,
  ...extra,
});

describe("buttons are no values", () => {
  it("does not list a button as a value", () => {
    const own = [ent("relay_0", "switch"), ent("relay_0_pulse", "button")];
    const rows = listValues(own, {}, (k) => k);
    expect(rows.map((r) => r.entityId)).toEqual(["switch.relay_0"]);
  });

  it("a device made of buttons only is not waiting", async () => {
    mockApi({
      "GET /api/v1/devices": reply(200, {
        items: [
          { uid: "s:d", integration: "x", device_key: "d", name: "Tor", manufacturer: "S", model: "m", firmware: null },
        ],
      }),
      "GET /api/v1/entities": reply(200, { items: [ent("relay_0_pulse", "button")] }),
      "GET /api/v1/states": reply(200, { items: [] }),
      "GET /api/v1/integrations": reply(200, { items: [{ id: "x", plugin: "shelly", state: "running" }] }),
    });
    setActivePinia(createPinia());
    useSession().token = "tok";
    const devices = useDevices();
    await devices.loadAll();
    const view = nth(devices.groups.flatMap((g) => g.devices), 0);
    expect(view.stateKey).toBe("devices.state.running");
  });

  it("offers no button in the export choice of a device", () => {
    const own = [ent("relay_0", "switch"), ent("relay_0_pulse", "button")];
    expect(pointRows(own, "all").map((r) => r.point)).toEqual(["relay_0"]);
  });
});

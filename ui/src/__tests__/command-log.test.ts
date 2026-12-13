import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import CommandLog from "../components/CommandLog.vue";
import { REFRESH_MS } from "../stores/commandLog";
import { useSession } from "../stores/session";
import { language } from "../text";
import { mockApi, nth, reply } from "./helpers";

const DEVICES = {
  items: [
    { uid: "d1", integration: "shelly", device_key: "AABB", name: "Hof", manufacturer: "", model: "", instance: "hof" },
  ],
};
const ENTITIES = {
  items: [
    { uid: "u1", entity_id: "sw.relay_0", device_uid: "d1", point: "relay_0", entity_type: "switch", unit: null, measurement_class: null },
    { uid: "u2", entity_id: "btn.pulse", device_uid: "d1", point: "relay_0_pulse", entity_type: "button", unit: null, measurement_class: null },
  ],
};
const OUTPUTS = {
  control_active: true,
  items: [
    {
      device_uid: "d1", device_key: "AABB", instance: "hof", key: "relay_0", kind: "switch", editable: true,
      attached_choices: [], settings: { allowed: true, attached: "door", confirm: true, name: "Garagentor" },
      withdrawn: false, blocked: null,
      values: [
        { entity_id: "sw.relay_0", point: "relay_0", entity_type: "switch", action: "state", writable: true },
        { entity_id: "btn.pulse", point: "relay_0_pulse", entity_type: "button", action: "pulse", writable: true },
      ],
    },
  ],
};
const rec = (id: number, entity: string, state: string, reason: string | null = null, origin = "user", setpoint = "1") => ({
  id, key: null, entity_id: entity, setpoint, origin, actor: null, state, reason, readback: null, duplicates: 0,
  created_at: "2026-11-29T10:00:00Z",
});

function setup(commands: () => Response, extra: Record<string, unknown> = {}) {
  const api = mockApi({
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/entities": reply(200, ENTITIES),
    "GET /api/v1/outputs": reply(200, OUTPUTS),
    "GET /api/v1/commands?limit=100": commands,
    ...(extra as Record<string, Response>),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  return { api, pinia };
}

const listCalls = (api: ReturnType<typeof mockApi>) => api.calls.filter((c) => c.key === "GET /api/v1/commands?limit=100");

beforeEach(() => {
  vi.useFakeTimers();
  language.value = "de";
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("command log", () => {
  it("lists the commands newest first with device, output, action, result, reason and origin", async () => {
    const { pinia } = setup(() =>
      reply(200, {
        items: [rec(12, "btn.pulse", "failed", "relay_on", "automation"), rec(11, "sw.relay_0", "confirmed", null, "user", "0")],
      }),
    );
    const w = mount(CommandLog, { global: { plugins: [pinia] } });
    await flushPromises();
    const rows = w.findAll("[data-test=command-row]");
    expect(rows).toHaveLength(2);
    expect(nth(rows, 0).text()).toContain("Hof");
    expect(nth(rows, 0).text()).toContain("Garagentor");
    expect(nth(rows, 0).text()).toContain("Auslösen");
    expect(nth(rows, 0).text()).toContain("fehlgeschlagen");
    expect(nth(rows, 0).text()).toContain("Relais ist schon eingeschaltet");
    expect(nth(rows, 0).text()).toContain("Automation");
    expect(nth(rows, 1).text()).toContain("Aus");
    expect(nth(rows, 1).text()).toContain("bestätigt");
    expect(nth(rows, 1).text()).toContain("Bedienung");
    w.unmount();
  });

  it("a command of a removed value shows its id", async () => {
    const { pinia } = setup(() => reply(200, { items: [rec(5, "gone.value", "confirmed")] }));
    const w = mount(CommandLog, { global: { plugins: [pinia] } });
    await flushPromises();
    const row = w.get("[data-test=command-row]");
    expect(row.text()).toContain("gone.value");
    expect(row.text()).toContain("–");
    w.unmount();
  });

  it("shows the steps when a row is opened, reading them once", async () => {
    const { api, pinia } = setup(() => reply(200, { items: [rec(12, "btn.pulse", "confirmed")] }), {
      "GET /api/v1/commands/12/events": reply(200, {
        items: [
          { at: "2026-11-29T10:00:00Z", state: "queued", reason: null },
          { at: "2026-11-29T10:00:01Z", state: "confirmed", reason: null },
        ],
      }),
    });
    const w = mount(CommandLog, { global: { plugins: [pinia] } });
    await flushPromises();
    expect(api.calls.some((c) => c.key === "GET /api/v1/commands/12/events")).toBe(false);
    await w.get("[data-test=command-steps-12]").trigger("click");
    await flushPromises();
    expect(w.findAll("[data-test=command-step]")).toHaveLength(2);
    await w.get("[data-test=command-steps-12]").trigger("click");
    await w.get("[data-test=command-steps-12]").trigger("click");
    await flushPromises();
    expect(api.calls.filter((c) => c.key === "GET /api/v1/commands/12/events")).toHaveLength(1);
    w.unmount();
  });

  it("refreshes every five seconds while open and stops when closed", async () => {
    const { api, pinia } = setup(() => reply(200, { items: [] }));
    const w = mount(CommandLog, { global: { plugins: [pinia] } });
    await flushPromises();
    expect(listCalls(api)).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(REFRESH_MS);
    expect(listCalls(api)).toHaveLength(2);
    w.unmount();
    await vi.advanceTimersByTimeAsync(REFRESH_MS * 3);
    expect(listCalls(api)).toHaveLength(2);
  });

  it("says when there are no commands", async () => {
    const { pinia } = setup(() => reply(200, { items: [] }));
    const w = mount(CommandLog, { global: { plugins: [pinia] } });
    await flushPromises();
    expect(w.text()).toContain("Noch keine Befehle.");
    w.unmount();
  });

  it("a failing refresh keeps the rows", async () => {
    let n = 0;
    const { pinia } = setup(() => {
      if (++n === 1) return reply(200, { items: [rec(12, "btn.pulse", "confirmed")] });
      throw new TypeError("network");
    });
    const w = mount(CommandLog, { global: { plugins: [pinia] } });
    await flushPromises();
    await vi.advanceTimersByTimeAsync(REFRESH_MS);
    expect(w.findAll("[data-test=command-row]")).toHaveLength(1);
    expect(w.find("[data-test=command-failed]").exists()).toBe(true);
    expect(w.find("fieldset [data-test=command-failed]").exists()).toBe(false);
    w.unmount();
  });
});

describe("the commands are a framed group", () => {
  it("sit in a fieldset titled Befehle", async () => {
    const { pinia } = setup(() => reply(200, { items: [] }));
    const w = mount(CommandLog, { global: { plugins: [pinia] } });
    await flushPromises();
    expect(w.get("fieldset.group > legend").text()).toContain("Befehle");
    expect(w.find("fieldset.group [data-test=command-list]").exists()).toBe(true);
  });
});

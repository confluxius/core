import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory, createRouter } from "vue-router";
import OutputControls from "../components/OutputControls.vue";
import { useDevices } from "../stores/devices";
import { useSession } from "../stores/session";
import { language } from "../text";
import { mockApi, nth, reply, instance } from "./helpers";

const DEVICE = {
  uid: "d1", integration: "shelly", device_key: "AABB", name: "Hof", manufacturer: "Shelly", model: "Plug",
  firmware: null, instance: "hof",
};
const ENT = (id: string, type: string, extra: Record<string, unknown> = {}) => ({
  uid: `u:${id}`, entity_id: id, device_uid: "d1", point: id, entity_type: type, unit: null,
  measurement_class: null, ...extra,
});
const VAL = (id: string, type: string, action: string) => ({
  entity_id: id, point: id, entity_type: type, action, writable: true,
});
const STATE = (id: string, value: unknown, quality = "valid") => ({
  entity_uid: `u:${id}`, value_type: "text", value, received_at: "2026-11-29T10:00:00Z", quality, flags: [],
});
const SETTINGS = (extra: Record<string, unknown> = {}) => ({
  allowed: true, attached: "socket", confirm: false, name: "", ...extra,
});
const ITEM = (key: string, kind: string, values: unknown[], settings: Record<string, unknown>, choices: string[]) => ({
  device_uid: "d1", device_key: "AABB", instance: "hof", key, kind, editable: true, attached_choices: choices,
  settings, withdrawn: false, blocked: null, values,
});

const RELAY = (settings: Record<string, unknown> = {}) =>
  ITEM(
    "relay_0",
    "switch",
    [VAL("sw.relay_0", "switch", "state"), VAL("btn.pulse", "button", "pulse")],
    SETTINGS(settings),
    ["light", "socket", "door", "other"],
  );
const ROLLER = (settings: Record<string, unknown> = {}) =>
  ITEM(
    "roller_0",
    "roller",
    [
      VAL("co.open", "button", "up"),
      VAL("co.close", "button", "down"),
      VAL("co.stop", "button", "stop"),
      VAL("nu.position", "number", "position"),
    ],
    SETTINGS({ attached: "cover", ...settings }),
    ["cover", "door", "other"],
  );
const ENTITIES = [
  ENT("sw.relay_0", "switch", { name_text: "Relais 0" }),
  ENT("btn.pulse", "button"),
  ENT("co.open", "button"),
  ENT("co.close", "button"),
  ENT("co.stop", "button"),
  ENT("nu.position", "number", { name_text: "Rollladen" }),
];

const settle = () => vi.advanceTimersByTimeAsync(0);
const OK = { id: 7, state: "queued", duplicate_of: null, reason: null, retry_after: null };
const cmdRec = (id: number, state: string, reason: string | null = null) => ({
  id, key: null, entity_id: "x", setpoint: "1", origin: "user", actor: null, state, reason, readback: null,
  duplicates: 0, created_at: "2026-11-29T10:00:00Z",
});

let api: ReturnType<typeof mockApi>;
let wrapper: VueWrapper | null = null;

async function open(
  items: unknown[],
  opts: { states?: unknown[]; role?: "operator" | "viewer"; active?: boolean; routes?: Parameters<typeof mockApi>[0] } = {},
) {
  api = mockApi({
    "GET /api/v1/devices": reply(200, { items: [DEVICE] }),
    "GET /api/v1/entities": reply(200, { items: ENTITIES }),
    "GET /api/v1/states": reply(200, { items: opts.states ?? [] }),
    "GET /api/v1/integrations": reply(200, { items: [{ id: "hof", plugin: "shelly", state: "running" }] }),
    "GET /api/v1/outputs": reply(200, { control_active: opts.active ?? true, items }),
    ...opts.routes,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  const session = useSession();
  session.token = "tok";
  session.role = opts.role ?? "operator";
  const devices = useDevices();
  await devices.loadAll();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/protokoll", name: "logs", component: { template: "<p/>" } }],
  });
  const view = nth(devices.groups.flatMap((g) => g.devices), 0);
  wrapper = mount(OutputControls, { props: { device: view }, global: { plugins: [pinia, router] } });
  await settle();
  return wrapper;
}

const posts = () => api.calls.filter((c) => c.key === "POST /api/v1/commands");

beforeEach(() => {
  vi.useFakeTimers();
  language.value = "de";
  sessionStorage.clear();
});
afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("operating outputs", () => {
  it("switches a socket on and shows nothing like done before the device has said so", async () => {
    const w = await open([RELAY()], {
      states: [STATE("sw.relay_0", false)],
      routes: {
        "POST /api/v1/commands": reply(202, OK),
        "GET /api/v1/commands/7": reply(200, cmdRec(7, "pending_confirmation")),
      },
    });
    await w.get("[data-test=output-relay_0-on]").trigger("click");
    await settle();
    expect(posts()).toHaveLength(1);
    expect(nth(posts(), 0).body).toEqual({ entity_id: "sw.relay_0", setpoint: "1" });
    expect(w.text()).toContain("wird ausgeführt");
    expect(w.text()).not.toMatch(/erledigt|bestätigt|angenommen/);
    await vi.advanceTimersByTimeAsync(3000);
    expect(w.text()).toContain("wird ausgeführt");
  });

  it("a door relay asks first and cancel sends nothing", async () => {
    const w = await open([RELAY({ attached: "door", confirm: true, name: "Garagentor" })], {
      states: [STATE("sw.relay_0", false)],
    });
    await w.get("[data-test=output-relay_0-pulse]").trigger("click");
    const dialog = w.get("[role=alertdialog]");
    expect(dialog.attributes("aria-label")).toBe("Garagentor: Auslösen?");
    expect(posts()).toHaveLength(0);
    await w.get("[data-test=confirm-cancel]").trigger("click");
    expect(w.find("[role=alertdialog]").exists()).toBe(false);
    expect(posts()).toHaveLength(0);
  });

  it("confirm sends the pulse and says accepted by the device", async () => {
    const w = await open([RELAY({ attached: "door", confirm: true, name: "Garagentor" })], {
      states: [STATE("sw.relay_0", false)],
      routes: {
        "POST /api/v1/commands": reply(202, OK),
        "GET /api/v1/commands/7": reply(200, cmdRec(7, "confirmed")),
      },
    });
    await w.get("[data-test=output-relay_0-pulse]").trigger("click");
    await w.get("[data-test=confirm-ok]").trigger("click");
    await settle();
    expect(posts()).toHaveLength(1);
    expect(nth(posts(), 0).body).toEqual({ entity_id: "btn.pulse", setpoint: "1" });
    await vi.advanceTimersByTimeAsync(1000);
    expect(w.text()).toContain("vom Gerät angenommen");
  });

  it("stop never asks and stays usable while a command is open", async () => {
    let n = 0;
    const w = await open([ROLLER({ confirm: true })], {
      states: [STATE("nu.position", "40")],
      routes: {
        "POST /api/v1/commands": () => reply(202, { ...OK, id: 20 + ++n }),
        "GET /api/v1/commands/21": reply(200, cmdRec(21, "pending_confirmation")),
        "GET /api/v1/commands/22": reply(200, cmdRec(22, "confirmed")),
      },
    });
    await w.get("[data-test=output-roller_0-up]").trigger("click");
    await w.get("[data-test=confirm-ok]").trigger("click");
    await settle();
    expect(posts()).toHaveLength(1);
    expect(w.get("[data-test=output-roller_0-down]").attributes("disabled")).toBeDefined();
    const stop = w.get("[data-test=output-roller_0-stop]");
    expect(stop.attributes("disabled")).toBeUndefined();
    await stop.trigger("click");
    await settle();
    expect(w.find("[role=alertdialog]").exists()).toBe(false);
    expect(posts()).toHaveLength(2);
    expect(nth(posts(), 1).body).toEqual({ entity_id: "co.stop", setpoint: "1" });
  });

  it("a second tap while the pulse is open hits a locked button, and too soon names the wait", async () => {
    const w = await open([RELAY({ attached: "door" })], {
      states: [STATE("sw.relay_0", false)],
      routes: {
        "POST /api/v1/commands": reply(202, OK),
        "GET /api/v1/commands/7": reply(200, cmdRec(7, "confirmed")),
      },
    });
    const pulse = () => w.get("[data-test=output-relay_0-pulse]");
    await pulse().trigger("click");
    await settle();
    expect(pulse().attributes("disabled")).toBeDefined();
    await pulse().trigger("click");
    expect(posts()).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1000);
    expect(pulse().attributes("disabled")).toBeUndefined();
  });

  it("shows how long to wait when the platform says too soon", async () => {
    const w = await open([RELAY({ attached: "door" })], {
      states: [STATE("sw.relay_0", false)],
      routes: {
        "POST /api/v1/commands": reply(422, {
          error: { code: "too_soon", params: {}, message: "x" },
          command: { id: 9, state: "rejected", reason: "too_soon", retry_after: 4.2 },
        }),
      },
    });
    await w.get("[data-test=output-relay_0-pulse]").trigger("click");
    await settle();
    expect(w.text()).toContain("Erst in 5 s wieder möglich");
  });

  it("after a lost answer nothing is sent until understood, stop still works", async () => {
    const w = await open([ROLLER()], {
      states: [STATE("nu.position", "40")],
      routes: {
        "POST /api/v1/commands": () => {
          throw new TypeError("network");
        },
      },
    });
    await w.get("[data-test=output-roller_0-up]").trigger("click");
    await settle();
    expect(w.text()).toContain("unklar, ob gesendet");
    expect(w.find("a[href='/protokoll?tab=befehle']").exists()).toBe(true);
    expect(w.get("[data-test=output-roller_0-up]").attributes("disabled")).toBeDefined();
    expect(w.get("[data-test=output-roller_0-stop]").attributes("disabled")).toBeUndefined();
    await w.get("[data-test=output-roller_0-up]").trigger("click");
    expect(posts()).toHaveLength(1);
    await w.get("[data-test=output-roller_0-understood]").trigger("click");
    expect(w.get("[data-test=output-roller_0-up]").attributes("disabled")).toBeUndefined();
    expect(posts()).toHaveLength(1);
  });

  it("an open question cannot send after the output got locked by a lost answer", async () => {
    let n = 0;
    const w = await open([ROLLER({ confirm: true })], {
      states: [STATE("nu.position", "40")],
      routes: {
        "POST /api/v1/commands": () => {
          n += 1;
          throw new TypeError("network");
        },
      },
    });
    await w.get("[data-test=output-roller_0-up]").trigger("click");
    expect(w.find("[role=alertdialog]").exists()).toBe(true);
    await w.get("[data-test=output-roller_0-stop]").trigger("click");
    await settle();
    expect(posts()).toHaveLength(1);
    await w.get("[data-test=confirm-ok]").trigger("click");
    await settle();
    expect(n).toBe(1);
    expect(posts()).toHaveLength(1);
  });

  it("the slider names its two ends and the position it shows", async () => {
    const w = await open([ROLLER()], { states: [STATE("nu.position", "40")] });
    expect(w.get("[data-test=output-roller_0-position-min]").text()).toBe("Zu 0 %");
    expect(w.get("[data-test=output-roller_0-position-max]").text()).toBe("Auf 100 %");
    expect(w.get("[data-test=output-roller_0-position-now]").text()).toBe("40 %");
  });

  it("a slider sends on release and cancel puts it back", async () => {
    const w = await open([ROLLER({ confirm: true })], {
      states: [STATE("nu.position", "40")],
      routes: { "POST /api/v1/commands": reply(202, OK), "GET /api/v1/commands/7": reply(200, cmdRec(7, "confirmed")) },
    });
    const slider = () => w.get("[data-test=output-roller_0-position]");
    expect(instance(slider().element, HTMLInputElement).value).toBe("40");
    instance(slider().element, HTMLInputElement).value = "70";
    await slider().trigger("change");
    expect(w.get("[role=alertdialog]").attributes("aria-label")).toBe("Rollladen: Position 70 %?");
    expect(posts()).toHaveLength(0);
    await w.get("[data-test=confirm-cancel]").trigger("click");
    expect(instance(slider().element, HTMLInputElement).value).toBe("40");
    expect(posts()).toHaveLength(0);
    instance(slider().element, HTMLInputElement).value = "70";
    await slider().trigger("change");
    await w.get("[data-test=confirm-ok]").trigger("click");
    await settle();
    expect(nth(posts(), 0).body).toEqual({ entity_id: "nu.position", setpoint: "70" });
  });

  it("says control is off instead of offering anything", async () => {
    const w = await open([RELAY()], { active: false });
    expect(w.text()).toContain("Steuerung ist ausgeschaltet");
    expect(w.find("[data-test=output-relay_0-on]").exists()).toBe(false);
  });

  it("shows no control to a viewer", async () => {
    const w = await open([RELAY()], { role: "viewer" });
    expect(w.find("[data-test^=output-]").exists()).toBe(false);
  });
});

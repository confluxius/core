import { beforeEach, describe, expect, it } from "vitest";
import type { OutputAction, OutputItem, OutputKind, OutputSettings, OutputValue } from "../api/types";
import type { DeviceView, EntityRecord, StateRecord } from "../stores/devices";
import { isReleased, outputId, panelsOf } from "../stores/outputView";
import { language } from "../text";

beforeEach(() => {
  language.value = "de";
});

const ent = (id: string, type: string, nameText?: string): EntityRecord => ({
  uid: `u:${id}`,
  entity_id: id,
  device_uid: "d",
  point: id,
  entity_type: type,
  name_text: nameText,
  unit: null,
  measurement_class: null,
});
const val = (id: string, type: string, action: OutputAction): OutputValue => ({
  entity_id: id,
  point: id,
  entity_type: type,
  action,
  writable: true,
});
const st = (id: string, value: unknown, quality = "valid"): StateRecord => ({
  entity_uid: `u:${id}`,
  value_type: "text",
  value,
  received_at: "2026-11-29T10:00:00Z",
  quality,
});

function item(
  key: string,
  kind: OutputKind,
  values: OutputValue[],
  settings: Partial<OutputSettings> = {},
  extra: Partial<OutputItem> = {},
): OutputItem {
  return {
    device_uid: "d",
    device_key: "AABB",
    instance: "hof",
    key,
    kind,
    editable: true,
    attached_choices: ["light", "socket", "door", "other"],
    settings: { allowed: true, attached: "socket", confirm: false, name: "", ...settings },
    withdrawn: false,
    blocked: null,
    values,
    ...extra,
  };
}

const DEVICE = { uid: "d", status: "ok" } as DeviceView;
const ALL_ENT = [
  ent("sw.relay_0", "switch", "Relais 0"),
  ent("btn.relay_0_pulse", "button"),
  ent("li.light_0", "switch", "Licht 0"),
  ent("nu.light_0_brightness", "number"),
  ent("co.roller_0_open", "button"),
  ent("co.roller_0_close", "button"),
  ent("co.roller_0_stop", "button"),
  ent("nu.roller_0_position", "number", "Position"),
];

function ctx(over: Record<string, unknown> = {}, states: Record<string, StateRecord> = {}) {
  return {
    role: "operator" as const,
    controlActive: true,
    device: DEVICE,
    entities: ALL_ENT,
    states,
    ...over,
  };
}

const RELAY = (settings: Partial<OutputSettings> = {}) =>
  item(
    "relay_0",
    "switch",
    [val("sw.relay_0", "switch", "state"), val("btn.relay_0_pulse", "button", "pulse")],
    settings,
  );
const LIGHT = (settings: Partial<OutputSettings> = {}) =>
  item(
    "light_0",
    "light",
    [val("li.light_0", "switch", "state"), val("nu.light_0_brightness", "number", "level")],
    { attached: "light", ...settings },
  );
const ROLLER = (calibrated = true, settings: Partial<OutputSettings> = {}) =>
  item(
    "roller_0",
    "roller",
    [
      val("co.roller_0_open", "button", "up"),
      val("co.roller_0_close", "button", "down"),
      val("co.roller_0_stop", "button", "stop"),
      ...(calibrated ? [val("nu.roller_0_position", "number", "position")] : []),
    ],
    { attached: "cover", ...settings },
    { attached_choices: ["cover", "door", "other"] },
  );

const labels = (p: { buttons: { label: string }[] }) => p.buttons.map((b) => b.label);

describe("what an output offers", () => {
  it("shows nothing to a viewer or without a known role", () => {
    expect(panelsOf([RELAY()], ctx({ role: "viewer" }))).toEqual([]);
    expect(panelsOf([RELAY()], ctx({ role: null }))).toEqual([]);
  });

  it("shows nothing for an output that is not released, or whose attached does not fit", () => {
    expect(panelsOf([RELAY({ allowed: false })], ctx())).toEqual([]);
    expect(panelsOf([RELAY({ attached: null })], ctx())).toEqual([]);
    expect(panelsOf([RELAY({ attached: "cover" })], ctx())).toEqual([]);
    expect(panelsOf([{ ...RELAY(), blocked: "output_not_released" }], ctx())).toEqual([]);
    expect(isReleased(RELAY())).toBe(true);
  });

  it("says control is off for a released output", () => {
    const [panel] = panelsOf([RELAY()], ctx({ controlActive: false }));
    expect(panel.mode).toBe("control_off");
    expect(panel.buttons).toEqual([]);
    const [other] = panelsOf([{ ...RELAY(), blocked: "control_off" }], ctx());
    expect(other.mode).toBe("control_off");
  });

  it("a socket that is off offers on, one that is on offers off, unknown offers both", () => {
    const [off] = panelsOf([RELAY()], ctx({}, { "u:sw.relay_0": st("sw.relay_0", false) }));
    expect(labels(off)).toEqual(["Ein"]);
    expect(off.buttons[0].setpoint).toBe("1");
    expect(off.stateText).toBe("Aus");
    const [on] = panelsOf([RELAY()], ctx({}, { "u:sw.relay_0": st("sw.relay_0", true) }));
    expect(labels(on)).toEqual(["Aus"]);
    expect(on.buttons[0].setpoint).toBe("0");
    expect(on.stateText).toBe("Ein");
    const [unknown] = panelsOf([RELAY()], ctx());
    expect(labels(unknown).sort()).toEqual(["Aus", "Ein"]);
    expect(unknown.stateText).toBe("");
  });

  it("a door relay offers pulse with the relay state, and off while on", () => {
    const door = RELAY({ attached: "door", confirm: true });
    const [off] = panelsOf([door], ctx({}, { "u:sw.relay_0": st("sw.relay_0", false) }));
    expect(labels(off)).toEqual(["Auslösen"]);
    expect(off.buttons[0].action).toBe("pulse");
    expect(off.stateText).toBe("Relais: Aus");
    expect(off.confirm).toBe(true);
    const [on] = panelsOf([door], ctx({}, { "u:sw.relay_0": st("sw.relay_0", true) }));
    expect(labels(on)).toEqual(["Auslösen", "Aus"]);
    expect(on.stateText).toBe("Relais: Ein");
  });

  it("a door light offers off and brightness but never on", () => {
    const [panel] = panelsOf([LIGHT({ attached: "door" })], ctx());
    expect(labels(panel)).toEqual(["Aus"]);
    expect(panel.slider?.action).toBe("level");
    expect(panel.slider?.min).toBe(1);
    expect(panel.slider?.max).toBe(100);
  });

  it("a calibrated roller has up, stop, down and position; an uncalibrated one no position", () => {
    const [full] = panelsOf([ROLLER(true)], ctx({}, { "u:nu.roller_0_position": st("nu.roller_0_position", "40") }));
    expect(labels(full)).toEqual(["Auf", "Stopp", "Ab"]);
    expect(full.buttons.filter((b) => b.stop).map((b) => b.label)).toEqual(["Stopp"]);
    expect(full.slider).toMatchObject({ action: "position", min: 0, max: 100, value: 40 });
    expect(full.stateText).toBe("40 %");
    const [bare] = panelsOf([ROLLER(false)], ctx());
    expect(labels(bare)).toEqual(["Auf", "Stopp", "Ab"]);
    expect(bare.slider).toBeNull();
  });

  it("an unreachable device locks everything but stop", () => {
    const [panel] = panelsOf([ROLLER()], ctx({ device: { uid: "d", status: "problem" } }));
    expect(panel.locked).toBe("Gerät nicht erreichbar");
    expect(panel.buttons.some((b) => b.stop)).toBe(true);
    const [api] = panelsOf([{ ...ROLLER(), blocked: "device_unavailable" }], ctx());
    expect(api.locked).toBe("Gerät nicht erreichbar");
  });

  it("keeps stop when the platform marks every value as not writable", () => {
    const roller = ROLLER();
    const blocked = {
      ...roller,
      blocked: "device_unavailable" as const,
      values: roller.values.map((v) => ({ ...v, writable: false })),
    };
    const [panel] = panelsOf([blocked], ctx());
    expect(panel.locked).toBe("Gerät nicht erreichbar");
    expect(labels(panel)).toEqual(["Auf", "Stopp", "Ab"]);
  });

  it("a stale value locks the roller but not its stop", () => {
    const [panel] = panelsOf(
      [ROLLER()],
      ctx({}, { "u:nu.roller_0_position": st("nu.roller_0_position", "40", "stale") }),
    );
    expect(panel.locked).toBe("Werte nicht aktuell");
    expect(panel.buttons.find((b) => b.stop)).toBeDefined();
  });

  it("an output of kind value shows no panel", () => {
    const value = item("x_value", "value", [val("nu.x", "number", "level")]);
    expect(panelsOf([value], ctx())).toEqual([]);
  });

  it("the name falls back to the value name and then to the key", () => {
    expect(panelsOf([RELAY({ name: "Garagentor" })], ctx())[0].name).toBe("Garagentor");
    expect(panelsOf([RELAY()], ctx())[0].name).toBe("Relais 0");
    const bare = item("relay_9", "switch", [val("sw.unknown", "switch", "state")]);
    expect(panelsOf([bare], ctx())[0].name).toBe("relay_9");
  });

  it("an id names instance, device and output", () => {
    expect(outputId(RELAY())).toBe("hof/AABB/relay_0");
  });
});

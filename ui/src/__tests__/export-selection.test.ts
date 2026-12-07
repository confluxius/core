import { describe, expect, it } from "vitest";
import type { ExportTarget } from "../api/types";
import type { EntityRecord } from "../stores/devices";
import {
  changeOf, deviceChange, emptyDraft, pointRows, sameChoice, sends, shownChoice, statusOf, storedChoice,
} from "../stores/exportSelection";

const target = (extra: Partial<ExportTarget> = {}): ExportTarget => ({
  id: "o", plugin: "mqtt_export", title: "", editable: true, selection: { new_devices: true },
  file_filter: false, state: "running", counters: {}, connection: { peer: "10.0.0.2", connected: true },
  delivery: null, ...extra,
});
const entity = (point: string, extra: Partial<EntityRecord> = {}): EntityRecord => ({
  uid: `m:a:${point}`, entity_id: `sensor.${point}`, device_uid: "m:a", point, unit: "W",
  measurement_class: "power", ...extra,
});

describe("the choice of a device at a target", () => {
  it("without a block everything goes out", () => {
    expect(storedChoice(null, "m:a")).toBe("all");
  });
  it("a device without an entry follows the switch", () => {
    expect(storedChoice({ new_devices: false }, "m:a")).toBe("none");
    expect(storedChoice({ new_devices: true }, "m:a")).toBe("all");
  });
  it("an entry wins over the switch", () => {
    expect(storedChoice({ new_devices: false, devices: { "m:a": ["p"] } }, "m:a")).toEqual(["p"]);
  });
  it("lists are compared as sets, and an empty list is nothing", () => {
    expect(sameChoice(["a", "b"], ["b", "a"])).toBe(true);
    expect(sameChoice([], "none")).toBe(true);
    expect(sameChoice("all", ["a", "b"])).toBe(false);
    expect(sameChoice(["a"], ["a", "b"])).toBe(false);
  });
  it("only a choice that names something sends", () => {
    expect([sends("all"), sends(["a"]), sends([]), sends("none")]).toEqual([true, true, false, false]);
  });
  it("the switch moves no device without an entry", () => {
    expect(shownChoice({ new_devices: true }, { newDevices: false, devices: {} }, "m:a")).toBe("all");
  });
  it("a pick is shown over what is stored", () => {
    expect(shownChoice({ new_devices: true }, { devices: { "m:a": ["p"] } }, "m:a")).toEqual(["p"]);
  });
});

describe("what a draft changes", () => {
  it("nothing when it says what is stored", () => {
    expect(changeOf({ new_devices: true }, { newDevices: true, devices: { "m:a": "all" } })).toBeNull();
    expect(changeOf({ new_devices: true }, emptyDraft())).toBeNull();
  });
  it("only the devices that differ", () => {
    expect(changeOf({ new_devices: true }, { devices: { "m:a": "none", "m:b": "all" } })).toEqual({
      devices: { "m:a": "none" },
    });
  });
  it("the switch alone", () => {
    expect(changeOf({ new_devices: true }, { newDevices: false, devices: {} })).toEqual({ new_devices: false });
  });
  it("a target without a block has its switch on", () => {
    expect(changeOf(null, { newDevices: true, devices: {} })).toBeNull();
  });
  it("an empty draft is a new one each time", () => {
    const first = emptyDraft();
    first.devices.x = "all";
    expect(emptyDraft().devices).toEqual({});
  });
});

describe("the choices of one device", () => {
  const yaml = target({ id: "y", editable: false });
  const open = target({ id: "o" });
  it("never names a target of the file and never moves a switch", () => {
    expect(deviceChange([yaml, open], "m:a", { y: "none", o: "none" })).toEqual({
      o: { devices: { "m:a": "none" } },
    });
  });
  it("is nothing when nothing differs or the target is gone", () => {
    expect(deviceChange([open], "m:a", { o: "all", gone: "none" })).toBeNull();
    expect(deviceChange([open], "m:a", {})).toBeNull();
  });
});

describe("the status of a target in words", () => {
  const of = (extra: Partial<ExportTarget>) => statusOf(target(extra));
  it("connected needs both a running instance and a broker that took the login", () => {
    expect(of({})).toEqual({ key: "exports.status.connected", tone: "ok" });
    const lost = { key: "exports.status.disconnected", tone: "bad" };
    expect(of({ connection: { peer: "x", connected: false } })).toEqual(lost);
    expect(of({ connection: null })).toEqual(lost);
  });
  it.each(["failed", "rejected", "config_invalid", "retrying"])("%s is a failure", (state) => {
    expect(of({ state })).toEqual({ key: "exports.status.failed", tone: "bad" });
  });
  it("an instance that does not run", () => {
    const off = { key: "exports.status.off", tone: "warn" };
    expect(of({ state: null, connection: null })).toEqual(off);
    expect(of({ state: "stopped" })).toEqual(off);
  });
  it("anything else is starting", () => {
    expect(of({ state: "starting" })).toEqual({ key: "exports.status.starting", tone: "warn" });
  });
});

describe("the points to tick", () => {
  const own = [entity("p", { name_text: "Leistung" }), entity("e", { name: "Mein Zähler" }), entity("alt", { orphaned: true })];
  it("are the values the device has, by their readable name", () => {
    expect(pointRows(own, "all")).toEqual([
      { point: "p", label: "Leistung", present: true },
      { point: "e", label: "Mein Zähler", present: true },
    ]);
  });
  it("and every stored one the device does not have, also when only the stored choice names it", () => {
    expect(pointRows(own, ["p", "weg"]).at(-1)).toEqual({ point: "weg", label: "weg", present: false });
    expect(pointRows(own, ["p"], ["p", "weg"]).at(-1)).toEqual({ point: "weg", label: "weg", present: false });
    expect(pointRows(own, ["weg"], ["weg"]).filter((r) => r.point === "weg")).toHaveLength(1);
  });
});

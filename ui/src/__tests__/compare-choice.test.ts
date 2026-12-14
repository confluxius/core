import { describe, expect, it } from "vitest";
import { pickCompared, type CompareRow } from "../compareChoice";

function r(point: string, unit: string | null, comparable = true): CompareRow {
  return { point, label: point, value: "1", unit, comparable };
}

describe("the values shown to compare with the device", () => {
  it("prefers power, then energy, then voltage, at most three", () => {
    const rows = [r("temp", "°C"), r("ac_voltage", "V"), r("energy_today", "kWh"), r("ac_power", "W"), r("pv_power", "W")];
    expect(pickCompared(rows).map((x) => x.point)).toEqual(["ac_power", "pv_power", "energy_today"]);
  });

  it("skips rows that cannot be compared", () => {
    expect(pickCompared([r("ac_power", "W", false), r("ac_voltage", "V")]).map((x) => x.point)).toEqual(["ac_voltage"]);
  });

  it("takes other values when there is no power, energy or voltage", () => {
    expect(pickCompared([r("temp", "°C"), r("soc", "%")]).map((x) => x.point)).toEqual(["temp", "soc"]);
  });

  it("prefers the energy of today to a lifetime counter, which ranks after the voltage", () => {
    const rows = [r("energy_total", "kWh"), r("ac_voltage", "V"), r("pv_energy_today", "kWh")];
    expect(pickCompared(rows).map((x) => x.point)).toEqual(["pv_energy_today", "ac_voltage", "energy_total"]);
  });

  it("puts a value without a unit after power", () => {
    expect(pickCompared([r("status", null), r("ac_power", "W")]).map((x) => x.point)).toEqual(["ac_power", "status"]);
  });

  it("gives nothing when nothing can be compared", () => {
    expect(pickCompared([r("ac_power", "W", false)])).toEqual([]);
  });
});

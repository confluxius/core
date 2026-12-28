import { describe, expect, it } from "vitest";
import { kwh, percent, shares } from "../energyText";
import { DAY, energyDoc, known } from "./energyHelpers";

const docOf = (amounts: Parameters<typeof known>[0], extra = {}) => energyDoc({ compared: known(amounts), ...extra });

describe("the shares of the energy page", () => {
  it("without a battery there are two parts", () => {
    const found = shares(docOf(DAY));
    expect(found.origin?.map((s) => [s.part, s.kwh.toFixed(1), Math.round(s.percent)])).toEqual([
      ["sun", "1.8", 8], ["grid", "19.8", 92],
    ]);
    expect(found.use?.map((s) => [s.part, s.kwh.toFixed(1), Math.round(s.percent)])).toEqual([
      ["house", "1.8", 23], ["grid", "6.0", 77],
    ]);
  });

  it("a battery has its own part", () => {
    const found = shares(docOf({
      pv_production: "10", grid_import: "1", grid_export: "3", battery_charge: "4", battery_discharge: "2", house_consumption: "6",
    }));
    expect(found.origin?.map((s) => [s.part, s.kwh])).toEqual([["sun", 3], ["battery", 2], ["grid", 1]]);
    expect(found.use?.map((s) => [s.part, s.kwh])).toEqual([["house", 3], ["battery", 4], ["grid", 3]]);
  });

  it("a battery charged from the grid cannot be split", () => {
    const found = shares(docOf({
      pv_production: "1", grid_import: "9", grid_export: "0", battery_charge: "6", battery_discharge: "0", house_consumption: "4",
    }));
    expect(found).toEqual({ origin: null, use: null });
  });

  it("implausible or unknown numbers have no shares", () => {
    expect(shares(docOf(DAY, { plausible: false }))).toEqual({ origin: null, use: null });
    expect(shares(energyDoc({ compared: {} }))).toEqual({ origin: null, use: null });
  });

  it("a dark day has an origin but no use", () => {
    const found = shares(docOf({ pv_production: "0", grid_import: "5", grid_export: "0", house_consumption: "5" }));
    expect(found.origin?.map((s) => [s.part, s.percent])).toEqual([["sun", 0], ["grid", 100]]);
    expect(found.use).toBeNull();
  });
});

describe("shares that are not known", () => {
  it("without a place the nights are missing: where the power came from is open", () => {
    const found = shares(docOf(DAY, { hints: [{ code: "location_missing", params: {} }] }));
    expect(found.origin).toBeNull();
    expect(found.use).toHaveLength(2);
  });
});

describe("the numbers of the energy page", () => {
  it("energies have one decimal, large ones too", () => {
    expect(kwh("7.8", "de")).toBe("7,8 kWh");
    expect(kwh("1052.7", "de")).toBe("1.052,7 kWh");
    expect(kwh("6", "en")).toBe("6.0 kWh");
  });

  it("a small share is not shown as none", () => {
    expect(percent("0.230769", "de")).toBe("23 %");
    expect(percent("0.002", "de")).toBe("< 1 %");
    expect(percent("0", "de")).toBe("0 %");
    expect(percent("0.998", "de")).toBe("> 99 %");
    expect(percent("1", "de")).toBe("100 %");
  });
});

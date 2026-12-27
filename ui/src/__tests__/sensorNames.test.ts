import { describe, expect, it } from "vitest";
import { buildReport } from "../profileReport";
import { hideSensors, privateSensors } from "../sensorNames";

describe("names of sensors in a report", () => {
  it("keeps chips and finds what names a person or a device", () => {
    const points = ["relay_1", "ds18b20_1_temperature", "bme280_humidity", "sht3x_temperature", "am2301_temperature", "esp32_temperature",
      "energy_power", "atc_a1b2c3_temperature", "atc_a1b2c3_humidity", "wohnzimmer_oben_temperature"];
    expect(privateSensors("tasmota", points)).toEqual(["atc_a1b2c3", "wohnzimmer_oben"]);
    expect(privateSensors("shelly", points)).toEqual([]);
  });

  it("takes a name that only looks like a chip for a private one", () => {
    const names = ["anna1", "bad2", "atc123456", "atc12a345", "lywsd03_a1b2c3", "ds18b20_a1b2c3"];
    expect(privateSensors("tasmota", names.map((name) => `${name}_temperature`))).toEqual(names);
    const chips = ["ds18b20_12", "sht3x_0x44", "bme280_76", "si7021", "scd40"];
    expect(privateSensors("tasmota", chips.map((name) => `${name}_temperature`))).toEqual([]);
  });

  it("replaces a sensor in the point and in the path, whole names only", () => {
    const text = "atc_a1b2c3_temperature = 21 · Pfad StatusSNS.ATC-A1B2C3.Temperature\nbad_humidity · StatusSNS.Bad.Humidity · badge";
    expect(hideSensors(text, ["atc_a1b2c3", "bad"])).toBe(
      "sensor_1_temperature = 21 · Pfad StatusSNS.sensor_1.Temperature\nsensor_2_humidity · StatusSNS.sensor_2.Humidity · badge",
    );
  });

  it("leaves no name of a sensor in the report, neither as a point nor in a path", () => {
    const report = buildReport({
      plugin: "tasmota",
      profile: "tasmota_module_1",
      variant: "http",
      contentHash: "ab",
      programVersion: "0.9.0",
      pluginVersion: null,
      model: "Module 1",
      firmware: "14.2.0",
      attachment: "network",
      points: [{ point: "atc_a1b2c3_temperature", value: "21", unit: "°C", verdict: "plausible", compared: false }],
      warnings: [],
      verdict: "works",
      note: "",
      date: "2026-12-26",
      raws: {
        kind: "profile",
        blocks: [
          {
            profile: "tasmota_module_1", variant: "http", addressing: "path", defaults: {}, withheld: 0,
            groups: [{ group: "sensors", started_at: "2026-12-26T20:00:00Z", error: null, requests: [{ request: "/cm", points: ["atc_a1b2c3_temperature"], result: "ok" }] }],
            points: [{
              point: "atc_a1b2c3_temperature", group: "sensors", role: "measured", address: { request: "/cm", path: "StatusSNS.ATC-a1b2c3.Temperature" },
              decode: "f64", raw: 21, raw_kind: "number", truncated: false, decoded: "21", value: "21", unit: "°C", quality: "valid", reason: null, refs: [],
            }],
          },
        ],
      },
    });
    expect(report).toContain("Pfad StatusSNS.sensor_1.Temperature");
    expect(report).toContain("sensor_1_temperature=21");
    expect(report).not.toMatch(/a1b2c3/i);
  });
});

import { enableAutoUnmount, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import EnergyChart from "../components/energy/EnergyChart.vue";
import EnergyTable from "../components/energy/EnergyTable.vue";
import { chartOf, storageChart, shownValue } from "../energyChart";
import { language } from "../text";
import { curveDoc, curveItem } from "./storageHelpers";
import { energyDoc, period } from "./energyHelpers";
import { defined, nth } from "./helpers";

interface FakeConfig {
  type: string;
  data: { labels: string[]; datasets: { label: string; data: (number | null)[] }[] };
  options: { scales: { y: { max?: number; afterFit: (scale: { width: number }) => void } }; onClick: (event: unknown, found: { index: number }[]) => void };
}
const charts = vi.hoisted((): { config: FakeConfig; destroyed: boolean }[] => []);
vi.mock("chart.js", () => {
  class Chart {
    static register(): void {
      // nothing to draw with here: jsdom has no canvas
    }
    private readonly entry: { config: FakeConfig; destroyed: boolean };
    constructor(_canvas: unknown, config: FakeConfig) {
      this.entry = { config, destroyed: false };
      charts.push(this.entry);
    }
    destroy(): void {
      this.entry.destroyed = true;
    }
  }
  const part = {};
  return {
    Chart, BarController: part, BarElement: part, CategoryScale: part, LinearScale: part,
    LineController: part, LineElement: part, PointElement: part, Tooltip: part,
  };
});

enableAutoUnmount(afterEach);
beforeEach(() => {
  charts.length = 0;
  language.value = "de";
});

const curve = (values: Record<string, (string | null)[]>) => ({ slot_seconds: 900, values });
const power = { device_uid: "d", kind: "power", energy_kwh: "1", whole_kwh: false } as const;
const month = energyDoc({
  span: "month", date: "2026-12-01", start: "2026-11-30T23:00:00Z",
  items: [
    period("2026-12-23", { pv_production: "3", house_consumption: "20" }),
    period("2026-12-24", { pv_production: "5.5", house_consumption: "31.2" }, { complete: false }),
  ],
});

describe("the curve of a day", () => {
  it("covers the whole day in the time of the plant and keeps its gaps", () => {
    const model = defined(chartOf(energyDoc({ curve: curve({ pv_production: ["0", null, "1500"] }) }), "de"));
    expect(model.kind).toBe("line");
    expect(model.unit).toBe("kW");
    expect(model.points).toHaveLength(96);
    expect([nth(model.points, 0).label, nth(model.points, 95).label]).toEqual(["00:00", "23:45"]);
    const [series] = model.series;
    expect(series?.quantity).toBe("pv_production");
    expect(series?.values.slice(0, 4)).toEqual([0, null, 1.5, null]);
  });

  it("has 100 steps when the clock is set back", () => {
    const doc = energyDoc({ date: "2026-10-25", start: "2026-10-24T22:00:00Z", curve: curve({ pv_production: ["5"] }) });
    expect(defined(chartOf(doc, "de")).points).toHaveLength(100);
  });

  it("shows consumption and grid only where they are measured", () => {
    const doc = energyDoc({ curve: curve({ pv_production: ["5"], grid_export: ["1"], battery_charge: ["1"] }) });
    expect(defined(chartOf(doc, "de")).series.map((s) => s.quantity)).toEqual(["pv_production", "grid_export"]);
  });
});

describe("a number of the chart", () => {
  it("keeps small powers apart and is the same in tooltip and table", () => {
    expect(shownValue(0.214, "kW", "de")).toBe("0,21");
    expect(shownValue(31.25, "kWh", "de")).toBe("31,3");
  });
});

describe("the hours of a day without a curve", () => {
  const items = [
    period("2026-12-26T23:00:00Z", { pv_production: "0", grid_import: "1", grid_export: "0", house_consumption: "1" }),
    period("2026-12-27T11:00:00Z", { pv_production: "1.2", grid_import: "0", grid_export: "1", house_consumption: "0.2" }),
  ];

  it("leave out what comes from meter readings", () => {
    const model = defined(chartOf(energyDoc({ items }), "de")); // the grid meter of the example counts
    expect(model.kind).toBe("bar");
    expect(model.series.map((s) => s.quantity)).toEqual(["pv_production"]);
    expect(model.points).toHaveLength(24);
    expect(nth(model.points, 12).label).toBe("12:00");
    expect(model.series[0]?.values[12]).toBe(1.2);
    expect(model.series[0]?.values[13]).toBeNull();
    expect(model.points.every((p) => p.open === null)).toBe(true);
  });

  it("have the consumption when everything it follows from is a power", () => {
    const sources = (["pv_production", "grid_import", "grid_export"] as const).map((quantity) => ({
      ...power, quantity, entity_id: quantity,
    }));
    const model = defined(chartOf(energyDoc({ items, sources }), "de"));
    expect(model.series.map((s) => s.quantity)).toEqual([
      "pv_production", "house_consumption", "grid_import", "grid_export",
    ]);
  });

  it("are no chart when nothing is left", () => {
    expect(chartOf(energyDoc({ items, sources: [] }), "de")).toBeNull();
  });
});

describe("the bars of a month and a year", () => {
  it("stand for every day, known or not", () => {
    const model = defined(chartOf(month, "de"));
    expect(model.points).toHaveLength(31);
    expect(nth(model.points, 23)).toEqual({ label: "24.", long: "Do., 24.12.2026", open: { span: "day", date: "2026-12-24" } });
    expect(nth(model.points, 24).open).toBeNull();
    expect(model.series.map((s) => [s.quantity, s.values[22], s.values[23], s.values[24]])).toEqual([
      ["pv_production", 3, 5.5, null], ["house_consumption", 20, 31.2, null],
    ]);
    expect(model.series[0]?.partial.slice(22, 25)).toEqual([false, true, false]);
  });

  it("leave out a consumption that follows from implausible numbers", () => {
    const model = defined(chartOf({ ...month, plausible: false }, "de"));
    expect(model.series.map((s) => s.quantity)).toEqual(["pv_production"]);
  });

  it("a year has twelve months", () => {
    const year = energyDoc({ span: "year", date: "2026-01-01", items: [period("2026-11"), period("2026-12")] });
    const model = defined(chartOf(year, "de"));
    expect(model.points).toHaveLength(12);
    expect(nth(model.points, 10).open).toEqual({ span: "month", date: "2026-11-01" });
    expect(nth(model.points, 10).long).toBe("November 2026");
    expect(nth(model.points, 0).open).toBeNull();
  });
});

describe("the drawn chart", () => {
  it("opens the day behind a bar and nothing behind a gap", () => {
    const wrapper = mount(EnergyChart, { props: { model: defined(chartOf(month, "de")) } });
    const { config } = nth(charts, 0);
    expect(config.type).toBe("bar");
    config.options.onClick({}, [{ index: 24 }]);
    config.options.onClick({}, []);
    expect(wrapper.emitted("open")).toBeUndefined();
    config.options.onClick({}, [{ index: 23 }]);
    expect(wrapper.emitted("open")).toEqual([[{ span: "day", date: "2026-12-24" }]]);
  });

  it("gives the curves of a day the same room beside the axis", () => {
    const width = () => {
      const scale = { width: 20 };
      nth(charts, charts.length - 1).config.options.scales.y.afterFit(scale);
      return scale.width;
    };
    mount(EnergyChart, { props: { model: defined(chartOf(energyDoc({ curve: curve({ pv_production: ["5"] }) }), "de")) } });
    expect(nth(charts, 0).config.options.scales.y.max).toBeUndefined();
    const power = width();
    const charge = mount(EnergyChart, { props: { model: defined(storageChart(curveDoc(), curveItem(), "de")) } });
    expect(width()).toBe(power);
    expect(nth(charts, 1).config.options.scales.y.max).toBe(100);
    expect(charge.find("[data-test='legend']").exists()).toBe(false);
  });

  it("names its series in words", () => {
    const wrapper = mount(EnergyChart, { props: { model: defined(chartOf(month, "de")) } });
    expect(wrapper.get("[data-test='legend']").text()).toMatch(/Erzeugung.*Verbrauch.*unvollständig/);
  });

  it("is drawn anew for other numbers and another theme, and removed at the end", async () => {
    const wrapper = mount(EnergyChart, { props: { model: defined(chartOf(month, "de")) } });
    await wrapper.setProps({ model: defined(chartOf(energyDoc({ curve: curve({ pv_production: ["5"] }) }), "de")) });
    expect(charts.map((c) => c.destroyed)).toEqual([true, false]);
    document.documentElement.dataset.theme = "dark";
    await vi.waitFor(() => expect(charts).toHaveLength(3));
    wrapper.unmount();
    expect(charts.every((c) => c.destroyed)).toBe(true);
    delete document.documentElement.dataset.theme;
  });
});

describe("the table beside the chart", () => {
  it("has the same numbers, says what is incomplete and opens a day too", async () => {
    const wrapper = mount(EnergyTable, { props: { model: defined(chartOf(month, "de")) } });
    const rows = wrapper.findAll("tbody tr");
    expect(rows).toHaveLength(31);
    expect(nth(rows, 23).text()).toContain("5,5");
    expect(nth(rows, 23).text()).toContain("31,2");
    expect(nth(rows, 23).text()).toContain("unvollständig");
    expect(nth(rows, 22).text()).not.toContain("unvollständig");
    expect(nth(rows, 24).text()).toContain("–");
    expect(nth(rows, 24).find("button").exists()).toBe(false);
    await nth(rows, 23).get("button").trigger("click");
    expect(wrapper.emitted("open")).toEqual([[{ span: "day", date: "2026-12-24" }]]);
  });
});

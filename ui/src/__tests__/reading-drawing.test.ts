import { enableAutoUnmount, mount } from "@vue/test-utils";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import ReadingChart from "../components/energy/ReadingChart.vue";
import type { ReadingLine } from "../readingChart";
import { language } from "../text";
import { nth } from "./helpers";
import { dayDoc } from "./readingHelpers";

interface FakeConfig {
  type: string;
  data: { labels?: string[]; datasets: { label: string; data: unknown[]; spanGaps?: boolean; stepped?: boolean; fill?: unknown; pointRadius?: unknown }[] };
  options: {
    scales: { x: { min?: number; max?: number; afterBuildTicks?: (scale: { ticks: { value: number }[] }) => void }; y: { beginAtZero?: boolean } };
    plugins: { tooltip: { filter?: (item: { datasetIndex: number }) => boolean } };
  };
}
const charts = vi.hoisted((): FakeConfig[] => []);
vi.mock("chart.js", () => {
  class Chart {
    static register(): void {
      // nothing to draw with here: jsdom has no canvas
    }
    constructor(_canvas: unknown, config: FakeConfig) {
      charts.push(config);
    }
    destroy(): void {
      // nothing was drawn
    }
  }
  const part = {};
  return {
    Chart, BarController: part, BarElement: part, CategoryScale: part, Filler: part, LinearScale: part,
    LineController: part, LineElement: part, PointElement: part, Tooltip: part,
  };
});
enableAutoUnmount(afterEach);
beforeEach(() => {
  charts.length = 0;
  language.value = "de";
});

const doc = dayDoc("2026-10-24T22:00:00Z", "2026-10-25", 25);
const start = Date.parse(doc.start);
const line = (id: string, withBand: boolean): ReadingLine => ({
  id, name: id, level: withBand ? "hour" : "raw",
  dots: [{ x: start, y: 1 }, { x: start + 1, y: null }, { x: start + 2, y: 2 }],
  band: withBand ? [{ x: start, low: 0, high: 3 }] : null,
});
const draw = (props: Partial<InstanceType<typeof ReadingChart>["$props"]>) =>
  mount(ReadingChart, { props: { lines: [], bars: [], slots: [1, 2], unit: "V", doc, stepped: false, figures: true, ...props } });

it("draws lines over the whole day with a gap where nothing is known", () => {
  draw({ lines: [line("a", false), line("b", false)] });
  const { type, data, options } = nth(charts, 0);
  expect([type, data.datasets.map((d) => d.label)]).toEqual(["line", ["a", "b"]]);
  expect(nth(data.datasets, 0)).toMatchObject({ spanGaps: false, stepped: false, pointRadius: [2, 0, 2] });
  expect(nth(data.datasets, 0).data[1]).toEqual({ x: start + 1, y: Number.NaN });
  expect([options.scales.x.min, options.scales.x.max]).toEqual([start, Date.parse(doc.end)]);
  expect(options.scales.y.beginAtZero).toBeUndefined();
  const scale = { ticks: [{ value: 0 }] };
  options.scales.x.afterBuildTicks?.(scale);
  expect(scale.ticks).toHaveLength(25);
});

it("puts the band behind a single line only, and out of the tooltip", () => {
  draw({ lines: [line("a", true)] });
  const { data, options } = nth(charts, 0);
  expect(data.datasets.map((d) => [d.label, d.fill])).toEqual([["", false], ["", "-1"], ["a", undefined]]);
  expect([0, 1, 2].map((datasetIndex) => options.plugins.tooltip.filter?.({ datasetIndex }))).toEqual([false, false, true]);
  draw({ lines: [line("a", true), line("b", true)] });
  expect(nth(charts, 1).data.datasets).toHaveLength(2);
});

it("draws bars from zero, 25 of them when the clock goes back", () => {
  draw({ bars: [{ id: "e", name: "Bezug", values: doc.parts.map(() => 1) }], unit: "kWh" });
  const { type, data, options } = nth(charts, 0);
  expect([type, data.labels?.length, options.scales.y.beginAtZero]).toEqual(["bar", 25, true]);
  expect(data.labels?.slice(1, 5)).toEqual(["01:00", "02:00", "02:00", "03:00"]);
});

it("leaves out the hour that does not exist when the clock goes forward", () => {
  const spring = dayDoc("2026-03-28T23:00:00Z", "2026-03-29", 23);
  draw({ bars: [{ id: "e", name: "Bezug", values: spring.parts.map(() => 1) }], doc: spring });
  const { labels } = nth(charts, 0).data;
  expect([labels?.length, labels?.slice(0, 4)]).toEqual([23, ["00:00", "01:00", "03:00", "04:00"]]);
});

it("promises figures below only when there are some", () => {
  const alt = (figures: boolean) => draw({ lines: [line("a", false)], figures }).get("canvas").attributes("aria-label");
  expect(alt(true)).toBe("Verlauf der gewählten Werte. Die wichtigsten Zahlen stehen darunter.");
  expect(alt(false)).toBe("Verlauf der gewählten Werte.");
});

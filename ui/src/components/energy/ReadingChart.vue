<script setup lang="ts">
import {
  BarController,
  BarElement,
  CategoryScale,
  Chart,
  type ChartDataset,
  type ChartOptions,
  Filler,
  LinearScale,
  LineController,
  LineElement,
  PointElement,
  Tooltip,
} from "chart.js";
import { onBeforeUnmount, useTemplateRef, watch } from "vue";
import type { CalendarDoc } from "../../api/types";
import { lonelyDots, token, tooltipColours, useRedraw } from "../../chartTheme";
import { clockIn, momentIn } from "../../energyDates";
import type { ReadingBars, ReadingLine } from "../../readingChart";
import { partLabel } from "../../readingText";
import { language, t } from "../../text";
import { figure } from "../shownValue";

/** The course of numbers as lines, or of counters as bars; never both. */
const props = defineProps<{
  lines: ReadingLine[];
  bars: ReadingBars[];
  /** The colour of each line or bar, 1 to 8. */
  slots: number[];
  unit: string;
  doc: CalendarDoc;
  /** A number without a unit holds until it changes. */
  stepped: boolean;
  /** Whether the main figures stand below. */
  figures: boolean;
}>();

Chart.register(
  BarController, BarElement, CategoryScale, Filler, LinearScale, LineController, LineElement, PointElement, Tooltip,
);

const canvas = useTemplateRef<HTMLCanvasElement>("canvas");
let chart: { destroy(): void } | null = null;
const colourOf = (index: number): string => token(`--reading-${props.slots[index] ?? 1}`);
const HALF_AN_HOUR = 1_800_000;

/** The drawing library wants numbers; it leaves out what is none. */
const drawn = (value: number | null): number => value ?? Number.NaN;

type Line = ChartDataset<"line", { x: number; y: number }[]>;

function lineSet(line: ReadingLine, index: number): Line {
  const colour = colourOf(index);
  return {
    label: line.name,
    data: line.dots.map(({ x, y }) => ({ x, y: drawn(y) })),
    borderColor: colour,
    backgroundColor: colour,
    borderWidth: 2,
    pointRadius: lonelyDots(line.dots.map((d) => d.y)),
    pointHoverRadius: 4,
    stepped: props.stepped,
    spanGaps: false,
  };
}

/** Two lines nobody sees, with the area between them; behind the line of the means. */
function bandSets(line: ReadingLine): Line[] {
  const { band } = line;
  if (band === null || props.lines.length > 1) return [];
  const edge = { borderWidth: 0, pointRadius: 0, pointHoverRadius: 0, spanGaps: false };
  return [
    { ...edge, label: "", data: band.map(({ x, low }) => ({ x, y: drawn(low) })), fill: false },
    { ...edge, label: "", data: band.map(({ x, high }) => ({ x, y: drawn(high) })), fill: "-1", backgroundColor: `${colourOf(0)}33` },
  ];
}

function timeOf(line: ReadingLine | undefined, x: number): string {
  const { zone, span } = props.doc;
  if (line?.level === "day") return momentIn(x, zone, language.value, false);
  if (line?.level !== "hour") return span === "day" ? clockIn(new Date(x), zone, language.value) : momentIn(x, zone, language.value);
  const from = x - HALF_AN_HOUR;
  const begin = span === "day" ? clockIn(new Date(from), zone, language.value) : momentIn(from, zone, language.value);
  return `${begin} – ${clockIn(new Date(x + HALF_AN_HOUR), zone, language.value)}`;
}

const frame = () => ({
  animation: false as const,
  maintainAspectRatio: false,
  locale: language.value,
  font: { family: getComputedStyle(document.body).fontFamily },
});
const valueAxis = () => ({
  grid: { color: token("--line") },
  border: { display: false },
  title: { display: props.unit !== "", text: props.unit, color: token("--fg-dim") },
  ticks: { color: token("--fg-dim"), maxTicksLimit: 6 },
});
const timeAxis = () => ({
  grid: { display: false },
  border: { color: token("--line") },
  ticks: { color: token("--fg-dim"), maxRotation: 0, autoSkipPadding: 14 },
});

function rangeOf(line: ReadingLine | undefined, x: number): string {
  const at = props.lines.length === 1 ? line?.band?.find((b) => b.x === x) : undefined;
  if (at === undefined || at.low === null || at.high === null) return "";
  return ` (${figure(at.low, "")} – ${figure(at.high, props.unit)})`;
}

function drawLines(area: HTMLCanvasElement): void {
  const starts = props.doc.parts.map((p) => Date.parse(p.start));
  const names = new Map(props.doc.parts.map((p, i) => [starts[i], partLabel(p, props.doc, language.value)]));
  const bands = props.lines.flatMap(bandSets);
  const lineAt = (datasetIndex: number) => props.lines[datasetIndex - bands.length];
  const axis = timeAxis();
  const options: ChartOptions<"line"> = {
    ...frame(),
    parsing: false,
    interaction: { mode: "nearest", axis: "x", intersect: false },
    scales: {
      x: {
        ...axis,
        type: "linear",
        min: Date.parse(props.doc.start),
        max: Date.parse(props.doc.end),
        afterBuildTicks: (scale) => {
          scale.ticks = starts.map((value) => ({ value }));
        },
        ticks: { ...axis.ticks, callback: (value) => names.get(Number(value)) ?? "" },
      },
      y: valueAxis(),
    },
    plugins: {
      tooltip: {
        ...tooltipColours(),
        filter: (item) => item.datasetIndex >= bands.length,
        callbacks: {
          title: (items) => timeOf(lineAt(items[0]?.datasetIndex ?? -1), items[0]?.parsed.x ?? 0),
          label: (item) => {
            const text = `${item.dataset.label ?? ""}: ${figure(item.parsed.y ?? 0, props.unit)}`;
            return text + rangeOf(lineAt(item.datasetIndex), item.parsed.x ?? 0);
          },
        },
      },
    },
  };
  chart = new Chart<"line", { x: number; y: number }[]>(area, {
    type: "line", data: { datasets: [...bands, ...props.lines.map((line, index) => lineSet(line, index))] }, options,
  });
}

function drawBars(area: HTMLCanvasElement): void {
  const { doc } = props;
  const datasets = props.bars.map((one, index) => ({
    label: one.name,
    data: one.values,
    backgroundColor: colourOf(index),
    borderRadius: 3,
    maxBarThickness: 26,
    categoryPercentage: 0.8,
    barPercentage: 0.9,
  }));
  chart = new Chart<"bar", (number | null)[]>(area, {
    type: "bar",
    data: { labels: doc.parts.map((p) => partLabel(p, doc, language.value)), datasets },
    options: {
      ...frame(),
      interaction: { mode: "index", intersect: false },
      scales: { x: timeAxis(), y: { ...valueAxis(), beginAtZero: true } },
      plugins: {
        tooltip: {
          ...tooltipColours(),
          callbacks: {
            title: (items) => {
              const part = doc.parts[items[0]?.dataIndex ?? -1];
              return part === undefined ? "" : partLabel(part, doc, language.value, true);
            },
            label: (item) => `${item.dataset.label ?? ""}: ${figure(item.parsed.y ?? 0, props.unit)}`,
          },
        },
      },
    },
  });
}

function draw(): void {
  chart?.destroy();
  chart = null;
  if (canvas.value === null) return;
  if (props.bars.length > 0) drawBars(canvas.value);
  else drawLines(canvas.value);
}

useRedraw(draw);
watch([() => [props.lines, props.bars, props.slots, props.doc], language], draw);
onBeforeUnmount(() => {
  chart?.destroy();
  chart = null;
});
</script>

<template>
  <div>
    <ul class="legend" data-test="reading-legend">
      <li v-for="(one, i) in bars.length > 0 ? bars : lines" :key="one.id">
        <span class="mark" :style="{ background: `var(--reading-${slots[i] ?? 1})` }" aria-hidden="true" />{{ one.name }}
      </li>
      <li v-if="lines.length === 1 && lines[0]?.band" class="help">{{ t("readings.band") }}</li>
    </ul>
    <div class="plot">
      <canvas ref="canvas" role="img" :aria-label="t(figures ? 'readings.chart.alt' : 'readings.chart.alt.plain')" />
    </div>
  </div>
</template>

<style scoped>
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 18px;
  list-style: none;
  margin: 0 0 8px;
  padding: 0;
  font-size: 13px;
}
.legend li {
  display: flex;
  align-items: center;
  gap: 7px;
}
.mark {
  width: 14px;
  height: 4px;
  border-radius: 2px;
}
.plot {
  position: relative;
  height: 300px;
}
</style>

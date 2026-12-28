<script setup lang="ts">
import {
  BarController,
  BarElement,
  CategoryScale,
  Chart,
  type ChartDataset,
  LinearScale,
  LineController,
  LineElement,
  PointElement,
  Tooltip,
} from "chart.js";
import { computed, onBeforeUnmount, onMounted, useTemplateRef, watch } from "vue";
import type { EnergyQuantity } from "../../api/types";
import { type ChartModel, type ChartPoint, type ChartSeries, shownValue } from "../../energyChart";
import { language, t } from "../../text";

const props = defineProps<{ model: ChartModel }>();
const emit = defineEmits<{ open: [target: NonNullable<ChartPoint["open"]>] }>();

Chart.register(
  BarController, BarElement, CategoryScale, LinearScale, LineController, LineElement, PointElement, Tooltip,
);

const canvas = useTemplateRef<HTMLCanvasElement>("canvas");
let chart: Chart<"bar" | "line"> | null = null;

const COLOURS: Record<EnergyQuantity, string> = {
  pv_production: "sun",
  house_consumption: "house",
  grid_import: "grid",
  grid_export: "grid",
  battery_charge: "battery",
  battery_discharge: "battery",
};
/** Import and export share the colour of the grid; the export is dashed. */
const DASHED = new Set<EnergyQuantity>(["grid_export"]);

const token = (name: string): string => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const nameOf = (quantity: EnergyQuantity): string => t(`energy.quantity.${quantity}`);
const anyPartial = computed(() => props.model.series.some((one) => one.partial.includes(true)));

/** Diagonal lines in the colour: a bar whose sum has gaps. */
function hatched(colour: string): CanvasPattern | string {
  const tile = document.createElement("canvas");
  tile.width = tile.height = 8;
  const pen = tile.getContext("2d");
  if (pen === null) return colour;
  pen.strokeStyle = colour;
  pen.lineWidth = 2;
  for (const shift of [-8, 0, 8]) {
    pen.moveTo(shift, 8);
    pen.lineTo(shift + 8, 0);
  }
  pen.stroke();
  return pen.createPattern(tile, "repeat") ?? colour;
}

function dataset(one: ChartSeries): ChartDataset<"bar" | "line", (number | null)[]> {
  const colour = token(`--energy-${COLOURS[one.quantity]}`);
  const label = nameOf(one.quantity);
  if (props.model.kind === "line") {
    return {
      type: "line",
      label,
      data: one.values,
      borderColor: colour,
      backgroundColor: colour,
      borderWidth: 2,
      borderDash: DASHED.has(one.quantity) ? [6, 4] : [],
      pointRadius: 0,
      pointHoverRadius: 4,
      spanGaps: false,
    };
  }
  const pattern = hatched(colour);
  return {
    type: "bar",
    label,
    data: one.values,
    backgroundColor: one.partial.map((partial) => (partial || DASHED.has(one.quantity) ? pattern : colour)),
    borderColor: colour,
    borderWidth: one.partial.map((partial) => (partial || DASHED.has(one.quantity) ? 1 : 0)),
    borderRadius: 3,
    maxBarThickness: 26,
    categoryPercentage: 0.8,
    barPercentage: 0.9,
  };
}

const amount = (value: number): string => `${shownValue(value, props.model.unit, language.value)} ${props.model.unit}`;

function draw(): void {
  chart?.destroy();
  chart = null;
  if (canvas.value === null) return;
  const { model } = props;
  const dim = token("--fg-dim");
  chart = new Chart<"bar" | "line", (number | null)[]>(canvas.value, {
    type: model.kind,
    data: { labels: model.points.map((p) => p.label), datasets: model.series.map(dataset) },
    options: {
      animation: false,
      maintainAspectRatio: false,
      locale: language.value,
      font: { family: getComputedStyle(document.body).fontFamily },
      interaction: { mode: "index", intersect: false },
      onClick: (_event, found) => {
        const target = model.points[found[0]?.index ?? -1]?.open;
        if (target) emit("open", target);
      },
      scales: {
        x: { grid: { display: false }, border: { color: token("--line") }, ticks: { color: dim, maxRotation: 0, autoSkipPadding: 14 } },
        y: {
          beginAtZero: true,
          grid: { color: token("--line") },
          border: { display: false },
          title: { display: true, text: model.unit, color: dim },
          ticks: { color: dim, maxTicksLimit: 6 },
        },
      },
      plugins: {
        tooltip: {
          backgroundColor: token("--surface"),
          titleColor: token("--fg"),
          bodyColor: token("--fg"),
          borderColor: token("--line"),
          borderWidth: 1,
          boxPadding: 4,
          callbacks: {
            title: (items) => model.points[items[0]?.dataIndex ?? -1]?.long ?? "",
            label: (item) => {
              const gaps = model.series[item.datasetIndex]?.partial[item.dataIndex] === true;
              const text = `${item.dataset.label ?? ""}: ${amount(item.parsed.y ?? 0)}`;
              return gaps ? `${text} (${t("energy.course.partial")})` : text;
            },
          },
        },
      },
    },
  });
}

const scheme = window.matchMedia?.("(prefers-color-scheme: dark)");
const themed = new MutationObserver(draw);
onMounted(() => {
  draw();
  themed.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  scheme?.addEventListener("change", draw);
});
watch([() => props.model, language], draw);
onBeforeUnmount(() => {
  themed.disconnect();
  scheme?.removeEventListener("change", draw);
  chart?.destroy();
  chart = null;
});
</script>

<template>
  <div>
    <ul class="legend" data-test="legend">
      <li v-for="one in model.series" :key="one.quantity">
        <span
          class="mark"
          :class="[COLOURS[one.quantity], { dashed: DASHED.has(one.quantity), line: model.kind === 'line' }]"
          aria-hidden="true"
        />{{ nameOf(one.quantity) }}
      </li>
      <li v-if="anyPartial"><span class="mark gaps" aria-hidden="true" />{{ t("energy.course.partial") }}</li>
    </ul>
    <div class="plot" :class="{ clickable: model.points.some((p) => p.open) }">
      <canvas ref="canvas" role="img" :aria-label="t('energy.course.alt')" />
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
  --colour: var(--fg-dim);
  width: 12px;
  height: 12px;
  border-radius: 2px;
  background: var(--colour);
}
.mark.sun {
  --colour: var(--energy-sun);
}
.mark.house {
  --colour: var(--energy-house);
}
.mark.grid {
  --colour: var(--energy-grid);
}
.mark.battery {
  --colour: var(--energy-battery);
}
.mark.dashed,
.mark.gaps {
  background: repeating-linear-gradient(135deg, var(--colour) 0 2px, transparent 2px 5px);
  outline: 1px solid var(--colour);
}
.mark.line {
  width: 18px;
  height: 0;
  background: none;
  outline: 0;
  border-top: 2px solid var(--colour);
  border-radius: 0;
}
.mark.line.dashed {
  border-top-style: dashed;
}
.plot {
  position: relative;
  height: 260px;
}
.plot.clickable {
  cursor: pointer;
}
</style>

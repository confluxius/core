<script setup lang="ts">
import { numberText } from "../../batteryText";
import { fieldValue } from "../../eventTarget";
import { useBatteryGroup, type BatteryRow } from "../../stores/batteryGroup";
import { language, t } from "../../text";

/** The batteries to choose from; what is missing for a chosen one is asked for in its row. */
const editor = useBatteryGroup();

function socText(row: BatteryRow): string {
  return row.value === null ? "–" : `${numberText(row.value, language.value)} %`;
}
function capacityText(row: BatteryRow): string {
  if (row.capacity === "") return t("battery.editor.capacity.none");
  if (row.capacity_value === null) return t("battery.editor.capacity.reported");
  return `${numberText(row.capacity_value, language.value)} Ah (${t("battery.editor.capacity.reported")})`;
}
</script>

<template>
  <ul class="batteries">
    <li v-for="row in editor.rows" :key="row.soc" data-test="battery-row">
      <label class="choice">
        <input type="checkbox" :checked="row.on" data-test="battery-on" @change="editor.toggle(row.soc)" />
        <span class="name">{{ editor.nameOf(row) }}</span>
        <span class="soc">{{ socText(row) }}</span>
        <span v-if="!row.on || row.capacity !== ''" class="capacity">{{ capacityText(row) }}</span>
      </label>
      <div v-if="row.on && (row.capacity === '' || editor.strands)" class="asked">
        <label v-if="row.capacity === ''" class="field">
          <span>{{ t("battery.editor.capacity") }}</span>
          <input :value="row.typed" inputmode="decimal" autocomplete="off" data-test="battery-capacity" @input="row.typed = fieldValue($event)" />
        </label>
        <label v-if="editor.strands" class="field">
          <span>{{ t("battery.editor.strand") }}</span>
          <input :value="row.strand" inputmode="numeric" autocomplete="off" data-test="battery-strand" @input="row.strand = fieldValue($event)" />
        </label>
      </div>
      <p v-if="row.on && editor.errors[row.soc]" class="err" role="alert">{{ editor.errors[row.soc] }}</p>
    </li>
  </ul>
</template>

<style scoped>
.batteries {
  list-style: none;
  margin: 0;
  padding: 0;
}
li {
  border-top: 1px solid var(--line);
  padding: 10px 0;
}
li:first-child {
  border-top: 0;
}
.choice {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) 5rem 13rem;
  gap: 4px 12px;
  align-items: center;
  font-weight: 400;
  cursor: pointer;
}
.choice input {
  width: auto;
}
.name {
  font-weight: 600;
  overflow-wrap: anywhere;
}
.soc {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.capacity {
  color: var(--fg-dim);
}
.asked {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 16px;
  margin: 8px 0 0 28px;
}
.asked .field {
  width: 11rem;
}
.err {
  margin: 8px 0 0 28px;
}
@media (max-width: 600px) {
  .choice {
    grid-template-columns: auto minmax(0, 1fr) auto;
  }
  .capacity {
    grid-column: 2 / -1;
  }
}
</style>

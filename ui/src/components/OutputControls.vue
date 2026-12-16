<script setup lang="ts">
import { setValueOf, fieldValue } from "../eventTarget";
import { computed, ref } from "vue";
import type { OutputValue } from "../api/types";
import { outcomeText, actionLabel } from "../stores/commandState";
import { useCommands } from "../stores/commands";
import { useDevices, type DeviceView } from "../stores/devices";
import {
  panelsOf,
  refusalOf,
  valueInWords,
  type ControlButton,
  type OutputPanel,
  type ValueControl,
  type ValueRefusal,
} from "../stores/outputView";
import { useSession } from "../stores/session";
import { t } from "../text";
import ConfirmDialog from "./ConfirmDialog.vue";

const props = defineProps<{ device: DeviceView }>();

const session = useSession();
const devices = useDevices();
const commands = useCommands();

const panels = computed(() =>
  panelsOf(devices.outputsOf(props.device.uid), {
    role: session.role,
    controlActive: devices.controlActive,
    device: props.device,
    entities: devices.entities,
    states: devices.states,
  }),
);

interface Pending {
  panel: string;
  text: string;
  label: string;
  action: () => void;
  undo: () => void;
}
const pending = ref<Pending | null>(null);
/** What the slider of an output is set to while the user drags it; absent: follow the device. */
const dragged = ref<Record<string, number>>({});

/** What a value output is set to in its field, before it is sent; absent: what the device holds. */
const drafts = ref<Record<string, string>>({});
/** Why the last attempt to send a value was refused, per output. */
const refused = ref<Record<string, ValueRefusal>>({});

function draftOf(panel: OutputPanel, control: ValueControl): string {
  const first = control.kind === "choice" ? (control.options[0]?.value ?? "") : "";
  // a value the device holds that could not be sent (255: "not limited") fills no field
  const now = control.value !== null && refusalOf(control, control.value) === null ? control.value : null;
  return drafts.value[panel.id] ?? now ?? first;
}

/** A number field is sent only once a value stands in it; there is no preset. */
function valueUnset(panel: OutputPanel, control: ValueControl): boolean {
  return draftOf(panel, control) === "";
}

function edit(panel: OutputPanel, event: Event): void {
  const field = event.target;
  if (!(field instanceof HTMLInputElement || field instanceof HTMLSelectElement)) return;
  drafts.value = { ...drafts.value, [panel.id]: field.value };
  const rest = { ...refused.value };
  delete rest[panel.id];
  refused.value = rest;
}

function hint(panel: OutputPanel, control: ValueControl): string {
  const why = refused.value[panel.id];
  if (why === undefined) return "";
  return t(`outputs.value.hint.${why}`, { min: control.min, max: control.max, step: control.step ?? "" });
}

function sendValue(panel: OutputPanel, control: ValueControl): void {
  if (disabled(panel, false)) return;
  const text = draftOf(panel, control);
  const why = refusalOf(control, text);
  if (why !== null) {
    refused.value = { ...refused.value, [panel.id]: why };
    return;
  }
  const label = valueInWords(control, text);
  const run = () => void commands.send(panel.id, outputValue(control.entityId, null), text, false);
  if (panel.confirm) {
    pending.value = { panel: panel.id, text: `${panel.name}: ${label}?`, label, action: run, undo: () => undefined };
  } else {
    run();
  }
}

function keyOf(panel: OutputPanel): string {
  return panel.id.slice(panel.id.lastIndexOf("/") + 1);
}

function suffix(button: ControlButton): string {
  if (button.action === "state") return button.setpoint === "1" ? "on" : "off";
  return button.action;
}

function outputValue(entityId: string, button: ControlButton | null): OutputValue {
  const item = devices.outputsOf(props.device.uid).find((o) => o.values.some((v) => v.entity_id === entityId));
  const found = item?.values.find((v) => v.entity_id === entityId);
  return (
    found ?? {
      entity_id: entityId,
      point: entityId,
      entity_type: "",
      action: button?.action ?? null,
      writable: true,
    }
  );
}

function disabled(panel: OutputPanel, stop: boolean): boolean {
  if (stop) return false;
  return panel.locked !== null || commands.locked(panel.id);
}

function click(panel: OutputPanel, button: ControlButton): void {
  if (disabled(panel, button.stop)) return;
  const run = () => void commands.send(panel.id, outputValue(button.entityId, button), button.setpoint, button.action !== "state");
  if (panel.confirm && !button.stop) {
    pending.value = {
      panel: panel.id,
      text: `${panel.name}: ${button.label}?`,
      label: button.label,
      action: run,
      undo: () => undefined,
    };
  } else {
    run();
  }
}

function shownSlider(panel: OutputPanel): number {
  return dragged.value[panel.id] ?? panel.slider?.value ?? panel.slider?.min ?? 0;
}

function slide(panel: OutputPanel, event: Event): void {
  const slider = panel.slider;
  if (!slider || disabled(panel, false)) return;
  const value = Number(fieldValue(event));
  dragged.value = { ...dragged.value, [panel.id]: value };
  const label = actionLabel(slider.action, String(value));
  const undo = () => {
    const rest = { ...dragged.value };
    delete rest[panel.id];
    dragged.value = rest;
    setValueOf(event, String(slider.value ?? slider.min));
  };
  const run = () => {
    void commands.send(panel.id, outputValue(slider.entityId, null), String(value), false);
    const rest = { ...dragged.value };
    delete rest[panel.id];
    dragged.value = rest;
  };
  if (panel.confirm) {
    pending.value = { panel: panel.id, text: `${panel.name}: ${label}?`, label, action: run, undo };
  } else {
    run();
  }
}

function confirmPending(): void {
  const p = pending.value;
  pending.value = null;
  if (!p) return;
  // the output may have been locked while the question stood open (lost answer, unreachable)
  const panel = panels.value.find((x) => x.id === p.panel);
  if (panel?.mode !== "controls" || disabled(panel, false)) {
    p.undo();
    return;
  }
  p.action();
}
function cancelPending(): void {
  const p = pending.value;
  pending.value = null;
  p?.undo();
}

function status(panel: OutputPanel): { text: string; lost: boolean } | null {
  const last = commands.latest(panel.id);
  if (!last) return null;
  const text = outcomeText(last.phase, last.button, last.reason, last.retryAfter);
  if (text === "") return null;
  return { text, lost: last.phase === "lost" };
}
</script>

<template>
  <div v-if="panels.length" class="outputs" data-test="outputs">
    <section v-for="panel in panels" :key="panel.id" class="output" :data-test="`output-${keyOf(panel)}`">
      <div class="title">
        <b>{{ panel.name }}</b>
        <span v-if="panel.stateText" class="state-text">{{ panel.stateText }}</span>
      </div>
      <p v-if="panel.mode === 'control_off'" class="note">{{ t("command.reason.control_off") }}</p>
      <template v-else>
        <p v-if="panel.locked" class="note bad">{{ panel.locked }}</p>
        <div class="row">
          <button
            v-for="button in panel.buttons"
            :key="`${button.action}-${button.setpoint}`"
            class="btn"
            :class="{ stop: button.stop }"
            type="button"
            :disabled="disabled(panel, button.stop)"
            :data-test="`output-${keyOf(panel)}-${suffix(button)}`"
            @click="click(panel, button)"
          >
            {{ button.label }}
          </button>
        </div>
        <div v-if="panel.slider" class="slide">
          <input
            class="slider"
            type="range"
            :min="panel.slider.min"
            :max="panel.slider.max"
            :value="shownSlider(panel)"
            :disabled="disabled(panel, false)"
            :aria-label="actionLabel(panel.slider.action, String(shownSlider(panel)))"
            :data-test="`output-${keyOf(panel)}-${panel.slider.action}`"
            @change="slide(panel, $event)"
          />
          <div class="ends">
            <span :data-test="`output-${keyOf(panel)}-${panel.slider.action}-min`">{{
              t(`outputs.slider.${panel.slider.action}.min`, { value: panel.slider.min })
            }}</span>
            <span class="now" :data-test="`output-${keyOf(panel)}-${panel.slider.action}-now`">{{ shownSlider(panel) }} %</span>
            <span :data-test="`output-${keyOf(panel)}-${panel.slider.action}-max`">{{
              t(`outputs.slider.${panel.slider.action}.max`, { value: panel.slider.max })
            }}</span>
          </div>
        </div>
        <div v-if="panel.value" class="value">
          <select
            v-if="panel.value.kind === 'choice'"
            :value="draftOf(panel, panel.value)"
            :disabled="disabled(panel, false)"
            :aria-label="`${panel.name}: ${t('outputs.value.field')}`"
            :data-test="`output-${keyOf(panel)}-value`"
            @change="edit(panel, $event)"
          >
            <option v-for="option in panel.value.options" :key="option.value" :value="option.value">
              {{ option.label }}
            </option>
          </select>
          <input
            v-else
            type="number"
            :min="panel.value.min"
            :max="panel.value.max"
            :step="panel.value.step ?? 'any'"
            :value="draftOf(panel, panel.value)"
            :disabled="disabled(panel, false)"
            :aria-label="`${panel.name}: ${t('outputs.value.field')}`"
            :data-test="`output-${keyOf(panel)}-value`"
            @input="edit(panel, $event)"
          />
          <span v-if="panel.value.kind === 'number' && panel.value.unit" class="unit">{{ panel.value.unit }}</span>
          <button
            class="btn"
            type="button"
            :disabled="disabled(panel, false) || valueUnset(panel, panel.value)"
            :data-test="`output-${keyOf(panel)}-value-send`"
            @click="sendValue(panel, panel.value)"
          >
            {{ t("outputs.value.send") }}
          </button>
        </div>
        <p
          v-if="panel.value && hint(panel, panel.value)"
          class="note bad"
          role="alert"
          :data-test="`output-${keyOf(panel)}-value-hint`"
        >
          {{ hint(panel, panel.value) }}
        </p>
        <ConfirmDialog
          v-if="pending && pending.panel === panel.id"
          :text="pending.text"
          :confirm-label="pending.label"
          @confirm="confirmPending"
          @cancel="cancelPending"
        />
        <p v-if="status(panel)" class="note" :class="{ bad: status(panel)?.lost }" role="status">
          {{ status(panel)?.text }}
          <template v-if="status(panel)?.lost">
            <RouterLink :to="{ path: '/protokoll', query: { tab: 'befehle' } }">{{ t("outputs.see_log") }}</RouterLink>
            <button
              class="btn"
              type="button"
              :data-test="`output-${keyOf(panel)}-understood`"
              @click="commands.acknowledge(panel.id)"
            >
              {{ t("outputs.understood") }}
            </button>
          </template>
        </p>
      </template>
    </section>
  </div>
</template>

<style scoped>
.outputs {
  grid-column: 1 / -1;
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 8px;
}
.output {
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 8px 12px;
}
.title {
  display: flex;
  gap: 10px;
  align-items: baseline;
}
.state-text {
  color: var(--fg-dim);
  font-size: 12.5px;
}
.row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 6px;
}
.btn {
  font-size: 13px;
  padding: 6px 12px;
}
.value {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
  margin-top: 8px;
}
.unit {
  color: var(--fg-dim);
  font-size: 12.5px;
}
.slide {
  margin-top: 8px;
}
.slider {
  width: 100%;
  margin: 0;
}
.ends {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: 12.5px;
  color: var(--fg-dim);
}
.ends .now {
  color: inherit;
  font-weight: 600;
}
.note {
  margin: 6px 0 0;
  font-size: 12.5px;
  color: var(--fg-dim);
}
.note.bad {
  color: var(--bad, inherit);
}
@media (max-width: 760px) {
  .btn {
    flex: 1 1 30%;
    padding: 10px 12px;
  }
}
</style>

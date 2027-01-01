<script setup lang="ts">
import { checkedOf, fieldValue } from "../eventTarget";
import { computed } from "vue";
import { useDevices, type DeviceView, type EntityRecord } from "../stores/devices";
import { isButton } from "../stores/display";
import { t } from "../text";
import { profileText } from "./pointText";
import { rolesForEntity } from "./roles";

/** Every value of a device in one table: shown in the device list (and where), its own name and
 * its role in the energy balance. The owner keeps and saves all three. */
const props = defineProps<{
  device: DeviceView;
  /** Own names by entity id ("" for the name of the profile). */
  names: Record<string, string>;
  /** Roles by point; only the points in `rolePoints` have one. */
  roles: Record<string, string>;
  rolePoints: string[];
  /** The shown values, in their order. */
  selection: string[];
  /** The stored choice of the display is dropped on saving; the selection shows the default. */
  reset: boolean;
}>();
const emit = defineEmits<{
  "update:names": [names: Record<string, string>];
  "update:roles": [roles: Record<string, string>];
  "update:selection": [selection: string[]];
  "update:reset": [reset: boolean];
}>();

const MAX_DISPLAY = 12;
const NAME_MAX = 64;
const SUM = "sum:power";

const devices = useDevices();
const own = computed(() => devices.entitiesOf(props.device.uid));

interface Row {
  /** The point, the entity id of a value without one, or `sum:power`. */
  key: string;
  entity: EntityRecord | null;
}

const available = computed(() => props.device.display?.available ?? []);
/** The shown values first, in their order, then the other values, then what only the display has. */
const rows = computed<Row[]>(() => {
  const values: Row[] = own.value
    .filter((e) => !e.orphaned && !isButton(e))
    .map((e) => ({ key: e.point ?? e.entity_id, entity: e }));
  const known = new Set(values.map((r) => r.key));
  const extra: Row[] = available.value.filter((key) => !known.has(key)).map((key) => ({ key, entity: null }));
  const all = [...values, ...extra];
  const shown = props.selection.flatMap((key) => all.filter((r) => r.key === key));
  return [...shown, ...all.filter((r) => !props.selection.includes(r.key))];
});
const shownCount = computed(() => rows.value.filter((r) => props.selection.includes(r.key)).length);
const displayFull = computed(() => props.selection.length >= MAX_DISPLAY);
const hasDisplay = computed(() => !!props.device.display && available.value.length > 0);

function profileName(row: Row): string {
  if (row.key === SUM) return t("devices.edit.display.sum");
  return row.entity?.point ? profileText(own.value, row.entity.point) : row.key;
}
function shownName(row: Row): string {
  return (row.entity && props.names[row.entity.entity_id]) || profileName(row);
}
function roleText(role: string): string {
  const text = t(`wizard.role.${role}`);
  return text === `wizard.role.${role}` ? role : text;
}
function rolesFor(row: Row): string[] {
  return rolesForEntity(row.entity ?? { unit: null, measurement_class: null }, props.roles[row.key]);
}

function setName(entityId: string, value: string): void {
  emit("update:names", { ...props.names, [entityId]: value });
}
function setRole(point: string, event: Event): void {
  emit("update:roles", { ...props.roles, [point]: fieldValue(event) });
}
/** A new choice of the user; it replaces a reset not yet saved. */
function choose(selection: string[]): void {
  emit("update:selection", selection);
  if (props.reset) emit("update:reset", false);
}
function toggle(key: string, on: boolean): void {
  if (on && !props.selection.includes(key) && !displayFull.value) choose([...props.selection, key]);
  if (!on) choose(props.selection.filter((x) => x !== key));
}
/** Back to the default of the display: shown at once, dropped from the configuration on saving. */
function resetDisplay(): void {
  emit("update:selection", [...(props.device.display?.default ?? props.selection)]);
  emit("update:reset", true);
}
const canReset = computed(() => props.device.display?.source === "config" && !props.reset);
function move(key: string, by: -1 | 1): void {
  const list = [...props.selection];
  const at = list.indexOf(key);
  const to = at + by;
  if (at < 0 || to < 0 || to >= list.length) return;
  const [first, second] = [list[at], list[to]];
  if (first === undefined || second === undefined) return;
  list[at] = second;
  list[to] = first;
  choose(list);
}
</script>

<template>
  <div class="values" data-test="values-table">
    <p class="help">{{ t("devices.edit.values.help", { max: NAME_MAX }) }}</p>
    <p v-if="displayFull" class="help" data-test="display-max">{{ t("devices.edit.display.max", { max: MAX_DISPLAY }) }}</p>
    <div v-if="hasDisplay && (canReset || reset)" class="reset-bar">
      <button v-if="canReset" class="btn small" type="button" data-test="display-reset" @click="resetDisplay">
        {{ t("devices.edit.display.reset") }}
      </button>
      <span v-if="canReset" class="dim">{{ t("devices.edit.display.reset.help") }}</span>
      <output v-else class="note" data-test="display-reset-note">{{ t("devices.edit.display.reset.note") }}</output>
    </div>
    <table>
      <thead>
        <tr>
          <th v-if="hasDisplay" scope="col" class="shown">{{ t("devices.edit.values.col.shown") }}</th>
          <th scope="col">{{ t("devices.edit.values.col.name") }}</th>
          <th v-if="rolePoints.length > 0" scope="col">{{ t("devices.edit.values.col.role") }}</th>
        </tr>
      </thead>
      <tbody>
        <template v-for="(row, index) in rows" :key="row.key">
          <tr v-if="hasDisplay && index === 0 && shownCount > 0" class="group">
            <th :colspan="3" scope="rowgroup" data-test="display-group-shown">{{ t("devices.edit.display.group.shown") }}</th>
          </tr>
          <tr v-if="hasDisplay && index === shownCount" class="group">
            <th :colspan="3" scope="rowgroup" data-test="display-group-more">{{ t("devices.edit.display.group.more") }}</th>
          </tr>
          <tr :data-test="`value-row-${row.key}`">
            <td v-if="hasDisplay" class="shown" :data-label="available.includes(row.key) ? t('devices.edit.values.col.shown') : undefined">
              <span v-if="available.includes(row.key)" class="line">
                <input
                  type="checkbox"
                  :checked="selection.includes(row.key)"
                  :disabled="!selection.includes(row.key) && displayFull"
                  :aria-label="t('devices.edit.values.show', { name: shownName(row) })"
                  :data-test="`display-check-${row.key}`"
                  @change="toggle(row.key, checkedOf($event))"
                />
                <template v-if="selection.includes(row.key)">
                  <button
                    class="btn arrow"
                    type="button"
                    :disabled="selection.indexOf(row.key) === 0"
                    :aria-label="t('devices.edit.display.up', { name: shownName(row) })"
                    :data-test="`display-up-${row.key}`"
                    @click="move(row.key, -1)"
                  >
                    <span aria-hidden="true">↑</span>
                  </button>
                  <button
                    class="btn arrow"
                    type="button"
                    :disabled="selection.indexOf(row.key) === selection.length - 1"
                    :aria-label="t('devices.edit.display.down', { name: shownName(row) })"
                    :data-test="`display-down-${row.key}`"
                    @click="move(row.key, 1)"
                  >
                    <span aria-hidden="true">↓</span>
                  </button>
                </template>
              </span>
            </td>
            <td class="name" :data-label="t('devices.edit.values.col.name')">
              <template v-if="row.entity">
                <span class="field-row">
                  <input
                    :value="names[row.entity.entity_id] ?? ''"
                    :placeholder="profileName(row)"
                    :maxlength="NAME_MAX"
                    autocomplete="off"
                    :aria-label="t('devices.edit.values.name.for', { name: profileName(row) })"
                    :data-test="`edit-name-${row.entity.entity_id}`"
                    @input="setName(row.entity.entity_id, fieldValue($event))"
                  />
                  <button
                    v-if="names[row.entity.entity_id]"
                    class="btn arrow"
                    type="button"
                    :aria-label="t('devices.edit.names.reset.for', { name: profileName(row) })"
                    :title="t('devices.edit.names.reset.for', { name: profileName(row) })"
                    :data-test="`reset-name-${row.entity.entity_id}`"
                    @click="setName(row.entity.entity_id, '')"
                  >
                    <span aria-hidden="true">×</span>
                  </button>
                </span>
                <span v-if="names[row.entity.entity_id]" class="instead">{{ t("devices.edit.values.instead", { name: profileName(row) }) }}</span>
              </template>
              <span v-else class="line">{{ profileName(row) }}</span>
            </td>
            <td v-if="rolePoints.length > 0" class="role" :data-label="row.entity ? t('devices.edit.values.col.role') : undefined">
              <select
                v-if="rolePoints.includes(row.key)"
                :value="roles[row.key]"
                :aria-label="t('devices.edit.values.role.for', { name: shownName(row) })"
                :data-test="`edit-role-${row.key}`"
                @change="setRole(row.key, $event)"
              >
                <option v-for="role in rolesFor(row)" :key="role" :value="role">{{ roleText(role) }}</option>
              </select>
              <span v-else-if="row.entity" class="line dim role-none" :data-test="`role-none-${row.key}`">{{ t("devices.edit.values.role.none") }}</span>
              <span v-else class="line dim no-role" aria-hidden="true">—</span>
            </td>
          </tr>
        </template>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
table {
  width: 100%;
  border-collapse: collapse;
  margin: 8px 0 10px;
}
th,
td {
  text-align: left;
  vertical-align: middle;
  padding: 5px 6px;
}
/* a row keeps checkbox, name field and role on one line; "instead of …" goes below the field only */
tbody tr:not(.group) td {
  vertical-align: top;
}
.line {
  display: flex;
  align-items: center;
  min-height: var(--control-height);
}
.values {
  --control-height: 2.6rem;
}
/* "Reset display" above the table, where the shown values begin */
.reset-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 12px;
  margin: 10px 0 0;
  font-size: 0.85rem;
}
.reset-bar .note {
  margin-bottom: 0;
}
td.name input,
td.role select {
  height: var(--control-height);
}
thead th {
  font-size: 12px;
  font-weight: 600;
  color: var(--fg-dim);
  border-bottom: 1px solid var(--line);
}
.group th {
  padding-top: 12px;
  border-bottom: 1px solid var(--line);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--fg-dim);
}
td.shown {
  white-space: nowrap;
  width: 1%;
}
td.shown input[type="checkbox"] {
  width: 1.1rem;
  height: 1.1rem;
  margin: 0 6px 0 4px;
  vertical-align: middle;
}
td.name input {
  width: 100%;
  min-width: 10rem;
}
td.role select {
  width: 100%;
  min-width: 9rem;
}
.field-row {
  display: flex;
  gap: 6px;
  align-items: center;
}
.instead {
  display: block;
  margin-top: 2px;
  font-size: 12px;
  color: var(--fg-dim);
}
.dim {
  color: var(--fg-dim);
}
/* why a value has no role, in the place of the choice */
.role-none {
  font-size: 13px;
}
.btn {
  font-size: 13px;
  padding: 3px 10px;
}
.btn.arrow {
  min-width: 2.25rem;
  min-height: 2rem;
  padding: 0;
}
/* small screens: every value becomes a block, each cell with its heading */
@media (max-width: 640px) {
  thead {
    display: none;
  }
  table,
  tbody,
  tr,
  td,
  th {
    display: block;
    width: 100%;
  }
  tr:not(.group) {
    padding: 8px 0;
    border-bottom: 1px solid var(--line);
  }
  td {
    padding: 3px 0;
  }
  td.shown {
    width: 100%;
  }
  .no-role {
    display: none;
  }
  td[data-label]::before {
    content: attr(data-label);
    display: block;
    font-size: 11px;
    color: var(--fg-dim);
  }
}
</style>

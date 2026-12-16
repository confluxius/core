<script setup lang="ts">
import { fieldValue } from "../eventTarget";
import { computed } from "vue";
import { useDevices } from "../stores/devices";
import { t } from "../text";
import { pointText } from "./pointText";
import { rolesForUnit } from "./roles";

/** The roles of the values of a device in the energy balance; the owner keeps and saves them. */
const props = defineProps<{
  deviceUid: string;
  points: string[];
  roles: Record<string, string>;
  /** The roles as saved. */
  initial: Record<string, string>;
}>();
const emit = defineEmits<{ "update:roles": [roles: Record<string, string>] }>();

const devices = useDevices();

function roleText(role: string): string {
  const text = t(`wizard.role.${role}`);
  return text === `wizard.role.${role}` ? role : text;
}
/** The roles are an advanced setting: open only where a role is set already. */
const hasRole = computed(() => props.points.some((p) => (props.initial[p] ?? "none") !== "none"));
function rolesFor(point: string): string[] {
  const unit = devices.entitiesOf(props.deviceUid).find((e) => e.point === point)?.unit;
  return rolesForUnit(unit, props.roles[point]);
}
function nameOf(point: string): string {
  return pointText(devices.entitiesOf(props.deviceUid), point);
}
function setRole(point: string, event: Event): void {
  emit("update:roles", { ...props.roles, [point]: fieldValue(event) });
}
</script>

<template>
  <details v-if="points.length > 0" class="roles" :open="hasRole" data-test="roles">
    <summary>{{ t("devices.edit.roles") }}</summary>
    <p class="help">{{ t("devices.edit.roles.help") }}</p>
    <div v-for="point in points" :key="point" class="field">
      <label :for="`role-${deviceUid}-${point}`">{{ nameOf(point) }}</label>
      <select :id="`role-${deviceUid}-${point}`" :value="roles[point]" :data-test="`edit-role-${point}`" @change="setRole(point, $event)">
        <option v-for="role in rolesFor(point)" :key="role" :value="role">{{ roleText(role) }}</option>
      </select>
    </div>
  </details>
</template>

<style scoped>
.field {
  margin-top: 10px;
}
</style>

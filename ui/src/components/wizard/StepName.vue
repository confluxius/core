<script setup lang="ts">
import { fieldValue } from "../../eventTarget";
import { computed } from "vue";
import { useWizard } from "../../stores/wizard";
import { rolesForUnit } from "../roles";
import { t } from "../../text";

const wizard = useWizard();

const points = computed(() => Object.keys(wizard.roles));
/** The roles to choose from: those that fit the unit of the value, and whatever the point has. */
function rolesFor(point: string): string[] {
  const unit = wizard.testResult?.entities.find((e) => e.point === point)?.unit;
  return rolesForUnit(unit, wizard.roles[point]);
}

/** The name of a value: the one the test told (from the profile, in the language of the user), else the
 * name of the wizard's own list, else the point itself. */
function pointText(point: string): string {
  const told = wizard.testResult?.entities.find((e) => e.point === point)?.name_text;
  if (told) return told;
  const text = t(`wizard.point.${point}`);
  return text === `wizard.point.${point}` ? point : text;
}

function roleText(role: string): string {
  const text = t(`wizard.role.${role}`);
  return text === `wizard.role.${role}` ? role : text;
}

function setRole(point: string, event: Event): void {
  wizard.roles = { ...wizard.roles, [point]: fieldValue(event) };
}
</script>

<template>
  <div>
    <h2>{{ t("wizard.name.title") }}</h2>
    <div class="field">
      <label for="wizard-name">{{ t("wizard.name.label") }}</label>
      <input id="wizard-name" v-model="wizard.name" maxlength="80" autocomplete="off" />
      <span class="help">{{ t("wizard.name.help") }}</span>
    </div>
    <template v-if="points.length > 0">
      <h3>{{ t("wizard.roles.title") }}</h3>
      <p class="help">{{ t("wizard.roles.help") }}</p>
      <div v-for="point in points" :key="point" class="field role">
        <label :for="`role-${point}`">{{ pointText(point) }}</label>
        <select :id="`role-${point}`" :value="wizard.roles[point]" :data-test="`role-${point}`" @change="setRole(point, $event)">
          <option v-for="role in rolesFor(point)" :key="role" :value="role">{{ roleText(role) }}</option>
        </select>
      </div>
    </template>
  </div>
</template>

<style scoped>
.role {
  margin-top: 12px;
}
h3 {
  margin: 22px 0 4px;
  font-size: 15px;
}
</style>

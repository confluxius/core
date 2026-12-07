<script setup lang="ts">
import { RouterLink } from "vue-router";
import type { Choice, ExportTarget } from "../../api/types";
import { useDevices } from "../../stores/devices";
import { storedChoice } from "../../stores/exportSelection";
import { t } from "../../text";
import ChoiceRow from "./ChoiceRow.vue";

/** Where the data of one device goes, one row per target. The owner saves the picks. */
// bare: whoever shows it has already said what it is
const props = defineProps<{ deviceUid: string; targets: ExportTarget[]; bare?: boolean }>();
const picks = defineModel<Record<string, Choice>>("picks", { required: true });
const devices = useDevices();

const stored = (target: ExportTarget) => storedChoice(target.selection, props.deviceUid);
</script>

<template>
  <component :is="bare ? 'section' : 'fieldset'" class="send-to group" data-test="send-to">
    <legend v-if="!bare">{{ t("exports.sendto") }}</legend>
    <p v-if="targets.length === 0" class="help">
      {{ t("exports.sendto.none") }} <RouterLink to="/exporte">{{ t("exports.sendto.link") }}</RouterLink>
    </p>
    <ul v-else>
      <li v-for="target in targets" :key="target.id">
        <ChoiceRow
          v-if="target.editable"
          :id="target.id"
          :label="target.title || target.id"
          :own="devices.entitiesOf(deviceUid)"
          :model-value="picks[target.id] ?? stored(target)"
          :before="stored(target)"
          @update:model-value="picks = { ...picks, [target.id]: $event }"
        />
        <template v-else>
          <b>{{ target.title || target.id }}</b>
          <span class="help">{{ t("exports.from_yaml") }}</span>
          <span v-if="target.file_filter" class="help">{{ t("exports.file_filter") }}</span>
        </template>
      </li>
    </ul>
  </component>
</template>

<style scoped>
.send-to {
  margin-top: 14px;
}
ul {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 10px;
}
li > .help {
  display: block;
}
</style>

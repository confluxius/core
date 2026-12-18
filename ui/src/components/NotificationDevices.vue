<script setup lang="ts">
import { computed } from "vue";
import { RouterLink } from "vue-router";
import type { NotificationDevice, NotificationsDoc } from "../api/types";
import { nightOf, type NotificationDraft } from "../stores/notificationDraft";
import { t } from "../text";

/** The devices that can be watched, each with its tick and the question about the night. */
const props = defineProps<{ doc: NotificationsDoc; disabled: boolean }>();
const draft = defineModel<NotificationDraft>({ required: true });

const unwatched = computed(() => props.doc.devices.filter((d) => !draft.value.devices.includes(d.id)).length);
const isAsked = (device: NotificationDevice): boolean => device.night.asked && draft.value.devices.includes(device.id);

function nightText(device: NotificationDevice): string {
  return t("notifications.night_yaml", {
    answer: t(device.night.answer ? "notifications.night_yes" : "notifications.night_no"),
  });
}
</script>

<template>
  <fieldset data-test="devices">
    <legend>{{ t("notifications.devices") }}</legend>
    <p v-if="!doc.devices.length" class="help" data-test="devices-empty">{{ t("notifications.devices_empty") }}</p>
    <ul class="devices">
      <li v-for="device in doc.devices" :key="device.id">
        <label class="check">
          <input
            v-model="draft.devices"
            type="checkbox"
            :value="device.id"
            :disabled="disabled"
            :data-test="`watch-${device.id}`"
          />
          {{ device.name }}
        </label>
        <p v-if="device.limited" class="help" :data-test="`limited-${device.id}`">{{ t("notifications.limited") }}</p>
        <template v-if="isAsked(device)">
          <p v-if="!device.night.editable" class="help" :data-test="`night-yaml-${device.id}`">{{ nightText(device) }}</p>
          <div v-else class="night" role="radiogroup" :aria-label="`${device.name}: ${t('notifications.night')}`" :data-test="`night-${device.id}`">
            <span>{{ t("notifications.night") }}</span>
            <label v-for="answer in [true, false]" :key="String(answer)" class="check">
              <input
                type="radio"
                :name="`night-${device.id}`"
                :checked="nightOf(device, draft) === answer"
                :disabled="disabled"
                :data-test="`night-${answer ? 'yes' : 'no'}-${device.id}`"
                @change="draft.night[device.id] = answer"
              />
              {{ t(answer ? "notifications.night_yes" : "notifications.night_no") }}
            </label>
            <p v-if="nightOf(device, draft) === null" class="err" :data-test="`night-missing-${device.id}`">
              {{ t("notifications.night_missing") }}
            </p>
            <p v-else-if="nightOf(device, draft) && !doc.location_set" class="err" :data-test="`night-location-${device.id}`">
              {{ t("notifications.night_location") }}
              <RouterLink to="/stammdaten">{{ t("notifications.to_master") }}</RouterLink>
            </p>
          </div>
        </template>
      </li>
    </ul>
    <p v-if="unwatched" class="help" data-test="unwatched">
      {{ unwatched === 1 ? t("notifications.unwatched_one") : t("notifications.unwatched_many", { count: unwatched }) }}
    </p>
  </fieldset>
</template>

<style scoped>
.devices {
  list-style: none;
  margin: 0;
  padding: 0;
}
.devices li {
  padding: 8px 0;
}
.devices li + li {
  border-top: 1px solid var(--line);
}
.devices p {
  margin: 4px 0 0;
}
.check {
  display: flex;
  align-items: center;
  gap: 8px;
  overflow-wrap: anywhere;
}
.check input {
  width: auto;
  flex: none;
}
.night {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 16px;
  margin: 6px 0 0 24px;
  font-size: 13.5px;
}
.night p {
  flex-basis: 100%;
}
</style>

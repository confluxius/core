<script setup lang="ts">
import { computed } from "vue";
import type { Delivery } from "../../api/types";
import { backlogOf, deliveryState } from "../../stores/exportDelivery";
import { language, t } from "../../text";

/** How a target that sends from the history is doing. One that does not run says nothing
 * about now; what is stored about it stays. */
const props = defineProps<{ delivery: Delivery; running: boolean }>();

const state = computed(() => deliveryState(props.delivery.state));
const speaks = computed(() => props.running && props.delivery.state !== null);
const help = computed(() =>
  speaks.value && state.value !== "ok" ? t(`exports.delivery.help.${state.value}`) : "",
);
const cause = computed(() => (help.value && props.delivery.cause ? props.delivery.cause : ""));
const backlog = computed(() => {
  const found = speaks.value ? backlogOf(props.delivery) : null;
  return found ? t(found.key, found.params) : "";
});
// date and time: both can be days old
const when = (iso: string) =>
  new Date(iso).toLocaleString(language.value, { dateStyle: "medium", timeStyle: "short" });
const gap = computed(() =>
  props.delivery.gap
    ? t("exports.delivery.gap", { from: when(props.delivery.gap[0]), to: when(props.delivery.gap[1]) })
    : "",
);
const more = computed(() => props.delivery.never_recorded_total - props.delivery.never_recorded.length);
</script>

<template>
  <div class="delivery">
    <p v-if="help" class="help" data-test="delivery-help">
      {{ help }}
      <span v-if="cause" class="data">{{ t("exports.delivery.cause", { cause }) }}</span>
    </p>
    <dl v-if="speaks" class="facts">
      <div data-test="delivery-last">
        <dt>{{ t("exports.delivery.last") }}</dt>
        {{ " " }}
        <dd>{{ delivery.last_success ? when(delivery.last_success) : t("exports.delivery.last.none") }}</dd>
      </div>
      <div v-if="backlog" data-test="delivery-backlog">
        <dt>{{ t("exports.delivery.backlog") }}</dt>
        {{ " " }}
        <dd>{{ backlog }}</dd>
      </div>
    </dl>
    <p v-if="gap" class="note" data-test="delivery-gap">{{ gap }}</p>
    <div v-if="delivery.never_recorded_total > 0" class="note" data-test="delivery-never">
      <p>{{ t("exports.delivery.never") }}</p>
      <ul>
        <li v-for="item in delivery.never_recorded" :key="item.uid">{{ item.name }}</li>
      </ul>
      <p v-if="more > 0">{{ t("exports.delivery.never.more", { count: more }) }}</p>
    </div>
    <p class="help" data-test="delivery-recorded-only">{{ t("exports.delivery.recorded_only") }}</p>
  </div>
</template>

<style scoped>
.facts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 22px;
  margin: 0 0 10px;
}
.facts div {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  align-items: baseline;
}
.facts dt {
  color: var(--fg-dim);
  font-weight: 400;
}
.facts dd {
  margin: 0;
}
.note p {
  margin: 0;
}
.note ul {
  margin: 4px 0;
  overflow-wrap: anywhere;
}
</style>

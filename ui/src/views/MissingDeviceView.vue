<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from "vue";
import { useRouter } from "vue-router";
import StepCapture from "../components/missing/StepCapture.vue";
import StepDevice from "../components/missing/StepDevice.vue";
import StepLink from "../components/missing/StepLink.vue";
import StepPreview from "../components/missing/StepPreview.vue";
import SaveActions from "../components/missing/SaveActions.vue";
import StepSave from "../components/missing/StepSave.vue";
import WizardFrame from "../components/WizardFrame.vue";
import { useSubmission } from "../stores/submission";
import { t, translateError } from "../text";

const store = useSubmission();
const router = useRouter();

onMounted(async () => {
  store.reset();
  await store.loadPorts();
});
// leaving the page gives the captures up and forgets a typed password
onBeforeUnmount(() => store.reset());

const capturing = computed(() => store.key === "capture" || store.key === "again");

const labels = computed(() => store.steps.map((s) => t(`missing.step.${s}`)));

const canNext = computed(() => {
  switch (store.key) {
    case "device":
      return store.facts.manufacturer.trim() !== "" && store.facts.model.trim() !== "";
    case "link":
      return store.connection !== "" && !store.linkProblem && !(store.connection === "http" && store.urlProblem);
    case "capture":
      return store.taken > 0;
    case "preview":
      return store.textReady;
    default:
      return true;
  }
});

/** Cancel and "done" both give the draft up and go back to the devices. */
function leave(): void {
  store.reset();
  void router.push({ name: "devices" });
}
</script>

<template>
  <div class="missing-device">
    <h1>{{ t("missing.title") }}</h1>
    <p class="lead">{{ t("missing.lead") }}</p>
    <WizardFrame
      :steps="store.steps"
      :labels="labels"
      :current="store.step"
      :busy="store.busy"
      :can-next="canNext"
      @back="store.back()"
      @next="store.next()"
      @cancel="leave"
    >
      <StepDevice v-if="store.key === 'device'" />
      <StepLink v-else-if="store.key === 'link'" />
      <StepCapture v-else-if="store.key === 'capture'" key="capture" />
      <StepCapture v-else-if="store.key === 'again'" key="again" again />
      <StepPreview v-else-if="store.key === 'preview'" />
      <StepSave v-else-if="store.key === 'save'" />
      <p v-if="store.error" class="note bad" role="alert" data-test="missing-error">
        {{ translateError({ code: store.error.code, params: store.error.params, message: store.error.message }) }}
      </p>
      <template #action>
        <button
          v-if="capturing"
          class="btn"
          :class="{ primary: !store.taken }"
          type="button"
          :disabled="store.busy || store.problem !== ''"
          data-test="capture"
          @click="store.capture()"
        >
          {{ t("missing.capture.button") }}
        </button>
        <SaveActions v-else-if="store.key === 'save'" />
      </template>
      <template #final>
        <button v-if="store.key === 'save'" class="btn" type="button" data-test="done" @click="leave">
          {{ t("missing.save.done") }}
        </button>
      </template>
    </WizardFrame>
  </div>
</template>

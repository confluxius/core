<script setup lang="ts">
import { onBeforeUnmount, ref } from "vue";
import { ApiError } from "../api/client";
import { useHealth } from "../stores/health";
import { useSession } from "../stores/session";
import { t } from "../text";
import BusySpinner from "./BusySpinner.vue";

/** `bar`: the one in the bar of the application. While that shows, the buttons of the pages
 * stay away. */
const props = defineProps<{ bar?: boolean }>();
const session = useSession();
const health = useHealth();
const restarting = ref(false);
const sending = ref(false);
const failure = ref<string | null>(null);
/** Two minutes: then the page stops waiting and says so. */
const GIVE_UP = 60;
let timer: ReturnType<typeof setInterval> | null = null;

function waitForPlatform(): void {
  let down = false;
  let ticks = 0;
  timer = setInterval(async () => {
    ticks += 1;
    if (ticks > GIVE_UP) {
      if (timer) clearInterval(timer);
      restarting.value = false;
      if (props.bar) health.restarting = false;
      failure.value = t("restart.slow");
      return;
    }
    try {
      await session.api.get("/api/v1/ui/start");
      // the platform answers again after it was away (or after a generous wait): load the new state
      if (down || ticks > 10) globalThis.location.reload();
    } catch {
      down = true;
    }
  }, 2000);
}

async function restart(): Promise<void> {
  if (sending.value) return;
  sending.value = true;
  failure.value = null;
  try {
    await session.api.send("POST", "/api/v1/system/restart");
    restarting.value = true;
    if (props.bar) health.restarting = true;
    waitForPlatform();
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
    failure.value = error.message;
  } finally {
    sending.value = false;
  }
}

onBeforeUnmount(() => {
  if (timer) clearInterval(timer);
  if (props.bar) health.restarting = false;
});
</script>

<template>
  <div v-if="bar || restarting || !health.restartRequired" class="restart">
    <p v-if="restarting" role="status" data-test="restarting">
      <BusySpinner small /> {{ t("restart.running") }}
    </p>
    <template v-else-if="session.start?.restart_available">
      <button class="btn" :class="{ primary: bar }" type="button" :disabled="sending" data-test="restart-button" @click="restart">{{ t("restart.button") }}</button>
      <p v-if="failure" class="note bad" role="alert">{{ failure }}</p>
    </template>
    <p v-else class="help" data-test="restart-hint">{{ t("restart.hint") }}</p>
  </div>
</template>

<style scoped>
.restart {
  margin-top: 8px;
}
</style>

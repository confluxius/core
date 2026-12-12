<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter, type RouteLocationNormalized } from "vue-router";
import BusySpinner from "../components/BusySpinner.vue";
import ConfirmDialog from "../components/ConfirmDialog.vue";
import HeardTopics from "../components/mqtt/HeardTopics.vue";
import MqttValueRow from "../components/mqtt/MqttValueRow.vue";
import RestartButton from "../components/RestartButton.vue";
import { useDevices } from "../stores/devices";
import { MAX_VALUES, useMqttDevice } from "../stores/mqttDevice";
import { useSession } from "../stores/session";
import { t } from "../text";

const editor = useMqttDevice();
const devices = useDevices();
const session = useSession();
const route = useRoute();
const router = useRouter();

const isEditor = (to: RouteLocationNormalized) => to.name === "mqtt-new" || to.name === "mqtt-edit";
/** The device a route of this page names; null: a new one. */
const targetOf = (to: RouteLocationNormalized) => (to.name === "mqtt-edit" ? String(to.params.instance) : null);

/** The open question of the page: removing a value, or leaving with unsaved changes. */
interface Question {
  kind: "remove" | "leave";
  text: string;
  yes: () => void;
}
const ask = ref<Question | null>(null);
// the way out the person agreed to: the guard lets it pass once
let agreed: string | null = null;
function answer(): void {
  const question = ask.value;
  ask.value = null;
  question?.yes();
}
function askLeave(text: string, to: RouteLocationNormalized): false {
  ask.value = {
    kind: "leave",
    text,
    yes: () => {
      agreed = to.fullPath;
      void router.push(to.fullPath);
    },
  };
  return false;
}

const removeGuard = router.beforeEach((to, from) => {
  if (!isEditor(from) || !session.token || !editor.dirty) return true;
  if (isEditor(to) && targetOf(to) === editor.instance) return true;
  if (agreed === to.fullPath) {
    agreed = null;
    return true;
  }
  return askLeave(t("mqtt.editor.leave"), to);
});
function holdUnload(event: BeforeUnloadEvent): void {
  if (!editor.dirty || !session.token) return;
  event.preventDefault();
  event.returnValue = "";
}

onMounted(() => {
  window.addEventListener("beforeunload", holdUnload);
  devices.start();
  void editor.load(targetOf(route));
});
onBeforeUnmount(() => {
  window.removeEventListener("beforeunload", holdUnload);
  removeGuard();
  devices.stop();
  editor.discard();
});
watch(
  () => route.fullPath,
  () => {
    if (isEditor(route) && targetOf(route) !== editor.instance) void editor.load(targetOf(route));
  },
);

/** Why a value has none, as the running device says. */
const problems = computed(() => {
  const device = devices.groups.flatMap((g) => g.devices).find((d) => d.instance === editor.instance);
  return Object.fromEntries((device?.problems ?? []).map((p) => [p.point, p.message]));
});

function removeValue(key: string): void {
  const value = editor.values.find((v) => v.key === key);
  if (!value) return;
  if (editor.isNew) {
    editor.remove(key);
    return;
  }
  ask.value = {
    kind: "remove",
    text: t("mqtt.editor.remove", { name: value.name || value.topic }),
    yes: () => editor.remove(key),
  };
}

async function save(): Promise<void> {
  const added = await editor.save();
  if (added) await router.push({ name: "devices", query: { added: added.id, state: added.state } });
}

const testText = computed(() => {
  const found = editor.tested;
  if (!found) return "";
  return found.ok ? t("mqtt.editor.test.ok") : t(`exports.test.problem.${found.problem}`);
});
const cannotAsk = computed(() => editor.busy !== "" || (editor.isNew && !editor.brokerTyped));
</script>

<template>
  <div class="mqtt-editor">
    <p><RouterLink :to="{ name: 'devices' }">{{ t("mqtt.editor.back") }}</RouterLink></p>
    <h1>{{ t(editor.isNew ? "mqtt.editor.title.new" : "mqtt.editor.title.edit") }}</h1>

    <div v-if="editor.status !== 'ready'" data-test="mqtt-status" role="status">
      <p v-if="editor.status === 'loading'"><BusySpinner small /> {{ t("mqtt.editor.loading") }}</p>
      <p v-else-if="editor.status === 'foreign'" class="note">{{ t("mqtt.editor.foreign") }}</p>
      <p v-for="line in editor.failure" :key="line" class="note bad">{{ line }}</p>
    </div>

    <form v-else @submit.prevent="save">
      <p class="lead">{{ t(editor.isNew ? "mqtt.editor.lead" : "mqtt.editor.lead.edit", { name: editor.title }) }}</p>

      <fieldset v-if="editor.isNew" class="group">
        <legend>{{ t("mqtt.editor.group.broker") }}</legend>
        <label class="field">
          <span>{{ t("mqtt.editor.name") }}</span>
          <input v-model="editor.title" maxlength="80" autocomplete="off" data-test="mqtt-title" />
        </label>
        <label class="field">
          <span>{{ t("mqtt.editor.host") }}</span>
          <input v-model="editor.host" maxlength="300" autocomplete="off" data-test="mqtt-host" />
        </label>
        <label class="field">
          <span>{{ t("mqtt.editor.port") }}</span>
          <input v-model="editor.port" inputmode="numeric" placeholder="1883" data-test="mqtt-port" />
        </label>
        <label class="field">
          <span>{{ t("mqtt.editor.username") }}</span>
          <input v-model="editor.username" maxlength="300" autocomplete="off" data-test="mqtt-username" />
        </label>
        <label class="field">
          <span>{{ t("mqtt.editor.password") }}</span>
          <input v-model="editor.password" type="password" maxlength="300" autocomplete="new-password" data-test="mqtt-password" />
        </label>
        <div class="buttons">
          <button class="btn" type="button" :disabled="cannotAsk" data-test="mqtt-test" @click="editor.test()">
            <BusySpinner v-if="editor.busy === 'test'" small />
            {{ t("mqtt.editor.test") }}
          </button>
        </div>
        <p v-if="testText" class="note" :class="{ bad: !editor.tested?.ok }" role="status" data-test="mqtt-test-result">{{ testText }}</p>
        <div v-if="editor.failure.length && editor.failedAt === 'test'" class="note bad" role="alert" data-test="mqtt-failure">
          <p v-for="line in editor.failure" :key="line">{{ line }}</p>
        </div>
      </fieldset>

      <fieldset class="group">
        <legend>{{ t("mqtt.editor.group.listen") }}</legend>
        <p class="help">{{ t("mqtt.editor.listen.help") }}</p>
        <label class="field">
          <span>{{ t("mqtt.editor.filter") }}</span>
          <input v-model="editor.filter" class="data" maxlength="256" autocomplete="off" data-test="mqtt-filter" @keydown.enter.prevent="editor.listen()" />
        </label>
        <div class="buttons">
          <button class="btn" type="button" :disabled="cannotAsk" data-test="mqtt-listen" @click="editor.listen()">
            <BusySpinner v-if="editor.busy === 'listen'" small />
            {{ t("mqtt.editor.listen") }}
          </button>
        </div>
        <p v-if="editor.busy === 'listen'" class="help" role="status">{{ t("mqtt.editor.listening") }}</p>
        <div v-if="editor.failure.length && editor.failedAt === 'listen'" class="note bad" role="alert" data-test="mqtt-failure">
          <p v-for="line in editor.failure" :key="line">{{ line }}</p>
        </div>
        <template v-if="editor.heard">
          <p v-if="editor.heard.problem" class="note bad" role="alert">{{ t(`exports.test.problem.${editor.heard.problem}`) }}</p>
          <p v-else-if="!editor.heard.topics.length" class="note" data-test="mqtt-nothing">{{ t("mqtt.editor.nothing") }}</p>
          <p v-if="editor.heard.truncated" class="note" data-test="mqtt-truncated">{{ t("mqtt.editor.truncated") }}</p>
          <HeardTopics :topics="editor.heard.topics" />
        </template>
      </fieldset>

      <fieldset class="group">
        <legend>{{ t("mqtt.editor.group.values") }}</legend>
        <p class="help">{{ t("mqtt.editor.rules.help") }}</p>
        <MqttValueRow
          v-for="value in editor.values"
          :key="value.key"
          :value="value"
          :units="editor.units"
          :show-gaps="editor.showGaps"
          :locked="editor.locked(value.key)"
          :problem="problems[value.key]"
          @update="editor.update($event)"
          @remove="removeValue(value.key)"
        />
        <ConfirmDialog
          v-if="ask?.kind === 'remove'"
          :text="ask.text"
          :confirm-label="t('confirm.remove')"
          danger
          @confirm="answer"
          @cancel="ask = null"
        />
        <div class="buttons">
          <button class="btn" type="button" :disabled="editor.values.length >= MAX_VALUES" data-test="mqtt-add" @click="editor.add()">
            {{ t("mqtt.editor.add") }}
          </button>
        </div>
      </fieldset>

      <div v-if="editor.failure.length && editor.failedAt === 'save'" class="note bad" role="alert" data-test="mqtt-failure">
        <p v-for="line in editor.failure" :key="line">{{ line }}</p>
        <button v-if="editor.changedElsewhere" class="btn" type="button" data-test="mqtt-reload" @click="editor.load(editor.instance)">
          {{ t("mqtt.editor.reload") }}
        </button>
      </div>
      <p v-if="editor.saved" class="note" role="status" data-test="mqtt-saved">{{ t("mqtt.editor.saved") }}</p>
      <div v-if="editor.restartNeeded" class="note" role="status">
        <p>{{ t("devices.restart_needed") }}</p>
        <RestartButton />
      </div>
      <ConfirmDialog
        v-if="ask?.kind === 'leave'"
        :text="ask.text"
        :confirm-label="t('confirm.leave')"
        @confirm="answer"
        @cancel="ask = null"
      />
      <div class="buttons">
        <button class="btn primary" type="button" :disabled="editor.busy !== '' || editor.changedElsewhere" data-test="mqtt-save" @click="save">
          <BusySpinner v-if="editor.busy === 'save'" small />
          {{ t("mqtt.editor.save") }}
        </button>
      </div>
    </form>
  </div>
</template>

<style scoped>
.mqtt-editor {
  max-width: 56rem;
}
form {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.note {
  margin: 0;
}
</style>

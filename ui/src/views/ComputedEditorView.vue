<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter, type RouteLocationNormalized } from "vue-router";
import ConfirmDialog from "../components/ConfirmDialog.vue";
import ComputedEditor from "../components/computed/ComputedEditor.vue";
import { useComputedEditor } from "../stores/computedEditor";
import { useDevices } from "../stores/devices";
import { useSession } from "../stores/session";
import { t } from "../text";

const editor = useComputedEditor();
const devices = useDevices();
const session = useSession();
const route = useRoute();
const router = useRouter();

const isEditor = (to: RouteLocationNormalized) => to.name === "computed-new" || to.name === "computed-edit";
/** The device a route of this page names; null: a new one. */
const targetOf = (to: RouteLocationNormalized) =>
  to.name === "computed-edit" ? String(to.params.instance) : null;
const shown = (to: RouteLocationNormalized) =>
  targetOf(to) === null ? editor.isNew : targetOf(to) === editor.instance;

/** The open question of the page: removing a value, or leaving with unsaved changes. */
interface Question {
  kind: "leave";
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

// A guard of the router and not of the route record: it also sees the way to another device,
// which keeps this page. Without a session nothing is asked, the draft is kept.
const removeGuard = router.beforeEach((to, from) => {
  if (!isEditor(from) || !session.token || !editor.dirty) return true;
  if (isEditor(to) && shown(to)) return true;
  if (agreed === to.fullPath) {
    agreed = null;
    return true;
  }
  return askLeave(t("computed.editor.leave"), to);
});

function holdUnload(event: BeforeUnloadEvent): void {
  if (!editor.dirty || !session.token) return;
  event.preventDefault();
}

const loading = ref(false);
async function open(id: string | null): Promise<void> {
  loading.value = true;
  try {
    await editor.load(id);
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  window.addEventListener("beforeunload", holdUnload);
  devices.start();
  void open(targetOf(route));
});
onBeforeUnmount(() => {
  window.removeEventListener("beforeunload", holdUnload);
  removeGuard();
  devices.stop();
  // an expired session sends the person to the login page: they come back to their inputs
  if (!session.token && session.expired) editor.pause();
  else editor.discard();
});

watch(
  () => route.fullPath,
  () => {
    if (isEditor(route) && !shown(route)) {
      editor.discard();
      void open(targetOf(route));
    }
  },
);
// once the new device exists it is changed in the device list, as every other device
watch(
  () => editor.isNew,
  (isNew) => {
    if (!isNew && editor.status === "ready" && route.name === "computed-new") {
      void router.push({ name: "devices" });
    }
  },
);

const heading = computed(() => t(editor.isNew ? "computed.editor.title.new" : "computed.editor.title.edit"));
</script>

<template>
  <div class="computed-editor">
    <p><RouterLink :to="{ name: 'devices' }" data-test="editor-back">{{ t("computed.editor.back") }}</RouterLink></p>
    <h1>{{ heading }}</h1>

    <ComputedEditor>
      <template #question>
        <ConfirmDialog
          v-if="ask?.kind === 'leave'"
          :text="ask.text"
          :confirm-label="t('confirm.leave')"
          @confirm="answer"
          @cancel="ask = null"
        />
      </template>
    </ComputedEditor>
  </div>
</template>

<style scoped>
.computed-editor {
  max-width: 56rem;
}
</style>

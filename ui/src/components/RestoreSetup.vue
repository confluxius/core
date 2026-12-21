<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ApiError } from "../api/client";
import type { RestoreInfo, RestoreStatus, UiStart } from "../api/types";
import { startLanguage } from "../i18n";
import { problemText } from "../restoreText";
import { useRestore } from "../stores/restore";
import { useSession } from "../stores/session";
import { language, t, translateError } from "../text";
import BusySpinner from "./BusySpinner.vue";

const POLL_MS = 2000;

const emit = defineEmits<{ back: [] }>();
const session = useSession();
const restore = useRestore();
const router = useRouter();

type Phase = "form" | "working" | "password" | "summary" | "waiting" | "manual" | "done";
const phase = ref<Phase>("form");
const sending = ref(false); // working: the file is still on its way
const code = ref(restore.code);
const file = ref<File | null>(null);
const password = ref("");
const error = ref("");
const busy = ref(false);
const stuck = ref(""); // manual: why the last start did not apply the confirmed restore
let withdrawing = false;
const info = ref<RestoreInfo | null>(null);

let timer: ReturnType<typeof setTimeout> | undefined;
let gone = false;

function later(next: () => Promise<void>): void {
  clearTimeout(timer);
  if (!gone) timer = setTimeout(() => void next(), POLL_MS);
}

function explain(caught: unknown): string {
  if (!(caught instanceof ApiError)) return t("error.unknown");
  return translateError({ code: caught.code, params: caught.params, message: caught.message });
}

/** The request got no answer: it may or may not have arrived. */
const lost = (caught: unknown): boolean => caught instanceof ApiError && caught.code === "network";

/** A confirmed restore: the platform restarts itself, or somebody has to do it, also when
 * a start could not apply it. */
function pending(restarting: boolean | undefined, failed?: string | null): void {
  stuck.value = failed ? problemText(failed) : "";
  phase.value = failed || restarting === false ? "manual" : "waiting";
  later(awaitRestart);
}

function apply(status: RestoreStatus): void {
  if (gone) return;
  clearTimeout(timer);
  if (status.state === "uploading" || status.state === "checking") {
    sending.value = status.state === "uploading";
    phase.value = "working";
    later(follow);
  } else if (status.state === "uploaded") {
    if (status.problem) error.value = problemText(status.problem);
    phase.value = "password";
  } else if (status.state === "checked" && status.info) {
    if (phase.value !== "waiting") error.value = "";
    info.value = status.info;
    phase.value = "summary";
  } else if (status.state === "confirmed") {
    pending(status.restart_available);
  } else {
    if (status.problem) error.value = problemText(status.problem);
    phase.value = "form";
  }
}

/** Ask how far the platform is. A platform out of reach is asked again. */
async function follow(): Promise<void> {
  try {
    apply(await restore.status());
  } catch (error_) {
    if (lost(error_)) later(follow);
    else refused(error_);
  }
}

/** The answer to a request was lost: the platform's state tells what became of it. */
function unclear(caught: unknown): void {
  if (!lost(caught)) {
    refused(caught);
    return;
  }
  error.value = explain(caught);
  sending.value = false;
  phase.value = "working";
  later(follow);
}

/** The same for the confirmation, after which the platform may be restarting or already be
 * back with the restored users. */
async function findOut(): Promise<void> {
  try {
    const status = await restore.status();
    if (status.state === "confirmed") error.value = "";
    apply(status);
  } catch (error_) {
    if (lost(error_)) later(findOut);
    else if (error_ instanceof ApiError && error_.code === "already_set_up") await awaitRestart();
    else refused(error_);
  }
}

/** Back to the form with the reason; a code that does not fit is not kept. */
function refused(caught: unknown): void {
  if (gone) return;
  clearTimeout(timer);
  if (caught instanceof ApiError && caught.code === "setup_code_invalid") restore.forget();
  error.value = explain(caught);
  phase.value = "form";
}

/** Until the platform is back with the restored data, or says that it could not. */
async function awaitRestart(): Promise<void> {
  let start: UiStart;
  try {
    start = await session.api.get<UiStart>("/api/v1/ui/start");
  } catch {
    later(awaitRestart); // it is restarting
    return;
  }
  if (gone || withdrawing) return;
  if (!start.setup_pending) {
    restore.forget();
    session.start = start;
    language.value = startLanguage(start);
    phase.value = "done";
  } else if (start.restore && !start.restore.confirmed) {
    restore.forget();
    session.start = start;
    language.value = startLanguage(start);
    emit("back");
  } else {
    if (start.restore?.failed) {
      stuck.value = problemText(start.restore.failed);
      phase.value = "manual";
    }
    later(awaitRestart);
  }
}

/** Give up a confirmed restore that waits for a start. A code that does not fit, or a refusal,
 * changes nothing. */
async function withdraw(): Promise<void> {
  clearTimeout(timer);
  withdrawing = true;
  busy.value = true;
  error.value = "";
  restore.remember(code.value);
  try {
    await restore.discard();
  } catch (error_) {
    if (error_ instanceof ApiError && error_.code === "setup_code_invalid") restore.forget();
    error.value = explain(error_);
    withdrawing = false;
    busy.value = false;
    later(awaitRestart);
    return;
  }
  restore.forget();
  try {
    await session.loadStart();
  } catch {
    // the choice is shown with what was known before
  }
  emit("back");
}

function chosen(event: Event): void {
  const target = event.target;
  file.value = target instanceof HTMLInputElement ? (target.files?.[0] ?? null) : null;
}

async function submit(): Promise<void> {
  if (!file.value) return;
  error.value = "";
  restore.remember(code.value);
  sending.value = true;
  phase.value = "working";
  try {
    await restore.upload(file.value);
    sending.value = false;
    const secret = password.value;
    password.value = "";
    apply(await restore.check(secret));
  } catch (error_) {
    unclear(error_);
  }
}

async function again(): Promise<void> {
  error.value = "";
  busy.value = true;
  try {
    const secret = password.value;
    password.value = "";
    apply(await restore.check(secret));
  } catch (error_) {
    unclear(error_);
  } finally {
    busy.value = false;
  }
}

async function confirm(): Promise<void> {
  busy.value = true;
  error.value = "";
  try {
    pending((await restore.confirm()).restarting);
  } catch (error_) {
    error.value = explain(error_);
    if (lost(error_)) {
      phase.value = "waiting";
      later(findOut);
    }
  } finally {
    busy.value = false;
  }
}

async function cancel(): Promise<void> {
  clearTimeout(timer);
  busy.value = true;
  try {
    if (restore.code) await restore.discard();
  } catch (error_) {
    // a code that does not fit has nothing to give up
    if (!(error_ instanceof ApiError && error_.code === "setup_code_invalid")) {
      error.value = explain(error_);
      busy.value = false;
      return;
    }
  }
  restore.forget();
  try {
    await session.loadStart();
  } catch {
    // the choice is shown with what was known before
  }
  emit("back");
}

async function toLogin(): Promise<void> {
  await router.push({ name: "login" });
}

onMounted(() => {
  if (session.start?.restore?.confirmed) {
    pending(session.start.restart_available, session.start.restore.failed);
  } else if (restore.code) {
    sending.value = false;
    phase.value = "working";
    void follow();
  }
});
onUnmounted(() => {
  gone = true;
  clearTimeout(timer);
});

const created = computed(() =>
  info.value ? new Date(info.value.created).toLocaleString(language.value, { dateStyle: "medium", timeStyle: "short" }) : "",
);
const names = (files: string[]) => files.map((f) => t(`restore.part.${f}`)).join(", ");
const included = computed(() => {
  if (!info.value) return "";
  const parts = info.value.databases.map((f) => t(`restore.part.${f}`));
  if (info.value.configuration) parts.push(t("restore.part.configuration"));
  if (info.value.secrets) parts.push(t("restore.part.secrets"));
  return parts.join(", ");
});
</script>

<template>
  <div>
    <h1>{{ t("restore.title") }}</h1>
  </div>

  <form v-if="phase === 'form'" class="stack" @submit.prevent="submit">
    <p class="help">{{ t("restore.lead") }}</p>
    <div class="field">
      <label for="restore-code">{{ t("setup.code") }}</label>
      <input id="restore-code" v-model="code" class="data code" autocomplete="off" autocapitalize="characters" spellcheck="false" required />
      <span class="help">{{ t("setup.code_help") }}</span>
    </div>
    <div class="field">
      <label for="restore-file">{{ t("restore.file") }}</label>
      <input id="restore-file" type="file" accept=".cfxbackup" required @change="chosen" />
    </div>
    <div class="field">
      <label for="restore-password">{{ t("login.password") }}</label>
      <input id="restore-password" v-model="password" type="password" autocomplete="current-password" required aria-describedby="restore-password-help" />
      <span id="restore-password-help" class="help">{{ t("restore.password_help") }}</span>
    </div>
    <p v-if="error" class="err" role="alert">{{ error }}</p>
    <button class="btn primary big" type="submit">{{ t("restore.check") }}</button>
    <button class="btn" type="button" data-test="cancel" :disabled="busy" @click="cancel">{{ t("restore.back") }}</button>
  </form>

  <div v-else-if="phase === 'working'" class="stack">
    <BusySpinner />
    <p role="status">{{ sending ? t("restore.sending") : t("restore.checking") }}</p>
    <p class="help">{{ t("restore.patience") }}</p>
    <p v-if="error" class="err" role="alert">{{ error }}</p>
    <button class="btn" type="button" data-test="cancel" :disabled="busy" @click="cancel">{{ t("restore.cancel") }}</button>
  </div>

  <form v-else-if="phase === 'password'" class="stack" @submit.prevent="again">
    <div class="field">
      <label for="restore-password">{{ t("login.password") }}</label>
      <input id="restore-password" v-model="password" type="password" autocomplete="current-password" required :aria-invalid="error ? 'true' : 'false'" aria-describedby="restore-password-help" />
      <span id="restore-password-help" class="help">{{ t("restore.password_help") }}</span>
    </div>
    <p v-if="error" class="err" role="alert">{{ error }}</p>
    <button class="btn primary big" type="submit" :disabled="busy">{{ t("restore.check") }}</button>
    <button class="btn" type="button" data-test="cancel" :disabled="busy" @click="cancel">{{ t("restore.cancel") }}</button>
  </form>

  <div v-else-if="phase === 'summary' && info" class="stack" data-test="summary">
    <dl class="facts">
      <div><dt>{{ t("restore.created") }}</dt><dd>{{ created }}</dd></div>
      <div><dt>{{ t("restore.version") }}</dt><dd class="data">{{ info.version }}</dd></div>
      <div><dt>{{ t("restore.users") }}</dt><dd>{{ info.operators.join(", ") || t("restore.no_users") }}</dd></div>
      <div><dt>{{ t("restore.included") }}</dt><dd>{{ included }}</dd></div>
      <div v-if="info.missing.length"><dt>{{ t("restore.missing") }}</dt><dd>{{ names(info.missing) }}</dd></div>
    </dl>
    <p v-if="info.missing.includes('auth.db')" class="err">{{ t("restore.without_users") }}</p>
    <p class="note warn">{{ t("restore.warn_control") }}</p>
    <p class="help">{{ t("restore.warn_address") }}</p>
    <p v-if="error" class="err" role="alert">{{ error }}</p>
    <button class="btn primary big" type="button" data-test="apply" :disabled="busy" @click="confirm">{{ t("restore.apply") }}</button>
    <button class="btn" type="button" data-test="cancel" :disabled="busy" @click="cancel">{{ t("restore.cancel") }}</button>
  </div>

  <div v-else-if="phase === 'waiting'" class="stack" data-test="waiting">
    <BusySpinner />
    <p role="status">{{ t("restore.waiting") }}</p>
    <p class="help">{{ t("restore.waiting_help") }}</p>
  </div>

  <form v-else-if="phase === 'manual'" class="stack" data-test="manual" @submit.prevent="withdraw">
    <p v-if="stuck" class="err" role="alert">{{ stuck }}</p>
    <p class="note" role="status">{{ t("restore.manual") }}</p>
    <p class="help">{{ t("restore.waiting_help") }}</p>
    <div v-if="!restore.code" class="field">
      <label for="restore-withdraw-code">{{ t("setup.code") }}</label>
      <input id="restore-withdraw-code" v-model="code" class="data code" autocomplete="off" autocapitalize="characters" spellcheck="false" required aria-describedby="restore-withdraw-help" />
      <span id="restore-withdraw-help" class="help">{{ t("restore.withdraw_help") }}</span>
    </div>
    <p v-if="error" class="err" role="alert">{{ error }}</p>
    <button class="btn" type="button" data-test="withdraw" :disabled="busy" @click="withdraw">{{ t("restore.withdraw") }}</button>
  </form>

  <div v-else-if="phase === 'done'" class="stack">
    <p class="note" role="status">{{ t("restore.done") }}</p>
    <button class="btn primary big" type="button" data-test="to-login" @click="toLogin">{{ t("restore.to_login") }}</button>
  </div>
</template>

<style scoped>
.stack {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.stack p {
  margin: 0;
}
.big {
  padding: 11px;
}
.code {
  letter-spacing: 0.12em;
  text-align: center;
  font-size: 18px;
}
.facts {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.facts div {
  display: grid;
  grid-template-columns: 9.5em minmax(0, 1fr);
  gap: 10px;
}
.facts dt {
  color: var(--fg-dim);
}
.facts dd {
  margin: 0;
  overflow-wrap: anywhere;
}
.warn {
  border-left: 3px solid var(--warn, var(--accent));
}
</style>

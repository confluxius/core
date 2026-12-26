<script setup lang="ts">
import BusySpinner from "./BusySpinner.vue";
import HelpLink from "./HelpLink.vue";
import { FIELD_HELP } from "../help/topics";
import { computed, onMounted, reactive, ref } from "vue";
import type { Issue, MasterDoc, MasterValues } from "../api/types";
import type { Language } from "../i18n";
import { useMaster } from "../stores/master";
import { useSession } from "../stores/session";
import { language as uiLanguage, t, translateIssue } from "../text";
import PlaceSearch from "./PlaceSearch.vue";
import RestartButton from "./RestartButton.vue";
import ThemeSwitch from "./ThemeSwitch.vue";

const props = withDefaults(defineProps<{ showBrowser?: boolean }>(), { showBrowser: true });
const emit = defineEmits<{ saved: [restartRequired: boolean] }>();

const master = useMaster();

interface MasterForm {
  name: string;
  language: Language;
  timezone: string;
  latitude: string;
  longitude: string;
  elevation: string;
}

const form = reactive<MasterForm>({
  name: "",
  language: "de",
  timezone: "",
  latitude: "",
  longitude: "",
  elevation: "0",
});
const errors = reactive<Record<string, string>>({});
const loadFailed = ref(false);
const busy = ref(false);
const restartNotice = ref(false);
const savedNotice = ref(false);
const stale = ref<{ active: number | null } | null>(null);
const generic = ref("");
/** Issues of the server that belong to no visible field (another section, a general rule). */
const general = ref<string[]>([]);
const SHOWN = new Set(["name", "timezone", "latitude", "longitude", "elevation", "location"]);

const sections = computed(() => master.doc?.sections ?? null);
const session = useSession();
/** Which sections this person may change: the file does not own them, and they are no viewer. */
const edit = computed(() => ({
  name: !session.readOnly && sections.value?.name.editable === true,
  language: !session.readOnly && sections.value?.language.editable === true,
  location: !session.readOnly && sections.value?.location.editable === true,
}));
const yamlOwned = computed(() => ({
  name: sections.value?.name.source === "yaml",
  language: sections.value?.language.source === "yaml",
  location: sections.value?.location.source === "yaml",
}));
const anyEditable = computed(() => {
  return edit.value.name || edit.value.language || edit.value.location;
});

function fill(doc: MasterDoc): void {
  const where = doc.sections.location.value;
  form.name = doc.sections.name.value ?? "";
  form.language = doc.sections.language.value ?? "de";
  // Nothing chosen yet: offer the language this page is shown in, not the platform default.
  if (doc.sections.language.source === "default") form.language = uiLanguage.value;
  form.latitude = where.latitude === null ? "" : String(where.latitude);
  form.longitude = where.longitude === null ? "" : String(where.longitude);
  form.elevation = String(where.elevation ?? 0);
  form.timezone = where.timezone ?? "";
  if (!form.timezone && doc.sections.location.source === "default") {
    const guess = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (guess && master.timezones.includes(guess)) form.timezone = guess;
  }
}

async function load(): Promise<void> {
  loadFailed.value = false;
  try {
    await master.load();
    if (master.doc) fill(master.doc);
  } catch {
    loadFailed.value = true;
  }
}

onMounted(load);

function parseNumber(text: string): number | null {
  const trimmed = text.trim().replace(",", ".");
  if (trimmed === "") return null;
  return /^[+-]?\d+(\.\d+)?$/.test(trimmed) ? Number(trimmed) : Number.NaN;
}

function clearErrors(): void {
  for (const key of Object.keys(errors)) delete errors[key];
  generic.value = "";
  general.value = [];
}

/** Marks what is wrong with the typed location; NaN: not a number. */
function checkLocation(latitude: number | null, longitude: number | null, elevation: number | null): void {
  if (Number.isNaN(latitude) || (latitude !== null && Math.abs(latitude) > 90)) {
    errors.latitude = t("master.error.latitude");
  }
  if (Number.isNaN(longitude) || (longitude !== null && Math.abs(longitude) > 180)) {
    errors.longitude = t("master.error.longitude");
  }
  if (Number.isNaN(elevation)) errors.elevation = t("master.error.elevation");
  if (!errors.latitude && !errors.longitude && (latitude === null) !== (longitude === null)) {
    errors[latitude === null ? "latitude" : "longitude"] = t("issue.location_incomplete");
  }
}

function check(): Omit<MasterValues, "device_order"> | null {
  clearErrors();
  const latitude = parseNumber(form.latitude);
  const longitude = parseNumber(form.longitude);
  const elevation = parseNumber(form.elevation);
  checkLocation(latitude, longitude, elevation);
  if (edit.value.name && form.name.trim() === "") {
    errors.name = t("master.error.name");
  }
  if (Object.keys(errors).length) return null;
  return {
    name: form.name.trim(),
    language: form.language,
    location: {
      latitude,
      longitude,
      elevation: elevation ?? 0,
      timezone: form.timezone || null,
    },
  };
}

function place(issue: Issue): void {
  const field = issue.path[0] === "location" ? (issue.path[1] ?? "location") : issue.path[0];
  const key = typeof field === "string" ? field : "general";
  const shown = translateIssue(issue).message;
  if (SHOWN.has(key)) errors[key] = shown;
  else general.value.push(shown);
}

async function submit(): Promise<void> {
  const values = check();
  if (values === null || sections.value === null) return;
  const send: Partial<MasterValues> = {};
  if (edit.value.name) send.name = values.name;
  if (edit.value.language) send.language = values.language;
  if (edit.value.location) send.location = values.location;
  busy.value = true;
  stale.value = null;
  restartNotice.value = false;
  savedNotice.value = false;
  try {
    const outcome = await master.save(send);
    if (outcome.ok) {
      restartNotice.value = outcome.restartRequired;
      savedNotice.value = !outcome.restartRequired;
      followSavedLanguage();
      await load();
      emit("saved", outcome.restartRequired);
    } else if (outcome.kind === "stale") {
      stale.value = { active: outcome.active };
    } else if (outcome.kind === "invalid") {
      outcome.issues.forEach(place);
    } else {
      generic.value =
        outcome.kind === "yaml" ? t("master.yaml_refused") : t("error.unknown");
    }
  } finally {
    busy.value = false;
  }
}

async function reload(): Promise<void> {
  stale.value = null;
  clearErrors();
  await load();
}

function pickPlace(place: { latitude: number; longitude: number }): void {
  form.latitude = place.latitude.toFixed(4);
  form.longitude = place.longitude.toFixed(4);
  delete errors.latitude;
  delete errors.longitude;
}

/**
 * There is one language. It is only a value of the form until it is saved; the page follows then.
 * During the first-time setup the page follows at once, so that the rest of the setup reads in it.
 */
function changeLanguage(): void {
  if (!props.showBrowser) uiLanguage.value = form.language;
}
function followSavedLanguage(): void {
  if (!edit.value.language) return;
  uiLanguage.value = form.language;
  if (session.start) {
    session.start.language = form.language;
    session.start.language_explicit = true;
  }
}

</script>

<template>
    <fieldset v-if="props.showBrowser && sections" class="browser" data-test="browser-group">
      <legend>{{ t("master.browser") }}</legend>
      <p class="help now">{{ t("master.browser_help") }}</p>
      <div class="row">
        <div class="field">
          <span class="label">{{ t("theme.label") }}</span>
          <ThemeSwitch />
        </div>
      </div>
    </fieldset>
  <p v-if="loadFailed" class="err" role="alert">
    {{ t("master.load_failed") }}
    <button class="btn small" type="button" @click="load">{{ t("master.retry") }}</button>
  </p>
  <form v-else-if="sections" class="editor" novalidate @submit.prevent="submit">
    <p v-if="savedNotice" class="note" role="status" data-test="saved">{{ t("master.saved") }}</p>
    <p v-if="restartNotice" class="note" role="status" data-test="restart">
      {{ t("master.restart") }}
    </p>
    <RestartButton v-if="restartNotice" />
    <p v-if="stale" class="note warn" role="alert" data-test="stale">
      {{ t("master.stale", { active: stale.active ?? "?" }) }}
      <button class="btn small" type="button" data-test="reload" @click="reload">
        {{ t("master.reload") }}
      </button>
    </p>
    <p v-if="generic" class="err" role="alert">{{ generic }}</p>
    <ul v-if="general.length" class="err" role="alert" data-test="issues-general">
      <li v-for="(text, index) in general" :key="index">{{ text }}</li>
    </ul>

    <fieldset>
      <legend>{{ t("master.plant") }}</legend>
      <div class="row">
        <div class="field wide">
          <label for="master-name">{{ t("master.name") }}</label>
          <input
            id="master-name"
            v-model="form.name"
            maxlength="80"
            required
            :disabled="!edit.name"
            :aria-invalid="errors.name ? 'true' : 'false'"
          />
          <span v-if="errors.name" class="err" data-test="issue-name">{{ errors.name }}</span>
          <span v-if="yamlOwned.name" class="help" data-test="source-name">{{ t("master.yaml_source") }}</span>
        </div>
        <div class="field">
          <label for="master-language">{{ t("master.language") }}</label>
          <select
            id="master-language"
            v-model="form.language"
            :disabled="!edit.language"
            @change="changeLanguage"
          >
            <option value="de">Deutsch</option>
            <option value="en">English</option>
          </select>
          <span v-if="yamlOwned.language" class="help" data-test="source-language">
            {{ t("master.language_yaml") }}
          </span>
          <span v-else class="help">{{ t("master.language_help") }}</span>
        </div>
        <div class="field">
          <label for="master-timezone">{{ t("master.timezone") }}</label>
          <select
            id="master-timezone"
            v-model="form.timezone"
            :disabled="!edit.location"
            :aria-invalid="errors.timezone ? 'true' : 'false'"
            aria-describedby="master-timezone-help"
          >
            <option value="">{{ t("master.timezone_none") }}</option>
            <option v-for="zone in master.timezones" :key="zone" :value="zone">{{ zone }}</option>
          </select>
          <span v-if="errors.timezone" class="err" data-test="issue-timezone">{{ errors.timezone }}</span>
          <span id="master-timezone-help" class="help">{{ t("master.timezone_help") }}</span>
        </div>
      </div>
    </fieldset>

    <fieldset>
      <legend>{{ t("master.location") }}</legend>
      <div class="row">
        <PlaceSearch :disabled="!edit.location" @pick="pickPlace" />
      </div>
      <div class="row">
        <div class="field">
          <label for="master-latitude">{{ t("master.latitude") }}</label>
          <input
            id="master-latitude"
            v-model="form.latitude"
            class="data"
            inputmode="decimal"
            :disabled="!edit.location"
            :aria-invalid="errors.latitude ? 'true' : 'false'"
          />
          <span v-if="errors.latitude" class="err" data-test="issue-latitude">{{ errors.latitude }}</span>
        </div>
        <div class="field">
          <label for="master-longitude">{{ t("master.longitude") }}</label>
          <input
            id="master-longitude"
            v-model="form.longitude"
            class="data"
            inputmode="decimal"
            :disabled="!edit.location"
            :aria-invalid="errors.longitude ? 'true' : 'false'"
          />
          <span v-if="errors.longitude" class="err" data-test="issue-longitude">{{ errors.longitude }}</span>
        </div>
        <div class="field">
          <label for="master-elevation">{{ t("master.elevation") }}</label>
          <input
            id="master-elevation"
            v-model="form.elevation"
            class="data"
            inputmode="decimal"
            :disabled="!edit.location"
            :aria-invalid="errors.elevation ? 'true' : 'false'"
          />
          <span v-if="errors.elevation" class="err">{{ errors.elevation }}</span>
        </div>
        <div class="field wide">
          <span v-if="errors.location" class="err" data-test="issue-location">{{ errors.location }}</span>
          <span v-if="yamlOwned.location" class="help" data-test="source-location">{{ t("master.yaml_source") }}</span>
          <span v-else class="help"
            >{{ t("master.location_help") }} <HelpLink :topic="FIELD_HELP.master"
          /></span>
        </div>
      </div>
    </fieldset>

    <p v-if="session.readOnly" class="note" data-test="read-only-note">{{ t("access.read_only") }}</p>
    <div class="bar">
      <span />
      <button v-if="anyEditable" class="btn primary" type="submit" :disabled="busy">
        <BusySpinner v-if="busy" small />{{ t("master.save") }}
      </button>
    </div>
  </form>
  <p v-else class="help">{{ t("master.loading") }}</p>
</template>

<style scoped>
.editor {
  display: flex;
  flex-direction: column;
}
.row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px 18px;
}
.label {
  font-size: 13.5px;
  font-weight: 600;
}
.bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
}
.note.warn {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
}
@media (max-width: 760px) {
  .row {
    grid-template-columns: minmax(0, 1fr);
  }
  .bar .btn {
    width: 100%;
  }
}
</style>

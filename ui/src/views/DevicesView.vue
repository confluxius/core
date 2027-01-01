<script setup lang="ts">
import { asText } from "../asText";
import type { ProfileCheckEntry, ProfileInUse, RawValues } from "../api/types";
import type { CompareRow } from "../compareChoice";
import { loadDay } from "../dayReport";
import DeviceProfileCheck from "../components/DeviceProfileCheck.vue";
import { readingLink } from "../energyAddress";
import { hasPoint } from "../components/hasPoint";
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import DeviceActions from "../components/DeviceActions.vue";
import GroupOrder from "../components/GroupOrder.vue";
import OutputControls from "../components/OutputControls.vue";
import MeterFeedback from "../components/MeterFeedback.vue";
import ValueList from "../components/ValueList.vue";
import { shownValue } from "../components/shownValue";
import { isMeter } from "../meterReport";
import { NUMBER, devicePoints, type ProfileReportInput } from "../profileReport";
import { groupTitle, useDevices, type DeviceView } from "../stores/devices";
import { useSession } from "../stores/session";
import { language, t } from "../text";

const devices = useDevices();
const session = useSession();
const route = useRoute();
const router = useRouter();
// The note is kept here and not in the address: a reload must not bring it back.
const added = ref(typeof route?.query.added === "string" ? route.query.added : null);
const addedFirst = typeof route?.query.state === "string" ? route.query.state : "";
const addedState = computed(() => (added.value ? devices.instanceState(added.value) : null) ?? addedFirst);
/** The new device by the name the list shows; its instance id until the device has reported. */
const addedName = computed(() => {
  const id = added.value;
  if (!id) return "";
  return devices.devices.find((d) => d.instance === id && !d.orphaned)?.name || id;
});
const addedText = computed(() => {
  const key = `wizard.state.${addedState.value}`;
  const text = t(key);
  return text === key ? addedState.value : text;
});
/** The id of the value a row shows, for the way to its course; empty: a sum has none. */
function courseOf(device: DeviceView, key: string): string {
  return devices.entitiesOf(device.uid).find((e) => (e.point ?? e.entity_id) === key)?.entity_id ?? "";
}
const filter = ref<string>("all");
const ordering = ref(false);
const orderButton = ref<HTMLButtonElement | null>(null);
/** Only what has a place of its own can be moved, and only with something to move it past. */
const canOrder = computed(() => !session.readOnly && devices.groups.filter((g) => g.plugin).length > 1);
/** Closes the box of the order and gives the focus back to its button. */
async function closeOrder(): Promise<void> {
  ordering.value = false;
  await nextTick();
  orderButton.value?.focus();
}
// the device whose feedback dialog is open
const feedbackFor = ref<string | null>(null);
/** The devices whose box "All values" is open. */
const valuesOpen = ref(new Set<string>());
function toggleValues(uid: string): void {
  const open = new Set(valuesOpen.value);
  if (!open.delete(uid)) open.add(uid);
  valuesOpen.value = open;
}
/** Another box of the device opened: the box "All values" closes (one box at a time). */
function valuesClosed(uid: string): void {
  if (valuesOpen.value.has(uid)) toggleValues(uid);
}
/** Closes the box "All values" and gives the focus back to its button. */
async function closeValues(uid: string): Promise<void> {
  toggleValues(uid);
  await nextTick();
  const wanted = `all-values-${uid}`;
  [...document.querySelectorAll<HTMLElement>("[data-test^='all-values-']")].find((b) => b.dataset.test === wanted)?.focus();
}

/** The profile the report names: the stored confirmation first, else the one the device reads with. */
function reportedProfile(
  record: ProfileCheckEntry | null,
  used: ProfileInUse | null,
): Pick<ProfileReportInput, "profile" | "variant" | "contentHash"> {
  return {
    profile: record?.profile || used?.profile || "unbekannt",
    variant: record?.variant || used?.variant || "unbekannt",
    contentHash: record?.content_hash || used?.content_hash || "unbekannt",
  };
}

/** The device as it is now: after a firmware update the record names the old one. */
function reportedDevice(
  device: DeviceView,
  record: ProfileCheckEntry | null,
  used: ProfileInUse | null,
): Pick<ProfileReportInput, "model" | "firmware"> {
  return {
    model: used?.model || device.model || record?.model || "",
    firmware: used?.firmware || device.firmware || record?.firmware || "",
  };
}

/** What the device list knows for the report: the stored confirmation, else the profile the
 * device reads with and what it told about itself. The name of the device is not part of it. */
function feedbackInput(plugin: string, device: DeviceView): Omit<ProfileReportInput, "verdict" | "note"> {
  // the stored confirmation names the unchanged profile and what was compared with it: it says
  // nothing about what a changed file reads
  const record = device.profileCheck === "modified" ? null : device.profileRecord;
  const used = device.profileInUse;
  return {
    plugin,
    ...reportedProfile(record, used),
    modified: device.profileCheck === "modified",
    programVersion: session.start?.version ?? "",
    pluginVersion: null,
    ...reportedDevice(device, record, used),
    attachment: device.attachment,
    link: device.link,
    points: devicePoints(
      record?.compared ?? [],
      devices.entities.filter((e) => e.device_uid === device.uid),
      devices.states,
    ),
    warnings: [],
    known: [device.name, device.instance ?? ""],
    date: new Date().toISOString().slice(0, 10),
  };
}

/** The profile the device reads with, its model and firmware filled in from the device registry
 * while the device has not told them to the profile yet. */
function inUseOf(device: DeviceView): ProfileInUse | null {
  const used = device.profileInUse;
  if (!used) return null;
  return { ...used, model: used.model || device.model, firmware: used.firmware || device.firmware };
}

/** The profile of this device is unverified and not (any more) confirmed: the button asks first. */
function asksCheck(device: DeviceView): boolean {
  return ["unconfirmed", "firmware_changed"].includes(device.profileCheck);
}

/** A verified profile has nothing to check, but its device may still go wrong: another model of the
 * series, another firmware. */
function reportsProfile(device: DeviceView): boolean {
  return device.profileCheck !== "not_required" || device.feedback === "profile";
}

function profileOffer(device: DeviceView): string {
  if (device.profileCheck === "not_required") return "feedback.device.offer";
  return asksCheck(device) ? "feedback.offer_check" : "feedback.offer";
}

/** The current values of the device, to compare with its display: valid numbers other than 0. */
function checkRows(device: DeviceView): CompareRow[] {
  return devices.entities
    .filter(hasPoint)
    .filter((e) => e.device_uid === device.uid && !e.orphaned && e.entity_type !== "button")
    .map((e) => {
      const state = devices.states[e.uid];
      const value = state?.value === null || state?.value === undefined ? null : asText(state.value);
      const number = value !== null && NUMBER.test(value);
      return {
        point: e.point,
        label: e.name || e.name_text || e.point,
        value: value ?? "–",
        unit: e.unit,
        comparable: state?.quality === "valid" && number && Number(value) !== 0,
      };
    });
}

function deviceDay(device: DeviceView) {
  const own = devices.entities.filter(hasPoint).filter((e) => e.device_uid === device.uid && !e.orphaned);
  return loadDay(session.api, own.map((e) => ({ point: e.point, entity_id: e.entity_id, unit: e.unit })), new Date());
}

function loadRaws(uid: string): Promise<RawValues> {
  return session.api.get<RawValues>(`/api/v1/devices/${encodeURIComponent(uid)}/raw-values`);
}

onMounted(() => {
  devices.start();
  if (added.value) void router?.replace({ query: {} });
});
onBeforeUnmount(() => devices.stop());

const total = computed(() => devices.groups.reduce((n, g) => n + g.devices.length, 0));
const visible = computed(() =>
  devices.groups
    .map((g) => ({
      ...g,
      devices: g.devices.filter((d) => {
        if (filter.value === "all") return true;
        if (filter.value === "problems") return d.status === "problem";
        return g.plugin === filter.value;
      }),
    }))
    .filter((g) => g.devices.length > 0),
);

function time(iso: string | null): string {
  if (!iso) return "";
  return new Date(iso).toLocaleTimeString(language.value, { hour: "2-digit", minute: "2-digit" });
}

function hasProfileLine(device: DeviceView): boolean {
  return (
    device.profileCheck !== "not_required" ||
    Boolean(device.profileFile || device.profileProblem || device.profileNewer)
  );
}

function stateText(device: DeviceView): string {
  const base = t(device.stateKey);
  return device.status === "problem" && device.lastSeen
    ? `${base} · ${t("devices.last_values", { time: time(device.lastSeen) })}`
    : base;
}
</script>

<template>
  <div class="devices">
    <div class="head">
      <div>
        <h1>{{ t("devices.title") }}</h1>
        <p class="lead">{{ t("devices.lead") }}</p>
      </div>
      <div v-if="!session.readOnly" class="add">
        <RouterLink class="btn primary" :to="{ name: 'add-device' }" role="button" data-test="add-device">{{ t("devices.add") }}</RouterLink>
      </div>
    </div>

    <p v-if="added" class="note ok" role="status" data-test="added-note">
      {{ t("wizard.added", { name: addedName, state: addedText }) }}
    </p>

    <p v-if="!devices.connected" class="note" role="status" data-test="stream-lost">
      {{ t("devices.stream_lost") }}
    </p>

    <div class="chips" role="group" :aria-label="t('devices.filter')">
      <button class="chip" type="button" :aria-pressed="filter === 'all' ? 'true' : 'false'" data-test="filter-all" @click="filter = 'all'">
        {{ t("devices.all") }}<span class="n">{{ total }}</span>
      </button>
      <button
        v-for="group in devices.groups"
        :key="group.plugin"
        class="chip"
        type="button"
        :aria-pressed="filter === group.plugin ? 'true' : 'false'"
        @click="filter = group.plugin"
      >
        {{ groupTitle(group.plugin) }}<span class="n">{{ group.devices.length }}</span>
      </button>
      <button class="chip" type="button" :aria-pressed="filter === 'problems' ? 'true' : 'false'" data-test="filter-problems" @click="filter = 'problems'">
        {{ t("devices.problems") }}<span class="n">{{ devices.problemCount }}</span>
      </button>
      <button v-if="canOrder && !ordering" ref="orderButton" class="btn small order" type="button" data-test="order-open" @click="ordering = true">
        {{ t("devices.order.open") }}
      </button>
    </div>

    <GroupOrder v-if="ordering" @close="closeOrder" />

    <p v-if="devices.loaded && total === 0" class="help">{{ t("devices.empty") }}</p>
    <p v-else-if="!devices.loaded" class="help">{{ t("devices.loading") }}</p>

    <fieldset v-for="group in visible" :key="group.plugin" class="group" :data-plugin="group.plugin">
      <legend>{{ groupTitle(group.plugin) }} <span class="n">{{ group.devices.length }}</span></legend>
      <ul class="list">
        <li v-for="device in group.devices" :key="device.uid" class="row" :data-device="device.uid">
          <div class="name">
            <b>{{ device.name }}</b>
            <span>{{ device.detail }}</span>
          </div>
          <div class="conn">{{ device.connection }}</div>
          <div class="value" :data-test="`value-${device.uid}`">
            <template v-if="device.values.length">
              <div
                v-for="item in device.values"
                :key="item.key"
                class="item"
                :class="{ stale: item.state === 'stale' }"
                :data-test="`value-${device.uid}-${item.key}`"
              >
                <RouterLink
                  v-if="courseOf(device, item.key)"
                  class="label"
                  :to="readingLink(courseOf(device, item.key))"
                  :aria-label="t('readings.open.for', { name: item.name })"
                  :data-test="`course-${device.uid}-${item.key}`"
                >{{ item.name }}</RouterLink>
                <span v-else class="label">{{ item.name }}</span>
                <span class="figure">{{ shownValue(item) }}</span>
                <span v-if="item.incomplete" class="partial" :title="t('devices.value.incomplete.help')">
                  {{ t("devices.value.incomplete") }}
                </span>
              </div>
            </template>
            <template v-else>–</template>
          </div>
          <div
            class="state"
            :class="device.status"
            :data-test="device.status === 'problem' ? `problem-${device.integration}` : undefined"
          >
            <i aria-hidden="true" />{{ stateText(device) }}
          </div>
          <div v-if="hasProfileLine(device)" class="profile">
            <span
              v-if="device.profileCheck !== 'not_required'"
              class="check"
              :data-test="`profile-check-${device.uid}`"
            >
              {{ t(`devices.profile_check.${device.profileCheck}`) }}
            </span>
            <span v-if="device.profileFile" class="check" :data-test="`profile-file-${device.uid}`">
              {{ t("devices.profile_file", { file: device.profileFile }) }}
            </span>
            <span v-if="device.profileProblem" class="check bad" :data-test="`profile-problem-${device.uid}`">
              {{ device.profileProblem }}
            </span>
            <span v-if="device.profileNewer" class="check" :data-test="`profile-newer-${device.uid}`">
              {{ t("devices.profile_newer") }}
            </span>
          </div>
          <ul v-if="device.problems.length" class="reasons">
            <li v-for="problem in device.problems" :key="problem.point" :data-test="`problem-value-${device.uid}-${problem.point}`">
              <b>{{ problem.name }}:</b> {{ problem.message }}
            </li>
          </ul>
          <DeviceActions :device="device" :values-open="valuesOpen.has(device.uid)" @toggle-values="toggleValues(device.uid)" @opened="valuesClosed(device.uid)">
            <button
              v-if="reportsProfile(device)"
              class="btn"
              type="button"
              :data-test="`profile-feedback-${device.uid}`"
              @click="feedbackFor = device.uid"
            >
              {{ t(profileOffer(device)) }}
            </button>
            <button
              v-if="device.feedback === 'message'"
              class="btn"
              type="button"
              :data-test="`meter-feedback-${device.uid}`"
              @click="feedbackFor = device.uid"
            >
              {{ t(isMeter(group.plugin) ? "feedback.meter.offer" : "feedback.device.offer") }}
            </button>
          </DeviceActions>
          <OutputControls :device="device" />
          <ValueList
            :device-uid="device.uid"
            :device-name="device.name"
            :open="valuesOpen.has(device.uid)"
            @close="closeValues(device.uid)"
          />
          <MeterFeedback
            v-if="feedbackFor === device.uid && device.feedback === 'message'"
            class="feedback"
            :plugin="group.plugin"
            :program-version="session.start?.version ?? ''"
            :known="[device.name, device.instance ?? '']"
            :load="() => loadRaws(device.uid)"
            @close="feedbackFor = null"
          />
          <DeviceProfileCheck
            v-else-if="feedbackFor === device.uid"
            class="feedback"
            :plugin="group.plugin"
            :instance="device.instance"
            :in-use="inUseOf(device)"
            :ask="asksCheck(device)"
            :from-file="!device.editable"
            :rows="checkRows(device)"
            :input="feedbackInput(group.plugin, device)"
            :initial-verdict="device.profileCheck === 'unconfirmed' ? 'fails' : 'works'"
            :verified="device.profileCheck === 'not_required'"
            :load-raws="() => loadRaws(device.uid)"
            :load-day="() => deviceDay(device)"
            @close="feedbackFor = null"
          />
        </li>
      </ul>
    </fieldset>
  </div>
</template>

<style scoped>
.head {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 18px;
}
.head .lead {
  margin: 0;
}
.feedback {
  grid-column: 1 / -1;
}
.add {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 18px;
}
.chip {
  border: 1px solid var(--line);
  background: var(--surface-2);
  border-radius: 999px;
  padding: 4px 12px;
  font-size: 13px;
  cursor: pointer;
}
.chip[aria-pressed="true"] {
  background: var(--fg);
  color: var(--surface-2);
  border-color: var(--fg);
}
.order {
  margin-left: auto;
}
.n {
  font-family: var(--font-data);
  opacity: 0.7;
  margin-left: 4px;
}
.group {
  padding: 4px 0 0;
}
.list {
  list-style: none;
  margin: 0;
  padding: 0;
  overflow: hidden;
  /* clips like hidden but is no scroll box: the buttons of the edit dialog can stick to the window */
  overflow: clip;
}
.row {
  display: grid;
  grid-template-columns: minmax(0, 2.2fr) minmax(0, 1.4fr) minmax(15rem, 1.2fr) minmax(0, 1.4fr);
  gap: 12px;
  /* the cells of the first line begin at the same height, however many values there are */
  align-items: start;
  padding: 12px 16px;
  border-top: 1px solid var(--line);
}
.row:first-child {
  border-top: 0;
}
.name {
  min-width: 0;
}
.name b {
  display: block;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* under the whole row: sentences about the profile, side by side as far as there is room */
.profile {
  grid-column: 1 / -1;
  display: flex;
  flex-wrap: wrap;
  column-gap: 18px;
  overflow-wrap: anywhere;
}
.profile .check.bad {
  color: var(--bad);
}
.name span,
.profile span,
.conn {
  font-size: 12.5px;
  color: var(--fg-dim);
}
.conn {
  font-family: var(--font-data);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.value {
  font: 500 15px var(--font-data);
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
/* one value per line: the name (dim) on the left, the value right-aligned at the cell edge */
.item {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 12px;
  align-items: baseline;
}
.item .label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  color: var(--fg-dim);
  font-weight: 400;
}
/* the way to the course of the value, to be seen without a mouse too */
.item a.label {
  text-decoration: underline dotted;
  text-underline-offset: 2px;
}
.item a.label:hover,
.item a.label:focus-visible {
  text-decoration-style: solid;
}
.item .figure {
  white-space: nowrap;
  text-align: right;
  font-weight: 700;
}
.item.stale {
  opacity: 0.5;
}
.partial {
  grid-column: 1 / -1;
  text-align: right;
  font: 400 11px var(--font-ui);
  color: var(--warn);
}
/* under the whole row: a reason is a sentence and may wrap */
.reasons {
  grid-column: 1 / -1;
  margin: 0;
  padding: 0;
  list-style: none;
  font-size: 12.5px;
  color: var(--warn);
  overflow-wrap: anywhere;
}
.state {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  min-width: 0;
}
.state i {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--ok);
  flex: none;
}
.state.unknown i {
  background: var(--warn);
}
.state.problem i {
  background: var(--bad);
}
.state.problem {
  color: var(--bad);
  font-weight: 600;
}

/* tablet: the connection text goes, the rest keeps its columns */
@media (max-width: 1024px) {
  .row {
    grid-template-columns: minmax(0, 2fr) minmax(15rem, 1.2fr) minmax(0, 1.4fr);
  }
  .conn {
    display: none;
  }
}

/* phone: name and value on the first line, the state below */
@media (max-width: 760px) {
  .row {
    grid-template-columns: minmax(0, 1fr) auto;
    row-gap: 4px;
  }
  .value {
    grid-column: 1 / -1;
  }
  .state {
    grid-column: 1 / -1;
  }
  .add {
    align-items: flex-start;
  }
}
</style>

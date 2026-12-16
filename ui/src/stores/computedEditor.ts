/** The editor of one computed device: reading it, the draft, checking it while it is typed and
 * saving it. The draft lives here and not in the page, so that it outlasts an expired session. */
import { isRecord, issuesOf } from "../guards";
import { asText } from "../asText";
import { defineStore } from "pinia";
import { computed, ref, watch } from "vue";
import { ApiError } from "../api/client";
import type {
  CatalogReply, CheckReply, Choice, ExportsReply, ExportTarget, Finding, Issue, MasterDoc,
} from "../api/types";
import { rolePoints } from "../components/roles";
import { t, translateError, translateIssue } from "../text";
import { createChecker, emptyResult, sendable, type CardResult, type CheckResult } from "./computedCheck";
import {
  copyValue, fromStored, gaps, isLocked, MAX_VALUES, newValue, randomId, rekey, toSettings,
  type ValueDraft,
} from "./computedDraft";
import { sourceOptions } from "./computedSources";
import { useDevices } from "./devices";
import { exportError } from "./exportErrors";
import { readWithExports } from "./exportPair";
import { deviceChange, holdsChange, settlePicks } from "./exportSelection";
import { useSession } from "./session";

export type EditorStatus = "loading" | "ready" | "locked" | "gone" | "unreadable" | "error";

interface Details {
  id: string;
  revision: number | null;
  plugin: string;
  title?: string;
  entities?: Record<string, { role?: string }>;
  display?: Record<string, string[]>;
  settings?: Record<string, unknown>;
}
interface SaveReply {
  revision: number;
  restart_required?: boolean;
}
/** The device as saved, as far as this page changes it. */
interface Saved {
  revision: number | null;
  title: string;
  values: ValueDraft[];
  entities: Record<string, { role?: string }>;
  display: Record<string, string[]>;
}
interface Change {
  title: string;
  values: ValueDraft[];
  entities?: Record<string, { role?: string }>;
  display?: Record<string, string[] | null>;
  /** Where the data goes, by target; a part of the same change. */
  exports?: Record<string, { devices: Record<string, Choice> }>;
  /** The roles, the display choice and the picks of the page when this was sent. */
  shown: {
    roles: Record<string, string>;
    selection: string[] | null;
    reset: boolean;
    picks: Record<string, Choice>;
  };
}
type CardFinding = CardResult["findings"][number];

/** After these the platform may have seen the new keys: they are not used again. */
const TAKEN_BACK = new Set(["start_failed", "stop_failed", "resource_unavailable"]);

// a copy as JSON: the drafts are reactive (structuredClone refuses a proxy) and leave out what
// is undefined, which the comparisons with the saved device rely on
// the copy has the type of what was copied: JSON keeps plain data as it is
// eslint-disable-next-line unicorn/prefer-structured-clone, @typescript-eslint/consistent-type-assertions
const copy = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T;

function explain(error: ApiError): string {
  if (asText(error.params.name).startsWith("targets.")) return exportError(error).join(" ");
  if (error.status === 403) return t("computed.editor.error.forbidden");
  if (error.code === "start_failed") {
    return t(error.body.rolled_back === true ? "computed.editor.error.rolled_back" : "devices.action.error.restart_needed");
  }
  if (error.code === "resource_unavailable") return t("computed.editor.error.rolled_back");
  for (const key of [`computed.editor.error.${error.code}`, `devices.action.error.${error.code}`]) {
    const text = t(key);
    if (text !== key) return text;
  }
  return translateError({ code: error.code, params: error.params, message: error.message });
}

function findingOf(issue: Issue, index: number, at: number, shown: { message: string; hint: string }): Finding {
  const field = issue.path[at + 2];
  const row = issue.path[at + 3];
  return {
    severity: "error", code: issue.code, index, field: field === undefined ? null : String(field),
    input: typeof row === "number" ? row : null, params: issue.params ?? {},
    message: shown.message, hint: shown.hint,
  };
}

/** JSON text with the keys of every object in order. */
function canonical(value: unknown): string {
  return JSON.stringify(value, (_key, item: unknown) =>
    item && typeof item === "object" && !Array.isArray(item)
      ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => (a < b ? -1 : 1)))
      : item,
  );
}
const sameValues = (a: ValueDraft[], b: ValueDraft[]) => canonical(toSettings(a)) === canonical(toSettings(b));

/** The values of a stored device, or null if the editor could not give them all back. */
function readValues(details: Details): ValueDraft[] | null {
  const values = details.settings?.values;
  if (details.plugin !== "computed" || !Array.isArray(values) || values.length === 0) return null;
  const readable = values.every((value) => {
    if (!isRecord(value) || typeof value.key !== "string") return false;
    const inputs = value.inputs;
    return inputs === undefined || (Array.isArray(inputs) && inputs.every(isRecord));
  });
  return readable ? fromStored(values) : null;
}

function savedOf(details: Details, values: ValueDraft[]): Saved {
  return {
    revision: details.revision,
    title: details.title ?? "",
    values,
    entities: details.entities ?? {},
    display: details.display ?? {},
  };
}

export const useComputedEditor = defineStore("computedEditor", () => {
  const session = useSession();
  const devices = useDevices();

  const status = ref<EditorStatus>("loading");
  const instance = ref("");
  const isNew = ref(false);
  const title = ref("");
  const values = ref<ValueDraft[]>([]);
  const base = ref<Saved>({ revision: null, title: "", values: [], entities: {}, display: {} });
  const catalog = ref<CatalogReply>({ measurement_classes: [], units: [] });
  const openKey = ref<string | null>(null);
  const roleEdits = ref<Record<string, string>>({});
  const selectionEdit = ref<string[] | null>(null);
  const resetDisplay = ref(false);
  /** The export targets as of the version of the draft. */
  const exportTargets = ref<ExportTarget[] | null>(null);
  /** They could not be read for that version: nothing of them is shown or sent. */
  const exportsStale = ref(false);
  const sendPicks = ref<Record<string, Choice>>({});
  const result = ref<CheckResult>(emptyResult());
  /** What the last refused save said about single cards. */
  const refusals = ref<Record<string, CardFinding[]>>({});
  const failure = ref<string[]>([]);
  const changedElsewhere = ref(false);
  const saved = ref(false);
  const restartNeeded = ref(false);
  const showGaps = ref(false);
  const busy = ref(false);
  /** The page came back to a draft it had kept. */
  const restored = ref(false);
  /** A save whose answer was lost: the platform may have it. */
  let pending: Change | null = null;
  /** Counts the drafts: what belongs to an earlier one is dropped. */
  let generation = 0;
  let loaded = false;
  let checker: ReturnType<typeof createChecker> | null = null;
  let checked = "";

  const api = () => session.api;
  const path = (id: string) => `/api/v1/integrations/${encodeURIComponent(id)}`;
  const read = (id: string) => api().get<Details>(path(id));
  const readExports = () => api().get<ExportsReply>("/api/v1/exports");
  /** The configuration version a new device is added to. */
  const activeRevision = async () => (await api().get<MasterDoc>("/api/v1/config/master")).revision;

  /* ---- what the page shows ---- */

  const device = computed(() =>
    devices.groups.flatMap((g) => g.devices).find((d) => d.instance === instance.value) ?? null,
  );
  const ownEntities = computed(() => (device.value ? devices.entitiesOf(device.value.uid) : []));
  // the base of a new device is only what the page started with: nothing of it is saved
  /** The values as saved; none for a new device. */
  const savedValues = (): ValueDraft[] => (isNew.value ? [] : base.value.values);
  const storedKeys = computed(() => new Set(savedValues().map((v) => v.key)));
  const knownUids = computed(() => new Set(devices.entities.map((e) => e.uid)));
  const locked = (key: string) => isLocked(key, instance.value, storedKeys.value, knownUids.value);
  const storedValue = (key: string) => base.value.values.find((v) => v.key === key);

  /** Every possible source; a card leaves out its own value. */
  const allSources = computed(() =>
    sourceOptions(
      devices.devices, devices.entities, devices.states, values.value, instance.value, "",
      title.value.trim() || t("computed.editor.own"),
    ),
  );

  const points = computed(() => rolePoints(ownEntities.value.filter((e) => !e.orphaned)));
  const initialRoles = computed(() =>
    Object.fromEntries(
      points.value.map((point) => [
        point,
        base.value.entities[point]?.role ?? ownEntities.value.find((e) => e.point === point)?.role ?? "none",
      ]),
    ),
  );
  const roles = computed(() => ({ ...initialRoles.value, ...roleEdits.value }));
  const selection = computed(() => selectionEdit.value ?? device.value?.display?.points ?? []);
  const changedRoles = computed(() =>
    Object.keys(roleEdits.value).filter((p) => roleEdits.value[p] !== initialRoles.value[p]),
  );
  const displayChanged = computed(
    () =>
      resetDisplay.value ||
      (selectionEdit.value !== null &&
        canonical(selectionEdit.value) !== canonical(device.value?.display?.points ?? [])),
  );

  const sendTargets = computed(() => (exportsStale.value ? null : exportTargets.value));
  const exportsChange = () =>
    isNew.value || !device.value
      ? null
      : deviceChange(sendTargets.value ?? [], device.value.uid, sendPicks.value);
  /** Picks that cannot be compared right now stay a change. */
  const picksOpen = computed(() =>
    exportsStale.value ? Object.keys(sendPicks.value).length > 0 : exportsChange() !== null,
  );

  const draftChanged = computed(
    () => title.value.trim() !== base.value.title || JSON.stringify(values.value) !== JSON.stringify(base.value.values),
  );
  const dirty = computed(
    () =>
      status.value === "ready" &&
      (draftChanged.value || changedRoles.value.length > 0 || displayChanged.value || picksOpen.value),
  );
  watch(dirty, (now) => {
    if (now) saved.value = false;
  });

  function cardResult(key: string): CardResult | undefined {
    const found = result.value.cards[key];
    const refused = refusals.value[key];
    if (!refused) return found;
    // a refused save and the check judge the same draft: what both say is said once
    const place = (f: CardFinding) => JSON.stringify([f.code, f.field, f.inputRow, f.message, f.hint]);
    const said = new Set(refused.map(place));
    const others = (found?.findings ?? []).filter((f) => !said.has(place(f)));
    return { preview: found?.preview ?? null, findings: [...refused, ...others] };
  }

  /* ---- checking ---- */

  const currentCheck = () =>
    status.value === "ready" ? sendable(values.value, savedValues()) : null;
  const signature = computed(() => JSON.stringify(toSettings(values.value)));
  watch(signature, (now) => {
    if (now === checked) return;
    checked = now;
    checker?.changed();
  });

  function startChecking(): void {
    checker?.dispose();
    const mine = generation;
    checker = createChecker({
      send: (settings) =>
        api().send<CheckReply>("POST", "/api/v1/setup/check", { plugin: "computed", id: instance.value, settings }),
      current: currentCheck,
      onResult: (next) => {
        if (mine === generation) result.value = next;
      },
      onRefused: (error) => {
        if (mine === generation) void checkRefused(error);
      },
    });
    checked = signature.value;
    checker.now();
  }

  async function checkRefused(error: ApiError): Promise<void> {
    if (error.code === "from_yaml") {
      status.value = "locked";
      return;
    }
    if (!isNew.value || busy.value) return;
    if (pending && (await adoptIfSaved(pending)) !== "other") return;
    renewInstance();
    checker?.now();
  }

  function recheck(): void {
    checked = signature.value;
    checker?.now();
  }

  /** The page is gone; the draft may stay. */
  function pause(): void {
    checker?.dispose();
    checker = null;
  }

  /* ---- reading ---- */

  function clear(): void {
    generation += 1;
    pause();
    loaded = false;
    pending = null;
    status.value = "loading";
    instance.value = "";
    isNew.value = false;
    title.value = "";
    values.value = [];
    base.value = { revision: null, title: "", values: [], entities: {}, display: {} };
    exportTargets.value = null;
    exportsStale.value = false;
    sendPicks.value = {};
    openKey.value = null;
    result.value = emptyResult();
    resetEdits();
    failure.value = [];
    changedElsewhere.value = false;
    saved.value = false;
    restartNeeded.value = false;
    busy.value = false;
    restored.value = false;
  }

  function resetEdits(): void {
    roleEdits.value = {};
    selectionEdit.value = null;
    resetDisplay.value = false;
    refusals.value = {};
    showGaps.value = false;
  }

  /** A new device starts with one empty value; false: the load is no longer this one. */
  async function fillNew(isMine: () => boolean): Promise<boolean> {
    const revision = await activeRevision();
    if (!isMine()) return false;
    const first = newValue();
    values.value = [first];
    base.value = { revision, title: "", values: copy([first]), entities: {}, display: {} };
    openKey.value = first.key;
    return true;
  }

  /** A saved device is read with its exports; false: the load is over (not this one, or unreadable). */
  async function fillStored(id: string, isMine: () => boolean): Promise<boolean> {
    const pair = await readWithExports(() => read(id), readExports);
    if (!isMine()) return false;
    const details = pair.details;
    exportTargets.value = pair.exports?.items ?? null;
    exportsStale.value = pair.exports === null;
    const stored = readValues(details);
    if (!stored) {
      status.value = "unreadable";
      return false;
    }
    title.value = details.title ?? "";
    values.value = copy(stored);
    base.value = savedOf(details, stored);
    return true;
  }

  function loadRefused(caught: ApiError, id: string | null): void {
    if (caught.status === 404 && id !== null) {
      // the platform gives no details of a device of the configuration file
      const listed = devices.loaded ? devices.instanceState(id) : null;
      status.value = listed === null ? "gone" : "locked";
    } else {
      status.value = "error";
      failure.value = [explain(caught)];
    }
  }

  /** The draft on the page is the one asked for and can be taken up again. */
  function resumable(id: string | null): boolean {
    return loaded && status.value === "ready" && (id === null ? isNew.value : id === instance.value);
  }

  /** null: a new device. A draft that was kept for this one is taken up again. */
  async function load(id: string | null): Promise<void> {
    if (resumable(id)) {
      restored.value = true;
      busy.value = false;
      startChecking();
      void devices.loadAll().catch(() => undefined);
      return;
    }
    clear();
    const mine = generation;
    const isMine = () => mine === generation;
    isNew.value = id === null;
    instance.value = id ?? randomId("berechnet_", 6);
    try {
      const [found] = await Promise.all([
        api().get<CatalogReply>("/api/v1/setup/catalog"),
        devices.loadAll(),
      ]);
      if (!isMine()) return;
      catalog.value = found;
      const filled = id === null ? await fillNew(isMine) : await fillStored(id, isMine);
      if (!filled) return;
    } catch (error) {
      if (!isMine()) return;
      if (!(error instanceof ApiError)) throw error;
      loadRefused(error, id);
      return;
    }
    status.value = "ready";
    loaded = true;
    startChecking();
  }

  function discard(): void {
    clear();
  }

  /* ---- the draft ---- */

  function update(next: ValueDraft): void {
    const at = values.value.findIndex((v) => v.key === next.key);
    const old = values.value[at];
    if (!old) return;
    const fewer = next.inputs.length < old.inputs.length;
    values.value[at] = next;
    delete refusals.value[next.key];
    if (fewer) checker?.forgetRows(next.key);
  }

  function toggle(key: string): void {
    openKey.value = openKey.value === key ? null : key;
    if (openKey.value) recheck();
  }

  function addValue(): void {
    if (values.value.length >= MAX_VALUES) return;
    const added = newValue();
    values.value.push(added);
    openKey.value = added.key;
  }

  function copyOf(key: string): void {
    const at = values.value.findIndex((v) => v.key === key);
    const source = values.value[at];
    if (!source || values.value.length >= MAX_VALUES) return;
    const made = copyValue(source, t("computed.editor.copy_name", { name: source.name }));
    values.value.splice(at + 1, 0, made);
    openKey.value = made.key;
  }

  function remove(key: string): void {
    values.value = values.value.filter((v) => v.key !== key);
    delete refusals.value[key];
    if (openKey.value === key) openKey.value = null;
  }

  function setRoles(next: Record<string, string>): void {
    roleEdits.value = Object.fromEntries(
      Object.entries(next).filter(([point, role]) => role !== initialRoles.value[point]),
    );
  }

  function renewKeys(): void {
    const at = values.value.findIndex((v) => v.key === openKey.value);
    values.value = rekey(values.value, instance.value, storedKeys.value);
    const open = values.value[at];
    if (open) openKey.value = open.key;
    refusals.value = {};
  }

  /** Something else has the id of the new device: it gets another, with new keys. */
  function renewInstance(): void {
    const old = `computed:${instance.value}:`;
    instance.value = randomId("berechnet_", 6);
    const now = `computed:${instance.value}:`;
    values.value = values.value.map((value) => ({
      ...value,
      inputs: value.inputs.map((input) =>
        input.source.startsWith(old) ? { ...input, source: now + input.source.slice(old.length) } : input,
      ),
    }));
    pending = null;
  }

  /* ---- where the data goes ---- */

  /** Takes the targets over if they are of the version the draft is built on. */
  function takeExports(found: ExportsReply | null, revision: number | null): void {
    if (found?.revision !== revision) {
      exportsStale.value = true;
      return;
    }
    const uid = device.value?.uid ?? `computed:${instance.value}`;
    // without targets to compare with, the picks stay as they are
    if (exportTargets.value) {
      sendPicks.value = settlePicks(sendPicks.value, uid, exportTargets.value, found.items);
    }
    exportTargets.value = found.items;
    exportsStale.value = false;
  }

  async function refreshExports(): Promise<void> {
    const mine = generation;
    let found: ExportsReply | null = null;
    try {
      found = await readExports();
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
    }
    if (mine === generation) takeExports(found, base.value.revision);
  }

  /** Whether every choice that was sent stands at its target. The device itself says nothing
   * about it. */
  async function exportsArrived(sent: Change): Promise<"yes" | "no" | "unreadable"> {
    if (!sent.exports) return "yes";
    let found: ExportsReply;
    try {
      found = await readExports();
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      return "unreadable";
    }
    return holdsChange(found.items, sent.exports) ? "yes" : "no";
  }

  /* ---- saving ---- */


  /** The roles of the given points as they are to be stored. */
  function rolesOf(points: string[]): Record<string, { role: string }> {
    const stored: Record<string, { role: string }> = {};
    for (const point of points) {
      const role = roles.value[point];
      if (role !== undefined) stored[point] = { role };
    }
    return stored;
  }

  /** The roles to store with the change; undefined when none changed. */
  function changedEntities(): Change["entities"] {
    if (changedRoles.value.length === 0) return undefined;
    return {
      ...base.value.entities,
      ...rolesOf(changedRoles.value),
    };
  }

  /** The display to store with the change; undefined: none. A string says why it cannot be sent. */
  function changedDisplay(): Change["display"] | string {
    const deviceKey = device.value?.device_key;
    if (!deviceKey) return undefined;
    const gone = new Set(
      isNew.value
        ? []
        : base.value.values.map((v) => v.key).filter((key) => !values.value.some((v) => v.key === key)),
    );
    const shown = selection.value.filter((token) => !gone.has(token));
    if (displayChanged.value) {
      if (resetDisplay.value) return { [deviceKey]: null };
      if (selection.value.length === 0) return t("devices.edit.display.empty");
      return { [deviceKey]: shown.length > 0 ? shown : null };
    }
    // a stored choice of which nothing is left would show nothing: back to the usual display
    const emptied = gone.size > 0 && shown.length === 0 && device.value?.display?.source === "config";
    return emptied ? { [deviceKey]: null } : undefined;
  }

  /** The change to send, or null if there is none. A string says why it cannot be sent. */
  function change(): Change | string | null {
    const name = title.value.trim();
    const result: Change = {
      title: name,
      values: copy(values.value),
      shown: {
        roles: { ...roles.value },
        selection: copy(selectionEdit.value),
        reset: resetDisplay.value,
        picks: copy(sendPicks.value),
      },
    };
    const exported = exportsChange();
    if (exported) result.exports = exported;
    const entities = changedEntities();
    if (entities) result.entities = entities;
    const display = changedDisplay();
    if (typeof display === "string") return display;
    if (display) result.display = display;
    const nothing =
      name === base.value.title &&
      sameValues(values.value, base.value.values) &&
      !entities &&
      !result.display &&
      !result.exports;
    return nothing && !isNew.value ? null : result;
  }

  /** Whether the stored device is what the change would have made of it. */
  function holds(details: Details, sent: Change): boolean {
    const stored = readValues(details);
    if (!stored || (details.title ?? "") !== sent.title || !sameValues(stored, sent.values)) return false;
    if (sent.entities && canonical(details.entities ?? {}) !== canonical(sent.entities)) return false;
    return Object.entries(sent.display ?? {}).every(
      ([key, points]) => canonical(details.display?.[key] ?? null) === canonical(points),
    );
  }

  /** Whether the stored device is still the one this page started from. */
  function unchanged(details: Details): boolean {
    const stored = readValues(details);
    return (
      stored !== null &&
      (details.title ?? "") === base.value.title &&
      sameValues(stored, base.value.values) &&
      canonical(details.entities ?? {}) === canonical(base.value.entities) &&
      canonical(details.display ?? {}) === canonical(base.value.display)
    );
  }

  /** The saved device, read again; null when it cannot be read. */
  async function readOrNull(): Promise<Details | null> {
    try {
      return await read(instance.value);
    } catch {
      return null; // what was sent is what is saved; roles and display stay as known
    }
  }

  function savedBase(sent: Change, revision: number | null, found: Details | null): typeof base.value {
    return {
      revision: revision ?? found?.revision ?? base.value.revision,
      title: sent.title,
      values: copy(sent.values),
      entities: found?.entities ?? sent.entities ?? base.value.entities,
      display: found?.display ?? base.value.display,
    };
  }

  /** What was chosen while the save ran stays a change. */
  function keepLaterEdits(
    sent: Change,
    now: { roles: Record<string, string>; selection: string[] | null; reset: boolean },
  ): void {
    sendPicks.value = Object.fromEntries(
      Object.entries(sendPicks.value).filter(
        ([id, pick]) => canonical(pick) !== canonical(sent.shown.picks[id] ?? null),
      ),
    );
    roleEdits.value = Object.fromEntries(
      Object.entries(now.roles).filter(([point, role]) => role !== sent.shown.roles[point]),
    );
    if (canonical(now.selection) !== canonical(sent.shown.selection)) selectionEdit.value = now.selection;
    if (now.reset !== sent.shown.reset) resetDisplay.value = now.reset;
  }

  /** The platform has the change: from here on the page edits the saved device. */
  async function adopt(sent: Change, revision: number | null, details: Details | null): Promise<void> {
    const mine = generation;
    const found = details ?? (await readOrNull());
    if (mine !== generation) return;
    const untouched = title.value.trim() === sent.title;
    // what was chosen while the save ran stays a change
    const now = { roles: { ...roles.value }, selection: selectionEdit.value, reset: resetDisplay.value };
    base.value = savedBase(sent, revision, found);
    if (untouched) title.value = sent.title;
    isNew.value = false;
    pending = null;
    changedElsewhere.value = false;
    resetEdits();
    keepLaterEdits(sent, now);
    failure.value = [];
    try {
      await devices.loadAll();
    } catch {
      // the live values come back with the event stream
    }
    if (mine !== generation) return;
    await refreshExports();
    if (mine !== generation) return;
    saved.value = !dirty.value;
    recheck();
  }

  /** Asks whether the platform has the change although it did not say so. */
  async function adoptIfSaved(sent: Change): Promise<"adopted" | "missing" | "other" | "unreachable"> {
    let found: Details;
    try {
      found = await read(instance.value);
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      return error.status === 404 ? "missing" : "unreachable";
    }
    if (!holds(found, sent)) return "other";
    const arrived = await exportsArrived(sent);
    if (arrived !== "yes") return arrived === "no" ? "other" : "unreachable";
    await adopt(sent, found.revision, found);
    return "adopted";
  }

  /** No answer, or one that is not of the platform (a proxy between them). */
  const lost = (error: ApiError) => error.status === 0 || error.code.startsWith("http_5");

  /** An adding that was lost or refused: it may have arrived all the same, as this draft or an
   * earlier one. */
  async function addSettled(error: ApiError, sent: Change): Promise<void> {
    const earlier = pending;
    if (lost(error)) pending = sent;
    let found = await adoptIfSaved(sent);
    // an earlier try may have arrived, and the draft was changed since
    if (found === "other" && earlier) found = await adoptIfSaved(earlier);
    if (found === "adopted") return;
    if (found === "unreachable") {
      failure.value = [explain(error)];
      return;
    }
    if (found === "other") {
      renewInstance();
      failure.value = [t("computed.editor.error.id_taken")];
    } else {
      failure.value = [lost(error) ? explain(error) : t("computed.editor.error.stale_new")];
    }
    if (error.code === "stale_revision") base.value.revision = await activeRevision();
  }

  async function addRefused(error: ApiError, sent: Change): Promise<void> {
    if (lost(error) || error.code === "stale_revision" || error.code === "id_taken") await addSettled(error, sent);
    else await refusedSave(error, sent);
  }

  /** What the stored device says about a change that was lost or refused as out of date. */
  async function judgeStored(error: ApiError, sent: Change, details: Details, found: ExportsReply | null): Promise<void> {
    const arrived = holds(details, sent) ? await exportsArrived(sent) : "no";
    if (arrived === "unreadable") {
      failure.value = [explain(error)];
    } else if (holds(details, sent) && arrived === "yes") {
      await adopt(sent, details.revision, details);
    } else if (unchanged(details)) {
      base.value.revision = details.revision;
      takeExports(found, details.revision);
      failure.value = [lost(error) ? explain(error) : t("computed.editor.error.stale_same")];
    } else {
      changedElsewhere.value = true;
      failure.value = [t("computed.editor.error.stale_other")];
    }
  }

  async function changeSettled(error: ApiError, sent: Change): Promise<void> {
    let pair: Awaited<ReturnType<typeof readWithExports<Details>>>;
    try {
      pair = await readWithExports(() => read(instance.value), readExports);
    } catch (error_) {
      if (!(error_ instanceof ApiError)) throw error_;
      if (error_.status === 404) status.value = "gone";
      else failure.value = [explain(error)];
      return;
    }
    await judgeStored(error, sent, pair.details, pair.exports);
  }

  async function changeRefused(error: ApiError, sent: Change): Promise<void> {
    if (lost(error) || error.code === "stale_revision") await changeSettled(error, sent);
    else await refusedSave(error, sent);
  }

  /** A refusal of the platform. After a start or stop that failed it matters whether the change
   * was taken back: if it could not be, it is saved, and sending it again with other keys would
   * add a second device or break the history of the values. */
  async function refusedSave(error: ApiError, sent: Change): Promise<void> {
    if (!TAKEN_BACK.has(error.code)) {
      refused(error, sent);
      return;
    }
    const mine = generation;
    const stays = error.body.rolled_back !== true;
    if (stays) {
      const found = await adoptIfSaved(sent);
      if (mine !== generation) return;
      if (found === "adopted" || found === "unreachable") {
        restartNeeded.value = true;
        saved.value = false;
        if (found === "unreachable") pending = sent; // the next try asks again
        failure.value = [t(found === "adopted" ? "computed.editor.error.kept" : "computed.editor.error.unknown")];
        return;
      }
    }
    refused(error, sent);
    if (stays) restartNeeded.value = true;
    await rebase();
  }

  /** Taking a change back is a configuration version of its own: the next save builds on it. */
  async function rebase(): Promise<void> {
    const mine = generation;
    try {
      if (isNew.value) {
        const revision = await activeRevision();
        if (mine === generation) base.value.revision = revision;
      } else {
        const details = await read(instance.value);
        if (mine === generation && unchanged(details)) base.value.revision = details.revision;
      }
      if (mine === generation) await refreshExports();
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      // the next save finds out that its base is old
    }
  }

  /** What the refusal says, sorted: by card, by name for the top, and the rest. */
  interface Sorted {
    others: string[];
    // the values that stand in the way, by name: their cards may be far from the button
    blocking: Set<string>;
    placed: Record<string, CardFinding[]>;
  }


  /** One issue of a refusal goes to the card of its value, or to the others. */
  function sortIssue(issue: Issue, sent: Change, into: Sorted): void {
    const shown = translateIssue(issue);
    const at = Array.isArray(issue.path) ? issue.path.indexOf("values") : -1;
    const index = at >= 0 ? Number(issue.path[at + 1] ?? Number.NaN) : Number.NaN;
    const value = Number.isInteger(index) ? sent.values[index] : undefined;
    if (value === undefined) {
      into.others.push(shown.message);
      return;
    }
    const key = value.key;
    into.blocking.add(t("computed.editor.error.value_line", {
      name: value.name, message: shown.message,
    }));
    const finding = findingOf(issue, index, at, shown);
    const rows = (value: ValueDraft | undefined) => value?.inputs.length;
    const moved = rows(values.value.find((v) => v.key === key)) !== rows(sent.values[index]);
    const cards = into.placed[key] ?? [];
    into.placed[key] = cards;
    cards.push({ ...finding, inputRow: moved ? null : finding.input });
  }

  /** The cards keep what was said about them under their new keys. */
  function renewKeysKeeping(placed: Record<string, CardFinding[]>): void {
    const before = values.value.map((v) => v.key);
    renewKeys();
    refusals.value = Object.fromEntries(
      before.flatMap((key, n) => {
        const cards = placed[key];
        const now = values.value[n];
        return cards && now ? [[now.key, cards]] : [];
      }),
    );
  }

  /** A save the platform refused: the inputs stay, what it says goes to its place. */
  function refused(error: ApiError, sent: Change): void {
    const issues = error.code === "invalid" ? issuesOf(error.body) : [];
    const sorted: Sorted = { others: [], blocking: new Set<string>(), placed: {} };
    for (const issue of issues) sortIssue(issue, sent, sorted);
    const lead = sorted.blocking.size > 0 ? t("computed.editor.error.invalid_values") : explain(error);
    failure.value = [lead, ...sorted.blocking, ...sorted.others];
    refusals.value = sorted.placed;
    const first = values.value.find((v) => sorted.placed[v.key]);
    if (first) openKey.value = first.key;
    if (TAKEN_BACK.has(error.code) || issues.some((i) => i.code === "key_used")) renewKeysKeeping(sorted.placed);
  }

  /** What stops a save before anything is sent. */
  function incomplete(): boolean {
    const unfinished = values.value.find((v) => gaps(v).length > 0);
    if (values.value.length === 0) {
      failure.value = [t("computed.editor.no_values")];
    } else if (title.value.trim() === "" || unfinished) {
      failure.value = [t("computed.editor.gaps")];
    } else {
      return false;
    }
    showGaps.value = true;
    if (unfinished) openKey.value = unfinished.key;
    return true;
  }

  /** The answer of a save that sends nothing; null: it sends. */
  async function notSent(): Promise<boolean | null> {
    if (!isNew.value && !dirty.value) return true;
    if (incomplete()) return false;
    if (exportsStale.value && Object.keys(sendPicks.value).length > 0) {
      await refreshExports();
      // never save around a pick: it would look saved and be lost
      if (exportsStale.value) {
        failure.value = [t("computed.editor.error.exports_stale")];
        return false;
      }
    }
    return null;
  }

  function send(sent: Change, adding: boolean): Promise<SaveReply> {
    const settings = { values: toSettings(sent.values) };
    if (adding) {
      return api().send<SaveReply>("POST", "/api/v1/integrations", {
        base_revision: base.value.revision,
        integration: { id: instance.value, plugin: "computed", title: sent.title, settings },
      });
    }
    return api().send<SaveReply>("PATCH", path(instance.value), {
      base_revision: base.value.revision,
      changes: changesOf(sent, settings),
    });
  }

  /** A refused save: whether the platform has the change all the same. */
  async function saveRefused(caught: ApiError, sent: Change, adding: boolean, mine: number): Promise<boolean> {
    if (mine !== generation || session.token === null) return false;
    if (adding) await addRefused(caught, sent);
    else await changeRefused(caught, sent);
    return mine === generation && saved.value;
  }

  async function save(): Promise<boolean> {
    if (busy.value || status.value !== "ready" || changedElsewhere.value) return false;
    failure.value = [];
    refusals.value = {};
    const early = await notSent();
    if (early !== null) return early;
    const sent = change();
    if (typeof sent === "string") {
      failure.value = [sent];
      return false;
    }
    if (sent === null) return true;
    const mine = generation;
    busy.value = true;
    saved.value = false;
    const adding = isNew.value;
    try {
      const reply = await send(sent, adding);
      if (mine !== generation) return false;
      if (reply.restart_required === true) restartNeeded.value = true;
      await adopt(sent, reply.revision, null);
      return true;
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      return await saveRefused(error, sent, adding, mine);
    } finally {
      if (mine === generation) busy.value = false;
    }
  }

  /** Only what changed. The values go with a new name or new roles, a display choice may go
   * alone. */
  function changesOf(sent: Change, settings: { values: Record<string, unknown>[] }): Record<string, unknown> {
    const retitled = sent.title !== base.value.title;
    const withValues = retitled || !!sent.entities || !sameValues(sent.values, base.value.values);
    return {
      ...(retitled ? { title: sent.title } : {}),
      ...(withValues ? { settings } : {}),
      ...(sent.entities ? { entities: sent.entities } : {}),
      ...(sent.display ? { display: sent.display } : {}),
      ...(sent.exports ? { exports: sent.exports } : {}),
    };
  }

  async function reload(): Promise<void> {
    const id = instance.value;
    clear();
    await load(id);
  }

  return {
    status, instance, isNew, title, values, catalog, openKey, result, failure, changedElsewhere, saved,
    restartNeeded, showGaps, busy, restored, dirty, device, points, roles, initialRoles, selection,
    selectionEdit, resetDisplay, sendTargets, sendPicks, allSources, locked, storedValue, cardResult,
    settings: () => toSettings(values.value),
    load, reload, discard, pause, save, recheck, update, toggle, addValue, copyOf, remove, setRoles,
  };
});

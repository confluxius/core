import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { ApiError } from "../api/client";
import type { BatteryCandidate, Issue, MasterDoc } from "../api/types";
import { asText } from "../asText";
import { isRecord, issuesOf } from "../guards";
import { t, translateError, translateIssue } from "../text";
import { useSession } from "./session";
import { freeIdOf, slug } from "./wizard";

const PLUGIN = "battery_group";

/** One battery to choose, with what was typed for it. */
export interface BatteryRow extends Omit<BatteryCandidate, "name"> {
  /** null: the device is not there any more. */
  name: string | null;
  on: boolean;
  typed: string;
  strand: string;
}
export type LimitName = "hint" | "warning" | "clear" | "hold_minutes" | "max_age_minutes";
interface Range {
  start: string;
  lowest: number;
  highest: number;
  whole: boolean;
}
const points = (start: string): Range => ({ start, lowest: 0.1, highest: 100, whole: false });
export const LIMITS: Readonly<Record<LimitName, Range>> = {
  hint: points("5"),
  warning: points("10"),
  clear: points("3"),
  hold_minutes: { start: "30", lowest: 1, highest: 1440, whole: true },
  max_age_minutes: { start: "5", lowest: 2, highest: 1440, whole: true },
};
const NAMES: readonly LimitName[] = ["hint", "warning", "clear", "hold_minutes", "max_age_minutes"];
/** The fields with a place for a problem, next to those of the batteries. */
const MARKED: ReadonlySet<unknown> = new Set(["reference", ...NAMES]);
export const MAX_STRAND = 32;

interface Details {
  revision: number | null;
  plugin: string;
  title?: string;
  settings?: Record<string, unknown>;
}
interface SaveReply {
  revision: number;
  restart_required?: boolean;
}

/** The number a person typed, with a comma or a dot; null for anything else. */
function numberOf(text: string): number | null {
  const typed = text.trim().replace(",", ".");
  return /^\d+(\.\d+)?$/.test(typed) ? Number(typed) : null;
}

function inRange(text: string, range: Range): number | null {
  const value = numberOf(text);
  if (value === null || value < range.lowest || value > range.highest) return null;
  return range.whole && !Number.isInteger(value) ? null : value;
}

function explainIssue(issue: Issue): string {
  const { message, hint } = translateIssue(issue);
  return [message, hint].filter(Boolean).join(" ");
}

const startLimits = (): Record<LimitName, string> => ({
  hint: LIMITS.hint.start,
  warning: LIMITS.warning.start,
  clear: LIMITS.clear.start,
  hold_minutes: LIMITS.hold_minutes.start,
  max_age_minutes: LIMITS.max_age_minutes.start,
});

export const useBatteryGroup = defineStore("batteryGroup", () => {
  const session = useSession();

  const status = ref<"loading" | "ready" | "foreign" | "error">("loading");
  const instance = ref<string | null>(null);
  const revision = ref<number | null>(null);
  const title = ref("");
  const rows = ref<BatteryRow[]>([]);
  /** How the batteries are connected; empty: the person has not said it yet. */
  const wiring = ref<"" | "parallel" | "strands">("");
  /** One battery alone is not connected to another one. */
  const several = computed(() => rows.value.filter((row) => row.on).length > 1);
  const strands = computed(() => several.value && wiring.value === "strands");
  const reference = ref("");
  const limits = ref(startLimits());
  const notify = ref(true);
  /** Whether messages are sent at all; null: not known. */
  const sending = ref<boolean | null>(null);
  /** What is wrong, by field: a limit, `reference`, or the state of charge of a battery. */
  const errors = ref<Record<string, string>>({});
  const failure = ref<string[]>([]);
  const busy = ref(false);
  const changedElsewhere = ref(false);
  const restartNeeded = ref(false);
  const stored = ref("");
  /** Counts the drafts: an answer that belongs to an earlier one is dropped. */
  let generation = 0;
  /** The id of an add whose answer was lost: it is tried again under the same one. */
  let attempted = "";

  const isNew = computed(() => instance.value === null);
  const draft = () =>
    JSON.stringify([
      title.value, wiring.value, reference.value, limits.value, notify.value,
      rows.value.filter((row) => row.on).map((row) => [row.soc, row.typed, row.strand]),
    ]);
  const dirty = computed(() => status.value === "ready" && draft() !== stored.value);
  const references = computed(() => rows.value.filter((row) => !row.on));

  /** The name of a battery; with the id of its device if another one has the same name. */
  function nameOf(row: BatteryRow): string {
    if (row.name === null) return t("battery.gone", { id: row.soc });
    const same = rows.value.filter((one) => one.name === row.name).length > 1;
    return same ? `${row.name} (${row.soc.split(":")[1] ?? row.soc})` : row.name;
  }

  function clear(): void {
    generation += 1;
    status.value = "loading";
    instance.value = revision.value = null;
    title.value = reference.value = stored.value = attempted = "";
    rows.value = [];
    wiring.value = "";
    busy.value = changedElsewhere.value = restartNeeded.value = false;
    limits.value = startLimits();
    notify.value = true;
    sending.value = null;
    errors.value = {};
    failure.value = [];
  }

  const explain = (error: ApiError) =>
    translateError({ code: error.code, params: error.params, message: error.message });

  function missingRow(soc: string, raw: Record<string, unknown> = {}): BatteryRow {
    return {
      soc, name: null, remaining: asText(raw.remaining), capacity: asText(raw.capacity), power: asText(raw.power),
      value: null, capacity_value: null, on: false, typed: "", strand: "1",
    };
  }

  /** Put what was saved over the list of what there is. */
  function fill(settings: Record<string, unknown>): void {
    const batteries = Array.isArray(settings.batteries) ? settings.batteries.filter(isRecord) : [];
    if (batteries.length > 1) wiring.value = "parallel";
    for (const raw of batteries) {
      const soc = asText(raw.soc);
      let row = rows.value.find((one) => one.soc === soc);
      if (!row) {
        row = missingRow(soc, raw);
        rows.value.push(row);
      }
      const strand = Number(raw.strand ?? 0);
      row.on = true;
      row.typed = typeof raw.capacity_ah === "number" ? String(raw.capacity_ah) : "";
      if (strand > 0) {
        row.strand = String(strand);
        wiring.value = "strands";
      }
    }
    // the array holds proxies now: work on it, not on the rows made above
    reference.value = asText(settings.reference);
    if (reference.value && !rows.value.some((row) => row.soc === reference.value)) {
      rows.value.push(missingRow(reference.value));
    }
    for (const name of NAMES) {
      const value = settings[name];
      if (typeof value === "number") limits.value[name] = String(value);
    }
    notify.value = settings.notify !== false;
  }

  async function loadSending(mine: number): Promise<void> {
    try {
      const found = await session.api.get<{ enabled: boolean }>("/api/v1/notifications");
      if (mine === generation) sending.value = found.enabled;
    } catch (error) {
      if (!(error instanceof ApiError)) throw error; // only a hint is missing
    }
  }

  /** What was saved for a group; for a new one only the version of the configuration. */
  async function read(id: string | null): Promise<Details> {
    if (id !== null) return session.api.get<Details>(`/api/v1/integrations/${encodeURIComponent(id)}`);
    const master = await session.api.get<MasterDoc>("/api/v1/config/master");
    return { revision: master.revision, plugin: PLUGIN };
  }

  function show(offered: BatteryCandidate[], found: Details): void {
    rows.value = offered.map((item) => ({ ...item, on: false, typed: "", strand: "1" }));
    revision.value = found.revision;
    title.value = found.title ?? "";
    fill(found.settings ?? {});
    stored.value = draft();
    status.value = "ready";
  }

  async function load(id: string | null): Promise<void> {
    clear();
    instance.value = id;
    const mine = generation;
    try {
      const offered = await session.api.get<{ items: BatteryCandidate[] }>("/api/v1/battery-candidates");
      const found = await read(id);
      if (mine !== generation) return;
      if (found.plugin !== PLUGIN) {
        status.value = "foreign";
        return;
      }
      show(offered.items, found);
      await loadSending(mine);
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (mine !== generation) return;
      failure.value = [explain(error)];
      status.value = "error";
    }
  }

  function toggle(soc: string): void {
    const row = rows.value.find((one) => one.soc === soc);
    if (!row) return;
    row.on = !row.on;
    if (row.on && reference.value === soc) reference.value = "";
  }

  function rowProblem(row: BatteryRow): string | null {
    if (row.capacity === "" && (numberOf(row.typed) ?? 0) < 0.1) return t("battery.editor.capacity.missing");
    if (strands.value && inRange(row.strand, { start: "", lowest: 1, highest: MAX_STRAND, whole: true }) === null) {
      return t("battery.editor.strand.missing", { maximum: MAX_STRAND });
    }
    return null;
  }

  function limitProblems(): Record<string, string> {
    const found: Record<string, string> = {};
    const shown: readonly LimitName[] = reference.value ? NAMES : ["max_age_minutes"];
    for (const name of shown) {
      const { lowest, highest, whole } = LIMITS[name];
      if (inRange(limits.value[name], LIMITS[name]) === null) {
        found[name] = t(whole ? "battery.editor.limit.whole" : "battery.editor.limit.number", { lowest, highest });
      }
    }
    if (!reference.value || Object.keys(found).length > 0) return found;
    const [hint, warning, clearing] = [limits.value.hint, limits.value.warning, limits.value.clear].map(numberOf);
    const inOrder = (clearing ?? 0) < (hint ?? 0) && (hint ?? 0) < (warning ?? 0);
    return inOrder ? {} : { warning: t("battery.editor.limit.order") };
  }

  /** Marks what is missing or wrong; true if there is anything. */
  function incomplete(): boolean {
    const chosen = rows.value.filter((row) => row.on);
    const found = limitProblems();
    for (const row of chosen) {
      const problem = rowProblem(row);
      if (problem) found[row.soc] = problem;
    }
    if (several.value && wiring.value === "") found.wiring = t("battery.editor.wiring.missing");
    errors.value = found;
    failure.value = [];
    if (isNew.value && title.value.trim() === "") failure.value.push(t("battery.editor.no_name"));
    if (chosen.length === 0) failure.value.push(t("battery.editor.none_chosen"));
    if (Object.keys(found).length > 0) failure.value.push(t("battery.editor.gaps"));
    return failure.value.length > 0;
  }

  /** A limit that is not shown keeps a value the platform takes. */
  function limitOf(name: LimitName): number {
    return inRange(limits.value[name], LIMITS[name]) ?? Number(LIMITS[name].start);
  }

  const settings = () => ({
    batteries: rows.value
      .filter((row) => row.on)
      .map((row) => ({
        soc: row.soc,
        remaining: row.remaining,
        capacity: row.capacity,
        power: row.power,
        ...(row.capacity === "" ? { capacity_ah: numberOf(row.typed) } : {}),
        strand: strands.value ? Number(row.strand) : 0,
      })),
    reference: reference.value,
    hint: limitOf("hint"),
    warning: limitOf("warning"),
    clear: limitOf("clear"),
    hold_minutes: limitOf("hold_minutes"),
    max_age_minutes: limitOf("max_age_minutes"),
    notify: notify.value,
  });

  async function freeId(): Promise<string> {
    if (attempted) return attempted;
    const found = await session.api.get<{ items: { id: string }[] }>("/api/v1/integrations");
    return freeIdOf(slug(title.value) || "batterie", new Set(found.items.map((item) => item.id)));
  }

  async function send(): Promise<string> {
    const id = instance.value;
    if (id !== null) {
      const body = { base_revision: revision.value, changes: { settings: settings() } };
      const answer = await session.api.send<SaveReply>("PATCH", `/api/v1/integrations/${encodeURIComponent(id)}`, body);
      restartNeeded.value = answer.restart_required === true;
      return id;
    }
    attempted = await freeId();
    const added = await session.api.send<SaveReply>("POST", "/api/v1/integrations", {
      base_revision: revision.value,
      integration: { id: attempted, plugin: PLUGIN, title: title.value.trim(), settings: settings() },
    });
    restartNeeded.value = added.restart_required === true;
    return attempted;
  }

  /** Put a problem the platform found at its field; false if it has none here. */
  function mark(issue: Issue): boolean {
    const [part, index] = issue.path.slice(3);
    const message = explainIssue(issue);
    if (part === "batteries" && typeof index === "number") {
      const row = rows.value.filter((one) => one.on)[index];
      if (!row) return false;
      errors.value[row.soc] = message;
      return true;
    }
    const known = MARKED.has(part);
    if (known) errors.value[String(part)] = message;
    return known;
  }

  function refused(error: ApiError): void {
    if (error.code !== "network") attempted = "";
    if (error.code === "stale_revision") {
      // a new group is only added on top: the next try takes the new version
      const active = error.params.active;
      if (!isNew.value) changedElsewhere.value = true;
      else if (typeof active === "number") revision.value = active;
    }
    const issues = issuesOf(error.body);
    const rest = issues.filter((issue) => !mark(issue)).map(explainIssue);
    failure.value = issues.length === 0 ? [explain(error)] : rest;
    if (rest.length < issues.length) failure.value.push(t("battery.editor.gaps"));
  }

  /** Saves and answers with the id of the group; null: it was not saved. */
  async function save(): Promise<string | null> {
    if (busy.value || status.value !== "ready" || changedElsewhere.value || incomplete()) return null;
    const mine = generation;
    busy.value = true;
    try {
      const id = await send();
      if (mine !== generation) return null;
      stored.value = draft();
      return id;
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (mine !== generation) return null;
      if (attempted && error.code === "id_taken") {
        stored.value = draft(); // the answer to an add was lost, and the platform has the group
        return attempted;
      }
      refused(error);
      return null;
    } finally {
      if (mine === generation) busy.value = false;
    }
  }

  return {
    status, instance, isNew, title, rows, wiring, several, strands, reference, references, limits, notify, sending, errors,
    failure, busy, changedElsewhere, restartNeeded, dirty, load, discard: clear, toggle, nameOf, save,
  };
});

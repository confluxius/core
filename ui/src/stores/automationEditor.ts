import { asText } from "../asText";
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { ApiError } from "../api/client";
import type { AutomationRule, AutomationsDoc, AutomationTargets, MasterDoc, OutputItem, OutputsReply } from "../api/types";
import type { DeviceRecord, EntityRecord } from "./devices";
import { emptyForm, fromRule, ruleId, toRule, type RuleForm } from "./ruleForm";
import { useSession } from "./session";

export type Section = "name" | "trigger" | "condition" | "action" | "top";

export interface EditorError {
  code: string;
  section: Section;
  index: number | null;
}

const SECTIONS: Record<string, Section> = {
  name: "name",
  trigger: "trigger",
  condition: "condition",
  action: "action",
};

/**
 * Where an error of the server belongs. The path counts the rules of the whole list
 * (`3.action.1.output`), so only the section and the number after it are of use here.
 */
export function errorTarget(path: string): { section: Section; index: number | null } {
  const parts = path.split(".");
  const section = /^\d+$/.test(parts[0] ?? "") ? SECTIONS[parts[1] ?? ""] : undefined;
  if (!section) return { section: "top", index: null };
  const next = parts[2];
  return { section, index: next !== undefined && /^\d+$/.test(next) ? Number(next) : null };
}

// a copy as JSON: the form is reactive (structuredClone refuses a proxy) and leaves out what is
// undefined, as the saved rule does
// the copy has the type of what was copied: JSON keeps plain data as it is
// eslint-disable-next-line unicorn/prefer-structured-clone, @typescript-eslint/consistent-type-assertions
const copy = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T;

/** The rule that is being edited, what the form needs to know, and the way to save it. */
export const useAutomationEditor = defineStore("automationEditor", () => {
  const session = useSession();
  const form = ref<RuleForm>(emptyForm());
  const original = ref<RuleForm | null>(null);
  const id = ref<string | null>(null);
  const unsupported = ref<AutomationRule | null>(null);
  const fromYaml = ref(false);
  const loaded = ref(false);
  const outputs = ref<OutputItem[]>([]);
  const targets = ref<AutomationTargets>({ notify_available: false, brokers: [] });
  const entities = ref<EntityRecord[]>([]);
  const devices = ref<DeviceRecord[]>([]);
  const hasLocation = ref(true);
  const saving = ref(false);
  const error = ref<EditorError | null>(null);
  const stale = ref(false);
  const revision = ref<number | null>(null);
  const taken = ref<string[]>([]);
  /** The rule was changed by someone else meanwhile: what is shown is their version. */
  const replaced = ref(false);
  /** The latest `open`: an answer that arrives after a later `open` was started is dropped. */
  let ticket = 0;

  const dirty = computed(
    () => original.value !== null && JSON.stringify(form.value) !== JSON.stringify(original.value),
  );

  function take(doc: AutomationsDoc): void {
    revision.value = doc.revision;
    fromYaml.value = doc.from_yaml;
    taken.value = doc.items.map((item) => item.rule.id);
    targets.value = doc.targets ?? { notify_available: false, brokers: [] };
  }

  /** Nothing to edit: no form is left over from the rule before. */
  function nothing(): void {
    form.value = emptyForm();
    original.value = null;
    unsupported.value = null;
    loaded.value = false;
  }

  async function open(ruleId_: string | null): Promise<void> {
    const mine = ++ticket;
    nothing();
    error.value = null;
    stale.value = false;
    replaced.value = false;
    id.value = ruleId_;
    try {
      const [doc, outs, ents, master, devs] = await Promise.all([
        session.api.get<AutomationsDoc>("/api/v1/automations"),
        session.api.get<OutputsReply>("/api/v1/outputs"),
        session.api.get<{ items: EntityRecord[] }>("/api/v1/entities"),
        session.api.get<MasterDoc>("/api/v1/config/master").catch(() => null),
        // only for the names: without them the keys are shown
        session.api.get<{ items: DeviceRecord[] }>("/api/v1/devices").catch(() => null),
      ]);
      if (mine !== ticket) return;
      take(doc);
      outputs.value = outs.items;
      entities.value = ents.items;
      devices.value = devs?.items ?? [];
      const place = master?.sections.location.value;
      // when the master data cannot be read the hint is left out rather than guessed
      hasLocation.value = place ? place.latitude !== null && place.longitude !== null : true;
      if (ruleId_ === null) {
        form.value = emptyForm();
      } else {
        const found = doc.items.find((item) => item.rule.id === ruleId_)?.rule;
        if (!found) {
          error.value = { code: "not_found", section: "top", index: null };
          return;
        }
        const shown = fromRule(found);
        if (shown) form.value = shown;
        else unsupported.value = found;
      }
      original.value = copy(form.value);
      loaded.value = true;
    } catch (error_) {
      if (!(error_ instanceof ApiError)) throw error_;
      if (mine === ticket) error.value = { code: error_.code, section: "top", index: null };
    }
  }

  /**
   * After a stale answer: the entries stay when the stored rule is still the one that was
   * opened; if it was changed or removed meanwhile, a save must not wipe that out.
   */
  function reconcile(doc: AutomationsDoc): void {
    if (id.value === null || original.value === null) return;
    const found = doc.items.find((item) => item.rule.id === id.value)?.rule;
    if (!found) {
      nothing();
      error.value = { code: "not_found", section: "top", index: null };
      return;
    }
    const shown = fromRule(found);
    if (shown === null) {
      unsupported.value = found;
      replaced.value = true;
    } else if (JSON.stringify(shown) !== JSON.stringify(original.value)) {
      form.value = shown;
      original.value = copy(shown);
      replaced.value = true;
    }
  }

  /** What the write of a rule or its removal answers; false when it was refused. */
  async function write(call: () => Promise<unknown>): Promise<boolean> {
    saving.value = true;
    error.value = null;
    stale.value = false;
    replaced.value = false;
    try {
      await call();
      return true;
    } catch (error_) {
      if (!(error_ instanceof ApiError)) throw error_;
      if (error_.code === "stale_revision") {
        stale.value = true;
        try {
          const doc = await session.api.get<AutomationsDoc>("/api/v1/automations");
          take(doc);
          reconcile(doc);
        } catch {
          // the next try reads again
        }
      } else if (error_.code === "invalid_parameter") {
        error.value = { code: error_.code, ...errorTarget(asText(error_.params.name)) };
      } else {
        error.value = { code: error_.code, section: "top", index: null };
      }
      return false;
    } finally {
      saving.value = false;
    }
  }

  async function save(): Promise<boolean> {
    if (fromYaml.value || unsupported.value !== null || !loaded.value) return false;
    const target = id.value ?? ruleId(form.value.name, taken.value);
    return write(() =>
      session.api.send("PUT", `/api/v1/automations/${encodeURIComponent(target)}`, {
        base_revision: revision.value,
        rule: toRule(form.value, target),
      }),
    );
  }

  async function remove(): Promise<boolean> {
    const current = id.value;
    if (fromYaml.value || current === null) return false;
    return write(() =>
      session.api.send("DELETE", `/api/v1/automations/${encodeURIComponent(current)}`, {
        base_revision: revision.value,
      }),
    );
  }

  return {
    form,
    original,
    id,
    unsupported,
    fromYaml,
    loaded,
    outputs,
    targets,
    entities,
    devices,
    hasLocation,
    saving,
    error,
    stale,
    replaced,
    dirty,
    open,
    save,
    remove,
  };
});

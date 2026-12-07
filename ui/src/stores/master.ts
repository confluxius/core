import { defineStore } from "pinia";
import { ref } from "vue";
import { ApiError } from "../api/client";
import type { Issue, MasterDoc, MasterValues } from "../api/types";
import { useSession } from "./session";

export type SaveOutcome =
  | { ok: true; restartRequired: boolean }
  | { ok: false; kind: "stale"; active: number | null; issues: Issue[] }
  | { ok: false; kind: "yaml" | "invalid" | "other"; issues: Issue[]; error?: ApiError };

export const useMaster = defineStore("master", () => {
  const session = useSession();
  const doc = ref<MasterDoc | null>(null);
  const timezones = ref<string[]>([]);

  async function load(): Promise<void> {
    const [master, zones] = await Promise.all([
      session.api.get<MasterDoc>("/api/v1/config/master"),
      session.api.get<{ items: string[] }>("/api/v1/config/timezones"),
    ]);
    doc.value = master;
    timezones.value = zones.items;
  }

  async function save(values: Partial<MasterValues>): Promise<SaveOutcome> {
    try {
      const reply = await session.api.send<{ ok: true; revision: number; restart_required: boolean }>(
        "PUT",
        "/api/v1/config/master",
        { base_revision: doc.value?.revision ?? null, values },
      );
      return { ok: true, restartRequired: reply.restart_required };
    } catch (caught) {
      if (!(caught instanceof ApiError)) throw caught;
      const issues = Array.isArray(caught.body.issues) ? (caught.body.issues as Issue[]) : [];
      if (caught.code === "stale_revision") {
        const active = caught.params.active;
        return { ok: false, kind: "stale", active: typeof active === "number" ? active : null, issues };
      }
      if (caught.code === "section_owned_by_yaml") return { ok: false, kind: "yaml", issues };
      if (caught.code === "invalid") return { ok: false, kind: "invalid", issues };
      return { ok: false, kind: "other", issues, error: caught };
    }
  }

  return { doc, timezones, load, save };
});

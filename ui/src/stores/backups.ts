import { defineStore } from "pinia";
import { ref } from "vue";
import { ApiError } from "../api/client";
import type { BackupDoc, BackupSettingsValues, Issue } from "../api/types";
import { useSession } from "./session";

export type BackupSave =
  | { ok: true; restartRequired: boolean }
  | { ok: false; kind: "stale" }
  | { ok: false; kind: "failed"; error: ApiError; issues: Issue[] };

export const useBackups = defineStore("backups", () => {
  const session = useSession();
  const doc = ref<BackupDoc | null>(null);

  async function load(): Promise<void> {
    doc.value = await session.api.get<BackupDoc>("/api/v1/backups");
  }

  async function start(): Promise<void> {
    await session.api.send("POST", "/api/v1/backups");
  }

  async function save(values: Partial<BackupSettingsValues>): Promise<BackupSave> {
    try {
      const reply = await session.api.send<{ ok: true; restart_required: boolean }>(
        "PUT",
        "/api/v1/backups/settings",
        { base_revision: doc.value?.revision ?? null, values },
      );
      return { ok: true, restartRequired: reply.restart_required };
    } catch (caught) {
      if (!(caught instanceof ApiError)) throw caught;
      if (caught.code === "stale_revision") return { ok: false, kind: "stale" };
      const issues = Array.isArray(caught.body.issues) ? (caught.body.issues as Issue[]) : [];
      return { ok: false, kind: "failed", error: caught, issues };
    }
  }

  /**
   * Save a backup file on this computer. The file is read with the token in the header (a plain
   * link could not carry it, and it must never stand in an address), then handed to the browser.
   */
  async function download(name: string): Promise<void> {
    const headers = session.api.headers();
    let response: Response;
    try {
      response = await fetch(`/api/v1/backups/${encodeURIComponent(name)}`, { headers });
    } catch {
      throw new ApiError(0, "network", {}, "The platform cannot be reached.");
    }
    if (!response.ok) {
      if (response.status === 401 && headers.has("Authorization")) session.expire();
      const found = await response.json().then(
        (body) => body?.error,
        () => undefined,
      );
      const code = typeof found?.code === "string" ? found.code : `http_${response.status}`;
      throw new ApiError(response.status, code, found?.params ?? {}, String(found?.message ?? response.statusText));
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    // the browser may still be reading it right after the click
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  }

  return { doc, load, start, save, download };
});

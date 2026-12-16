import { defineStore } from "pinia";
import { ref } from "vue";
import { ApiError } from "../api/client";
import type { ControlDoc } from "../api/types";
import { useDevices } from "./devices";
import { useMaster } from "./master";
import { useSession } from "./session";

export type ControlOutcome =
  | { ok: true }
  | { ok: false; kind: "stale" | "yaml" | "unavailable" | "other"; offUnsaved: boolean; error?: ApiError };

const REFUSAL_KINDS: Record<string, "stale" | "yaml" | "unavailable"> = {
  stale_revision: "stale",
  section_owned_by_yaml: "yaml",
  config_unavailable: "unavailable",
};

/** The master switch for sending commands to devices. */
export const useControl = defineStore("control", () => {
  const session = useSession();
  const doc = ref<ControlDoc | null>(null);
  /** The platform has no configuration versions (diagnose mode): the switch cannot be read. */
  const unavailable = ref(false);

  async function load(): Promise<void> {
    try {
      doc.value = await session.api.get<ControlDoc>("/api/v1/control");
      unavailable.value = false;
    } catch (error) {
      if (error instanceof ApiError && error.code === "config_unavailable") {
        doc.value = null;
        unavailable.value = true;
      }
    }
  }

  async function set(active: boolean): Promise<ControlOutcome> {
    try {
      const reply = await session.api.send<{ ok: true; revision: number | null }>("PUT", "/api/v1/control", {
        base_revision: doc.value?.revision ?? null,
        active,
      });
      // master data read before the switch must not use the old revision: it would be refused
      const master = useMaster();
      if (master.doc && reply.revision !== null) master.doc.revision = reply.revision;
      await load();
      const devices = useDevices();
      if (devices.loaded) await devices.loadAll().catch(() => undefined);
      return { ok: true };
    } catch (error_) {
      const error = error_ instanceof ApiError ? error_ : undefined;
      const offUnsaved = error?.body.control_off_unsaved === true;
      await load();
      const kind = REFUSAL_KINDS[error?.code ?? ""] ?? "other";
      return { ok: false, kind, offUnsaved, error };
    }
  }

  return { doc, unavailable, load, set };
});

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
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "config_unavailable") {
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
    } catch (caught) {
      const error = caught instanceof ApiError ? caught : undefined;
      const offUnsaved = error?.body.control_off_unsaved === true;
      await load();
      const kind =
        error?.code === "stale_revision"
          ? "stale"
          : error?.code === "section_owned_by_yaml"
            ? "yaml"
            : error?.code === "config_unavailable"
              ? "unavailable"
              : "other";
      return { ok: false, kind, offUnsaved, error };
    }
  }

  return { doc, unavailable, load, set };
});

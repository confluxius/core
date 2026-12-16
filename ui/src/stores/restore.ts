import { defineStore } from "pinia";
import { ref } from "vue";
import type { RestoreStatus } from "../api/types";
import { storedSetupCode } from "../prefs";
import { useSession } from "./session";

const BASE = "/api/v1/restore";

/** The restore of the first setup. The one-time code goes with every request in a header; it
 * is kept for this tab only, so that a reload can go on, and dropped at the end. */
export const useRestore = defineStore("restore", () => {
  const session = useSession();
  const code = ref(storedSetupCode.read() ?? "");

  function remember(value: string): void {
    // a header takes no other characters; a code with them is wrong anyway
    code.value = value.trim().replaceAll(/[^\x20-\x7e]/g, "");
    storedSetupCode.write(code.value);
  }

  function forget(): void {
    code.value = "";
    storedSetupCode.write(null);
  }

  const headers = () => ({ "X-Setup-Code": code.value });

  return {
    code,
    remember,
    forget,
    status: () => session.api.get<RestoreStatus>(BASE, headers()),
    upload: (file: Blob) => session.api.send<RestoreStatus>("PUT", `${BASE}/file`, file, headers()),
    check: (password: string) =>
      session.api.send<RestoreStatus>("POST", `${BASE}/check`, { password }, headers()),
    confirm: () => session.api.send<{ restarting: boolean }>("POST", `${BASE}/confirm`, undefined, headers()),
    discard: () => session.api.send("DELETE", BASE, undefined, headers()),
  };
});

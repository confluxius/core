/** What to say about a refused call that touches export targets. */
import type { ApiError } from "../api/client";
import type { Issue } from "../api/types";
import { t, translateError, translateIssue } from "../text";

/** `server`: the target is a server; where a text speaks of the broker, it has its own. */
export function exportError(caught: ApiError, server = false): string[] {
  if (caught.code === "invalid" && Array.isArray(caught.body.issues)) {
    const lines = (caught.body.issues as Issue[]).map((i) => {
      const shown = translateIssue(i);
      return [shown.message, shown.hint].filter(Boolean).join(" ");
    });
    if (lines.length > 0) return lines;
  }
  // a chosen device the platform no longer knows
  if (caught.code === "invalid_parameter" && String(caught.params.name ?? "").endsWith(".devices")) {
    return [t("exports.error.device_gone")];
  }
  const keys = [...(server ? [`exports.error.server.${caught.code}`] : []), `exports.error.${caught.code}`];
  for (const key of keys) {
    const own = t(key);
    if (own !== key) return [own];
  }
  const other = translateError({ code: caught.code, params: caught.params, message: caught.message });
  return [other || t("error.unknown")];
}

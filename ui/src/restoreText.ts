import { t } from "./text";

/** What applying may report besides the problems of the check: all of it means the file. */
const DAMAGED = ["checksum_mismatch", "integrity_failed", "file_missing", "manifest_invalid"];
const KNOWN = [
  "password_wrong",
  "not_a_backup",
  "version_too_new",
  "schema_too_new",
  "no_space",
  "damaged",
  "restore_failed",
  "already_set_up",
  "platform_running",
];

/** The sentence for why a backup was refused or could not be applied. */
export function problemText(code: string): string {
  const name = DAMAGED.includes(code) ? "damaged" : code;
  return KNOWN.includes(name) ? t(`restore.problem.${name}`) : t("restore.problem.other", { code });
}

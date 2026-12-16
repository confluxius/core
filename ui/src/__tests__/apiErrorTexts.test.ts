import { text } from "./helpers";
import { describe, expect, it } from "vitest";
import { createTranslator } from "../i18n";
import de from "../locales/de.json";
import en from "../locales/en.json";

// the codes the wizard and the edit dialog get back when adding or changing a device
const CODES = [
  "invalid_filter",
  "resource_busy",
  "id_taken",
  "from_yaml",
  "not_found",
  "plugin_unknown",
  "secret_name_invalid",
  "secret_store_unavailable",
];

const BACKUP_CODES = [
  "backup_running",
  "backup_waiting_for_password",
  "backup_target_unusable",
  "backup_key_unreadable",
  "backup_unreadable",
  "backup_unavailable",
  "unknown_backup",
  "backup_target_inside_data",
  "backup_target_missing",
];

const RESTORE_CODES = [
  "restore_pending",
  "restore_busy",
  "restore_nothing",
  "restore_unavailable",
  "too_large",
  "no_space",
  "upload_interrupted",
];

const SUBMISSION_CODES = [
  "unknown_draft",
  "invalid_range",
  "sole_master_required",
  "all_rejected",
  "no_answer",
  "no_sunspec",
  "invalid_facts",
  "document_not_public",
  "file_too_large",
  "too_many_snapshots",
  "too_many_registers",
  "too_many_addresses",
  "connection_differs",
  "invalid_request",
];

describe("texts of the api errors of adding and changing a device", () => {
  it.each([...CODES, ...BACKUP_CODES, ...RESTORE_CODES, ...SUBMISSION_CODES])("%s has its own text in both languages, not the english text of the api", (code) => {
    const api = { code, params: {}, message: "ENGLISH FROM THE API" };
    expect(createTranslator({ de, en }, () => "de").translateError(api)).not.toBe(api.message);
    expect(createTranslator({ de, en }, () => "en").translateError(api)).not.toBe(api.message);
    expect(text(de, `error.${code}`)).not.toBe(text(en, `error.${code}`));
  });
});

/** Checks for data whose type is not known yet: JSON from outside, stored text, an event. */
import type { Issue } from "./api/types";

/** A plain object with text keys; an array is none. */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Whether a text is one of a fixed list of choices. */
export function isOneOf<T extends string>(choices: readonly T[], value: string): value is T {
  return new Set<string>(choices).has(value);
}

/** Texts of a list; anything else in it is left out. */
export function textsOf(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((x): x is string => typeof x === "string") : [];
}

const textOr = (value: unknown): string => (typeof value === "string" ? value : "");

/** The problems a refused request names; a part the platform leaves out has its empty form, so a
 * problem without a code still shows the general text. */
export function issuesOf(body: Record<string, unknown>): Issue[] {
  const raw: unknown = body.issues;
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((item): Issue[] => {
    if (!isRecord(item)) return [];
    const path = Array.isArray(item.path)
      ? item.path.filter((p): p is string | number => typeof p === "string" || typeof p === "number")
      : [];
    const params = isRecord(item.params) ? item.params : {};
    return [{ path, code: textOr(item.code), params, message: textOr(item.message), hint: textOr(item.hint) }];
  });
}

/** A value as text: text as it is, numbers and truth values as written, null and undefined as
 * nothing, anything else as JSON (never "[object Object]"). */
export function asText(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean" || typeof value === "bigint") return String(value);
  if (value === null || value === undefined) return "";
  return JSON.stringify(value) ?? "";
}

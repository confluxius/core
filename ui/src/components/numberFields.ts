import type { SetupField } from "../api/types";

/** At most this far apart, the bounds of a whole number are offered as a list. */
const LIST_SPAN = 4;

/** One dot before exactly three digits: in German that looks like a thousands dot. */
const LIKE_THOUSANDS = /^[+-]?[1-9]\d{0,2}\.\d{3}$/;

/** Whether a decimal entry could be meant as another number than it is read as. */
export function looksLikeThousands(text: string): boolean {
  return LIKE_THOUSANDS.test(text.trim());
}

/** The values of a whole number field with few possible ones; null: it is typed. */
export function rangeChoices(field: SetupField): number[] | null {
  const { kind, minimum, maximum } = field;
  if (kind !== "integer" || minimum === null || maximum === null) return null;
  if (!Number.isInteger(minimum) || !Number.isInteger(maximum)) return null;
  const span = maximum - minimum;
  if (span < 0 || span > LIST_SPAN) return null;
  return Array.from({ length: span + 1 }, (_, i) => minimum + i);
}

type NumberProblem = { key: string; params: Record<string, number> };

const problem = (key: string, params: Record<string, number> = {}): NumberProblem => ({
  key: `form.number.${key}`,
  params,
});

/** A number outside the bounds of its field; null when it is inside (or there are none). */
function rangeProblem(value: number, minimum: number | null, maximum: number | null): NumberProblem | null {
  if (minimum !== null && maximum !== null) {
    return value >= minimum && value <= maximum ? null : problem("between", { minimum, maximum });
  }
  if (minimum !== null) return value >= minimum ? null : problem("at_least", { minimum });
  if (maximum !== null) return value <= maximum ? null : problem("at_most", { maximum });
  return null;
}

/** What is wrong with the entry of a number field, as a text key and the bounds to name in it.
 * Only a hint: what counts is the check of the platform. */
export function numberProblem(
  field: SetupField,
  value: unknown,
): NumberProblem | null {
  if (field.kind !== "integer" && field.kind !== "number") return null;
  if (value === undefined || value === null) return null;
  if (typeof value !== "number") {
    // "5.000" in a whole number field is kept as typed
    const numeric = typeof value === "string" && Number.isFinite(Number(value.trim().replace(",", ".")));
    return problem(numeric && field.kind === "integer" ? "whole" : "not_a_number");
  }
  if (field.kind === "integer" && !Number.isInteger(value)) return problem("whole");
  return rangeProblem(value, field.minimum, field.maximum);
}

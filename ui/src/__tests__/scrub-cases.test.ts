import { describe, expect, it } from "vitest";

import cases from "../../../tests/fixtures/scrub_cases.json";
import { scrub } from "../profileReport";

// The same file is read by tests/unit/test_submission_text.py: the two rule sets must not drift.
describe("scrub, shared cases with the submission rules", () => {
  it.each(cases)("$in", (c) => {
    expect(scrub(c.in, c.version)).toBe(c.out);
  });
});

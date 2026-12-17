import { describe, expect, it } from "vitest";
import type { SetupField } from "../api/types";
import { visibleFields } from "../components/fieldVisibility";

function field(name: string, visible_when: Record<string, unknown> | null = null): SetupField {
  return {
    name,
    kind: "boolean",
    label: name,
    help: "",
    required: false,
    secret: false,
    default: false,
    minimum: null,
    maximum: null,
    choices: [],
    visible_when,
  };
}

describe("visibleFields", () => {
  const fields = [field("two"), field("three", { two: true }), field("three_kwp", { three: true })];

  it("a field whose condition points at a hidden field is hidden too, as the server rules", () => {
    const names = visibleFields(fields, { two: false, three: true }).map((f) => f.name);

    expect(names).toEqual(["two"]);
  });

  it("shows the chain when every step is ticked", () => {
    const names = visibleFields(fields, { two: true, three: true }).map((f) => f.name);

    expect(names).toEqual(["two", "three", "three_kwp"]);
  });
});

describe("visibleFields across form steps", () => {
  it("a condition on a field of another step looks at its value only", () => {
    const later = [field("retention", { version: 1 })];

    expect(visibleFields(later, { version: 1 }).map((f) => f.name)).toEqual(["retention"]);
    expect(visibleFields(later, { version: 2 }).map((f) => f.name)).toEqual([]);
  });
});

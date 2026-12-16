import { describe, expect, it } from "vitest";
import type { OutputLimits } from "../api/types";
import { refusalOf, stepsOf, type ValueControl } from "../stores/outputView";

const number = (min: string, max: string, step: string | null): ValueControl => ({
  entityId: "e", kind: "number", options: [], min, max, step, unit: null, value: null, texts: {},
});
const lim = (extra: Partial<OutputLimits>): OutputLimits => ({
  minimum: "0", maximum: "10", step: "1", values: [], unit: null, ...extra,
});

describe("refusalOf", () => {
  it("accepts a value on the step without rounding errors", () => {
    expect(refusalOf(number("0", "1", "0.1"), "0.3")).toBeNull();
    expect(refusalOf(number("0", "10", "1"), "4")).toBeNull();
    expect(refusalOf(number("-5", "5", "0.5"), "-2.5")).toBeNull();
  });

  it("refuses a value that is not exactly on the step", () => {
    expect(refusalOf(number("0", "10", "1"), "3.0000001")).toBe("step");
    expect(refusalOf(number("0", "10", "2"), "3")).toBe("step");
  });

  it("refuses text that is not a plain decimal", () => {
    for (const text of ["1e1", "0x10", " 5 ", "", "abc", "5.", ".5", "+5"]) {
      expect(refusalOf(number("0", "100", null), text), text).toBe("number");
    }
  });

  it("refuses a value outside the limits", () => {
    expect(refusalOf(number("0", "100", null), "101")).toBe("range");
    expect(refusalOf(number("0", "100", null), "-1")).toBe("range");
  });

  it("refuses a value that is not in the list", () => {
    const choice: ValueControl = {
      ...number("0", "5", null),
      kind: "choice",
      options: [{ value: "0", label: "Aus" }, { value: "5", label: "Ein" }],
    };
    expect(refusalOf(choice, "5")).toBeNull();
    expect(refusalOf(choice, "3")).toBe("values");
  });
});

describe("stepsOf", () => {
  it("lists every step", () => {
    expect(stepsOf(lim({ maximum: "2" }))).toEqual(["0", "1", "2"]);
    expect(stepsOf(lim({ maximum: "0.3", step: "0.1" }))).toEqual(["0.0", "0.1", "0.2", "0.3"]);
  });

  it("gives no list above 50 steps", () => {
    expect(stepsOf(lim({ maximum: "49" }))).toHaveLength(50);
    expect(stepsOf(lim({ maximum: "50" }))).toEqual([]);
  });

  it("takes the listed values as they are", () => {
    expect(stepsOf(lim({ values: ["0", "5", "7"] }))).toEqual(["0", "5", "7"]);
  });
});

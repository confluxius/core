import { describe, expect, it } from "vitest";
import { checkedOf, setValueOf, fieldValue } from "../eventTarget";
import { isOneOf, isRecord, issuesOf, textsOf } from "../guards";

describe("checks for data of unknown type", () => {
  it("knows a plain object", () => {
    expect(isRecord({ a: 1 })).toBe(true);
    expect(isRecord([])).toBe(false);
    expect(isRecord(null)).toBe(false);
    expect(isRecord("x")).toBe(false);
  });

  it("knows the choices of a list", () => {
    const levels = ["DEBUG", "INFO"] as const;
    expect(isOneOf(levels, "INFO")).toBe(true);
    expect(isOneOf(levels, "info")).toBe(false);
  });

  it("keeps only the texts of a list", () => {
    expect(textsOf(["a", 1, "b", null])).toEqual(["a", "b"]);
    expect(textsOf("a")).toEqual([]);
  });

  it("reads the problems, with empty parts where the platform leaves them out", () => {
    const body = {
      issues: [
        { path: ["a", 0], code: "required", message: "m" },
        { path: ["b"], code: "x", params: { n: 1 }, message: "n", hint: "h" },
        { code: "no_path" },
        "nonsense",
      ],
    };
    expect(issuesOf(body)).toEqual([
      { path: ["a", 0], code: "required", params: {}, message: "m", hint: "" },
      { path: ["b"], code: "x", params: { n: 1 }, message: "n", hint: "h" },
      { path: [], code: "no_path", params: {}, message: "", hint: "" },
    ]);
    expect(issuesOf({})).toEqual([]);
  });
});

describe("what a form field says in an event", () => {
  it("reads input, select and textarea", () => {
    for (const tag of ["input", "select", "textarea"] as const) {
      const field = document.createElement(tag);
      if (field instanceof HTMLSelectElement) field.append(new Option("x", "x"));
      field.value = "x";
      const event = new Event("input");
      field.addEventListener("input", (e) => expect(fieldValue(e)).toBe("x"));
      field.dispatchEvent(event);
    }
  });

  it("is empty or false without a field, and sets the text back", () => {
    const event = new Event("change");
    expect(fieldValue(event)).toBe("");
    expect(checkedOf(event)).toBe(false);
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = true;
    box.addEventListener("change", (e) => {
      expect(checkedOf(e)).toBe(true);
      setValueOf(e, "y");
    });
    box.dispatchEvent(new Event("change"));
    expect(box.value).toBe("y");
  });
});

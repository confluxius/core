import { describe, expect, it } from "vitest";
import { groupTitle } from "../stores/devices";

describe("the group of the Eastron meters", () => {
  it("has a heading of its own", () => {
    expect(groupTitle("eastron")).toBe("Eastron");
  });
});

import { describe, expect, it } from "vitest";
import { t } from "../text";

describe("the class of the power factor", () => {
  it("has a name in the editor of computed values", () => {
    expect(t("computed.class.power_factor")).toBe("Leistungsfaktor");
  });
});

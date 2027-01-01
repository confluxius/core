import { beforeEach, describe, expect, it } from "vitest";
import { shownValue } from "../components/shownValue";
import type { DisplayValue } from "../stores/display";
import { language } from "../text";

const volts = (text: string, unit = "V"): DisplayValue => ({
  key: "cell_1",
  name: "Zelle 1",
  text,
  unit,
  state: "ok",
  incomplete: false,
  kind: "number",
});

describe("a small voltage", () => {
  beforeEach(() => {
    language.value = "de";
  });

  it("keeps the millivolts that tell the cells of a battery apart", () => {
    expect(shownValue(volts("3.292"))).toBe("3,292 V");
    expect(shownValue(volts("0.001"))).toBe("0,001 V");
  });

  it("leaves larger voltages and other units at two places", () => {
    expect(shownValue(volts("26.334"))).toBe("26,33 V");
    expect(shownValue(volts("230.126"))).toBe("230,13 V");
    expect(shownValue(volts("3.292", "A"))).toBe("3,29 A");
  });
});

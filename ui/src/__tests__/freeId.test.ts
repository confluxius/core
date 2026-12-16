import { describe, expect, it } from "vitest";
import { freeIdOf } from "../stores/wizard";

describe("a free id", () => {
  it("is the wanted one when it is free", () => {
    expect(freeIdOf("zaehler", new Set())).toBe("zaehler");
  });

  it("takes the first free number from 2 on", () => {
    expect(freeIdOf("zaehler", new Set(["zaehler"]))).toBe("zaehler_2");
    expect(freeIdOf("zaehler", new Set(["zaehler", "zaehler_2", "zaehler_3"]))).toBe("zaehler_4");
  });
});

describe("underscores at the edges", () => {
  it("are cut off, inner ones stay", async () => {
    const { trimUnderscores } = await import("../idText");
    expect(trimUnderscores("__a_b__")).toBe("a_b");
    expect(trimUnderscores("___")).toBe("");
    expect(trimUnderscores("ab")).toBe("ab");
    expect(trimUnderscores("_".repeat(50_000) + "x")).toBe("x");
  });
});

describe("the line among the defaults of a profile", () => {
  it("takes only the settings of a serial line, each of its type", async () => {
    const { lineOf } = await import("../stores/wizard");
    expect(lineOf({ baudrate: 9600, bytesize: 8, parity: "E", stopbits: 1, address: 3, adapter: "modbus_rtu" })).toEqual({
      baudrate: 9600, bytesize: 8, parity: "E", stopbits: 1, adapter: "modbus_rtu",
    });
    expect(lineOf({ baudrate: "9600", timeout: 2 })).toEqual({});
  });
});

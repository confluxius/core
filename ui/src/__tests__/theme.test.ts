import { afterEach, describe, expect, it, vi } from "vitest";
import { applyChoice, loadChoice, saveChoice } from "../theme";

afterEach(() => {
  localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
  vi.restoreAllMocks();
});

describe("theme", () => {
  it("choice defaults to auto", () => {
    expect(loadChoice()).toBe("auto");
  });

  it("saves and applies dark", () => {
    saveChoice("dark");
    applyChoice(loadChoice());
    expect(loadChoice()).toBe("dark");
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  });

  it("auto removes data-theme", () => {
    applyChoice("light");
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
    applyChoice("auto");
    expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
  });

  it("ignores a stored value it does not know", () => {
    localStorage.setItem("confluxius.theme", "purple");
    expect(loadChoice()).toBe("auto");
  });

  it("survives a storage that throws", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(loadChoice()).toBe("auto");
    expect(() => saveChoice("dark")).not.toThrow();
    applyChoice("dark");
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  });
});

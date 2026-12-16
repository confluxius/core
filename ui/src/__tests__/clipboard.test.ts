import { instance } from "./helpers";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { copyText } from "../clipboard";

/** What `execCommand("copy")` found selected. */
let copied: string[] = [];
let button: HTMLButtonElement;

function secure(writeText: ((text: string) => Promise<void>) | null): void {
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: writeText ? { writeText } : undefined,
  });
}

function oldWay(result: () => boolean) {
  const exec = vi.fn((command: string) => {
    const area = instance(document.activeElement, HTMLTextAreaElement);
    if (command === "copy") copied.push(area.value.slice(area.selectionStart, area.selectionEnd));
    return result();
  });
  Object.defineProperty(document, "execCommand", { configurable: true, value: exec });
  return exec;
}

beforeEach(() => {
  copied = [];
  button = document.body.appendChild(document.createElement("button"));
  button.focus();
});
afterEach(() => {
  button.remove();
  Reflect.deleteProperty(navigator, "clipboard");
  Reflect.deleteProperty(document, "execCommand");
});

describe("copying a text", () => {
  it("uses the clipboard of a secure page", async () => {
    const write = vi.fn(async () => undefined);
    secure(write);
    const exec = oldWay(() => true);
    expect(await copyText("sensor.a")).toBe(true);
    expect(write).toHaveBeenCalledWith("sensor.a");
    expect(exec).not.toHaveBeenCalled();
  });

  it("without it copies the old way and leaves the page as it was", async () => {
    secure(null);
    oldWay(() => true);
    expect(await copyText("sensor.a")).toBe(true);
    expect(copied).toEqual(["sensor.a"]);
    expect(document.querySelector("textarea")).toBeNull();
    expect(document.activeElement).toBe(button);
  });

  // iOS selects nothing in a read-only field with select() alone
  it("selects the whole text by its range too", async () => {
    secure(null);
    oldWay(() => true);
    const range = vi.spyOn(HTMLTextAreaElement.prototype, "setSelectionRange");
    expect(await copyText("sensor.a")).toBe(true);
    expect(range).toHaveBeenCalledWith(0, "sensor.a".length);
    range.mockRestore();
  });

  it("falls back when the clipboard refuses", async () => {
    secure(async () => {
      throw new Error("denied");
    });
    oldWay(() => true);
    expect(await copyText("sensor.a")).toBe(true);
    expect(copied).toEqual(["sensor.a"]);
  });

  it.each([
    ["it says no", () => false],
    [
      "it fails",
      () => {
        throw new Error("not allowed");
      },
    ],
  ])("says no when nothing was copied: %s", async (_name, result) => {
    secure(null);
    oldWay(result);
    expect(await copyText("sensor.a")).toBe(false);
    expect(document.querySelector("textarea")).toBeNull();
    expect(document.activeElement).toBe(button);
  });

  it("says no when the browser has no way at all", async () => {
    secure(null);
    expect(await copyText("sensor.a")).toBe(false);
    expect(document.querySelector("textarea")).toBeNull();
  });
});

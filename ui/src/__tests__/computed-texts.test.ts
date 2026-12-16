import { defined } from "./helpers";
import { describe, expect, it } from "vitest";
import de from "../locales/de.json";
import en from "../locales/en.json";

const german: Record<string, string> = de;
const english: Record<string, string> = en;
const ofTheEditor = (key: string) => key.startsWith("computed.") || key.startsWith("devices.value.incomplete");
const placeholders = (text: string) => (text.match(/\{\w+\}/g) ?? []).sort();

describe("the texts of the editor", () => {
  it("every text of the editor exists in both languages, with the same placeholders", () => {
    const keys = [...new Set([...Object.keys(german), ...Object.keys(english)])].filter(ofTheEditor);
    expect(keys.length).toBeGreaterThan(90);
    for (const key of keys) {
      expect(german[key], `de ${key}`).toBeTruthy();
      expect(english[key], `en ${key}`).toBeTruthy();
      expect(placeholders(defined(english[key])), key).toEqual(placeholders(defined(german[key])));
    }
  });
});

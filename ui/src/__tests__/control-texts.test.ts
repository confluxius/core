import { describe, expect, it } from "vitest";
import de from "../locales/de.json";
import en from "../locales/en.json";
import { KNOWN_REASONS } from "../stores/commandState";

const PREFIXES = ["command.", "control.", "outputs.", "commandlog.", "confirm."];
const deKeys = de as Record<string, string>;
const enKeys = en as Record<string, string>;

function ours(catalog: Record<string, string>): string[] {
  return Object.keys(catalog).filter((k) => PREFIXES.some((p) => k.startsWith(p)));
}

describe("texts of the control part", () => {
  it("every key of ours is in both languages and not empty", () => {
    const keys = new Set([...ours(deKeys), ...ours(enKeys)]);
    expect(keys.size).toBeGreaterThan(0);
    for (const key of keys) {
      expect(deKeys[key], `de ${key}`).toBeTruthy();
      expect(enKeys[key], `en ${key}`).toBeTruthy();
    }
  });

  it("every known reason has a text in both languages", () => {
    for (const code of KNOWN_REASONS) {
      expect(deKeys[`command.reason.${code}`], `de ${code}`).toBeTruthy();
      expect(enKeys[`command.reason.${code}`], `en ${code}`).toBeTruthy();
    }
  });

  it("every state, action and origin has a text in both languages", () => {
    const states = [
      "requested", "validated", "queued", "sent", "pending_confirmation",
      "confirmed", "unconfirmed", "failed", "rejected", "unknown",
    ];
    const actions = ["state_on", "state_off", "level", "position", "up", "down", "stop", "pulse"];
    for (const s of states) {
      expect(deKeys[`command.state.${s}`], `de ${s}`).toBeTruthy();
      expect(enKeys[`command.state.${s}`], `en ${s}`).toBeTruthy();
    }
    for (const a of actions) {
      expect(deKeys[`command.action.${a}`], `de ${a}`).toBeTruthy();
      expect(enKeys[`command.action.${a}`], `en ${a}`).toBeTruthy();
    }
    for (const o of ["user", "automation", "optimization"]) {
      expect(deKeys[`command.origin.${o}`], `de ${o}`).toBeTruthy();
      expect(enKeys[`command.origin.${o}`], `en ${o}`).toBeTruthy();
    }
  });
});

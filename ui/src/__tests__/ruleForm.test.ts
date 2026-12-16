import { defined } from "./helpers";
import { describe, expect, it } from "vitest";
import type { AutomationRule } from "../api/types";
import { emptyForm, fromRule, ruleId, toRule } from "../stores/ruleForm";

const action = { output: { device: "shelly:aa", output: "relay_0", do: "on" } };
const base = (extra: Partial<AutomationRule> = {}): AutomationRule => ({
  id: "r",
  name: "R",
  enabled: true,
  min_interval_seconds: 60,
  trigger: [{ time: { at: "07:00" } }],
  action: [action],
  ...extra,
});

function roundTrip(rule: AutomationRule): AutomationRule {
  const form = fromRule(rule);
  expect(form).not.toBeNull();
  return toRule(defined(form), rule.id);
}

describe("round trip", () => {
  const triggers: AutomationRule["trigger"][] = [
    [{ time: { at: "07:00" } }],
    [{ time: { at: "22:30", days: ["mo", "fr"] } }],
    [{ sun: { event: "sunset", offset_minutes: 0 } }],
    [{ sun: { event: "sunrise", offset_minutes: -30 } }],
    [{ value: { entity: "a", above: 5 } }],
    [{ value: { entity: "a", below: 2.5, for_minutes: 10 } }],
    [{ value: { entity: "a", equals: 3 } }],
    [{ value: { entity: "a", equals: "auto" } }],
  ];
  for (const trigger of triggers) {
    it(`a trigger comes back unchanged: ${JSON.stringify(trigger)}`, () => {
      expect(roundTrip(base({ trigger }))).toEqual(base({ trigger }));
    });
  }

  const conditions: unknown[] = [
    { value: { entity: "a", below: 400 } },
    { time_between: { from: "20:00", to: "06:00" } },
    { sun: { is: "night" } },
    { not: { sun: { is: "day" } } },
    { all: [{ value: { entity: "a", above: 1 } }, { not: { time_between: { from: "1:00", to: "2:00" } } }] },
  ];
  it.each(conditions)("every kind of condition comes back unchanged: %j", (condition) => {
    const rule = base({ condition });
    const back = roundTrip(rule);
    // a one-item list is written as the item itself
    expect(back).toEqual(rule);
  });

  it("actions with and without a value", () => {
    const actions = [
      action,
      { output: { device: "d", output: "o", do: "position", value: 40 } },
    ];
    expect(roundTrip(base({ action: actions }))).toEqual(base({ action: actions }));
  });

  it("fills the defaults the file may leave out", () => {
    const bare: AutomationRule = { id: "r", name: "R", trigger: [{ time: { at: "07:00" } }], action: [action] };
    expect(roundTrip(bare)).toEqual(base());
  });
});

describe("the condition key", () => {
  const form = () => ({ ...emptyForm(), name: "R", actions: [{ device: "d", output: "o", do: "on", value: null }] });
  it("is absent without conditions", () => {
    expect("condition" in toRule(form(), "r")).toBe(false);
  });
  it("is the item itself for one condition, all for several, not for a negated one", () => {
    const f = form();
    f.conditions = [{ kind: "sun_is", is: "night", negate: false }];
    expect(toRule(f, "r").condition).toEqual({ sun: { is: "night" } });
    f.conditions = [
      { kind: "sun_is", is: "night", negate: true },
      { kind: "between", from: "08:00", to: "18:00", negate: false },
    ];
    expect(toRule(f, "r").condition).toEqual({
      all: [{ not: { sun: { is: "night" } } }, { time_between: { from: "08:00", to: "18:00" } }],
    });
  });
  it("writes equals with a numeric text as a number and other text as text", () => {
    const f = form();
    f.conditions = [
      { kind: "value", entity: "a", op: "equals", limit: "5", negate: false },
      { kind: "value", entity: "b", op: "equals", limit: "auto", negate: false },
    ];
    expect(toRule(f, "r").condition).toEqual({
      all: [{ value: { entity: "a", equals: 5 } }, { value: { entity: "b", equals: "auto" } }],
    });
  });
});

describe("a rule the editor cannot show", () => {
  const cannot: [string, Partial<AutomationRule> & Record<string, unknown>][] = [
    ["all inside all", { condition: { all: [{ all: [{ sun: { is: "day" } }] }] } }],
    ["any", { condition: { any: [{ sun: { is: "day" } }] } }],
    ["not over all", { condition: { not: { all: [{ sun: { is: "day" } }] } } }],
    ["an unknown key in a trigger", { trigger: [{ time: { at: "07:00", zone: "x" } }] }],
    ["an unknown kind of trigger", { trigger: [{ mqtt: { topic: "x" } }] }],
    ["equals with a numeric text", { trigger: [{ value: { entity: "a", equals: "5" } }] }],
    ["an unknown key in an action", { action: [{ output: { device: "d", output: "o", do: "on", wait: 3 } }] }],
    ["an unknown key of the rule", { note: "x" }],
  ];
  it.each(cannot)("%s gives null", (_name, change) => {
    expect(fromRule({ ...base(), ...change })).toBeNull();
  });
});

describe("the id of a rule", () => {
  it("is made from the name", () => {
    expect(ruleId("Rollladen abends schließen", [])).toBe("rollladen_abends_schliessen");
    expect(ruleId("Süß & Öl", [])).toBe("suess_oel");
  });
  it("is regel when nothing usable is left, and counts up on a clash", () => {
    expect(ruleId("!!!", [])).toBe("regel");
    expect(ruleId("!!!", ["regel"])).toBe("regel_2");
    expect(ruleId("!!!", ["regel", "regel_2"])).toBe("regel_3");
  });
  it("stays within 64 characters, also with a suffix", () => {
    const long = "a".repeat(100);
    expect(ruleId(long, []).length).toBeLessThanOrEqual(64);
    const taken = [ruleId(long, [])];
    const next = ruleId(long, taken);
    expect(next.length).toBeLessThanOrEqual(64);
    expect(next).not.toBe(taken[0]);
    expect(next).toMatch(/^[a-z0-9_]+$/);
  });
});

describe("what the review found", () => {
  it("equals with a decimal comma or a trailing zero is written as a number", () => {
    const f = { ...emptyForm(), name: "R", actions: [{ device: "d", output: "o", do: "on", value: null }] };
    f.conditions = [
      { kind: "value", entity: "a", op: "equals", limit: "2,5", negate: false },
      { kind: "value", entity: "b", op: "equals", limit: "5.0", negate: false },
      { kind: "value", entity: "c", op: "equals", limit: " 7 ", negate: false },
    ];
    expect(toRule(f, "r").condition).toEqual({
      all: [{ value: { entity: "a", equals: 2.5 } }, { value: { entity: "b", equals: 5 } }, { value: { entity: "c", equals: 7 } }],
    });
  });

  it("a stored text that looks like a number cannot be shown", () => {
    const rule: AutomationRule = { id: "r", name: "R", trigger: [{ value: { entity: "a", equals: "2.5" } }], action: [action] };
    expect(fromRule(rule)).toBeNull();
  });

  it("the id neu is never given, because that address is the new-rule page", () => {
    expect(ruleId("Neu", [])).toBe("neu_2");
    expect(ruleId("neu", ["neu_2"])).toBe("neu_3");
  });
});

describe("the small things of the review", () => {
  it("a condition that is null counts as no condition", () => {
    const rule: AutomationRule = { ...base(), condition: null };
    const form = fromRule(rule);
    expect(form).not.toBeNull();
    expect("condition" in toRule(defined(form), "r")).toBe(false);
  });

  it("a whole number the browser cannot hold exactly is not shown for editing", () => {
    const rule: AutomationRule = {
      id: "r",
      name: "R",
      // eslint-disable-next-line no-loss-of-precision -- the lost precision is what this test is about
      trigger: [{ value: { entity: "a", above: 12345678901234567890 } }],
      action: [action],
    };
    expect(fromRule(rule)).toBeNull();
  });
});

import { defined } from "./helpers";
import { describe, expect, it } from "vitest";
import {
  copyValue,
  fromStored,
  gaps,
  isLocked,
  needsJumpWarning,
  newValue,
  nextInputName,
  ownUid,
  parseNumber,
  randomId,
  readersOf,
  rekey,
  toSettings,
  type ValueDraft,
} from "../stores/computedDraft";

const stored = [
  {
    key: "pv",
    name: "PV gesamt",
    measurement_class: "power",
    unit: "W",
    value_behavior: "measurement",
    formula: "a + b",
    note: "kept",
    inputs: [
      { name: "a", source: "u:a", replacement: 0, extra: "kept too" },
      { name: "b", source: "u:b" },
    ],
  },
];

function value(patch: Partial<ValueDraft> = {}): ValueDraft {
  return {
    key: "v",
    name: "Wert",
    measurement_class: "other",
    unit: "",
    value_behavior: "measurement",
    formula: "a",
    inputs: [{ name: "a", source: "u:a", replacement: "", rest: {} }],
    rest: {},
    ...patch,
  };
}
const input = (name: string, source: string, replacement = "") => ({ name, source, replacement, rest: {} });

describe("stored values", () => {
  it("come back unchanged, also what the editor does not show", () => {
    expect(toSettings(fromStored(stored))).toEqual(stored);
  });

  it("get the defaults of the platform for what they leave out", () => {
    const [one] = toSettings(fromStored([{ key: "k", name: "N", formula: "1" }]));
    expect(one).toEqual({
      key: "k",
      name: "N",
      measurement_class: "other",
      unit: "",
      value_behavior: "measurement",
      formula: "1",
      inputs: [],
    });
  });
});

describe("a typed replacement", () => {
  const inputs = (replacement: string) => defined(toSettings([value({ inputs: [input("a", "u:a", replacement)] })])[0]).inputs;

  it("is a number, with a comma or a point", () => {
    expect(inputs("2,5")).toEqual([{ name: "a", source: "u:a", replacement: 2.5 }]);
    expect(inputs(" -3.25 ")).toEqual([{ name: "a", source: "u:a", replacement: -3.25 }]);
    expect(inputs("")).toEqual([{ name: "a", source: "u:a" }]);
    expect(parseNumber("1 000")).toBeNull();
    expect(parseNumber("0x10")).toBeNull();
    expect(parseNumber("Infinity")).toBeNull();
  });

  it("that is no number is a gap, never silently dropped", () => {
    const bad = value({ inputs: [input("a", "u:a", "abc")] });
    expect(gaps(bad)).toEqual([{ field: "inputs", input: 0, code: "bad_number" }]);
  });

  it("keeps an input the formula does not use", () => {
    const two = value({ inputs: [input("a", "u:a"), input("b", "u:b", "1")] });
    expect(defined(toSettings([two])[0]).inputs).toHaveLength(2);
  });
});

describe("keys", () => {
  it("are valid and not sequential", () => {
    const a = newValue().key;
    const b = newValue().key;
    expect(a).toMatch(/^w[a-z0-9]{8}$/);
    expect(b).not.toBe(a);
    expect(randomId("berechnet_", 6)).toMatch(/^berechnet_[a-z0-9]{6}$/);
  });

  it("of new values change with their readers, stored ones stay", () => {
    const reading = (key: string, source: string) => value({ key, inputs: [input("a", source)] });
    const draft = [reading("old", ownUid("g", "new")), reading("new", "u:a"), reading("other", ownUid("g", "new"))];
    const renewed = rekey(draft, "g", new Set(["old"]));
    expect(defined(renewed[0]).key).toBe("old");
    const key = defined(renewed[1]).key;
    expect(key).not.toBe("new");
    expect(defined(renewed[2]).key).not.toBe("other");
    expect(defined(defined(renewed[0]).inputs[0]).source).toBe(ownUid("g", key));
    expect(defined(defined(renewed[2]).inputs[0]).source).toBe(ownUid("g", key));
    expect(defined(draft[1]).key).toBe("new"); // the given draft is not changed
  });

  it("a copy has its own key, the same inputs and formula", () => {
    const original = defined(fromStored(stored)[0]);
    const copy = copyValue(original, "PV gesamt (Kopie)");
    expect(copy.key).not.toBe(original.key);
    expect(copy.name).toBe("PV gesamt (Kopie)");
    expect(copy.formula).toBe(original.formula);
    expect(copy.inputs).toEqual(original.inputs);
    defined(copy.inputs[0]).name = "z";
    expect(defined(original.inputs[0]).name).toBe("a");
  });
});

describe("short names", () => {
  const named = (...names: string[]) => names.map((name) => input(name, ""));

  it("skip taken ones", () => {
    expect(nextInputName([])).toBe("a");
    expect(nextInputName(named("a", "b", "d"))).toBe("c");
    expect(nextInputName(named(..."abcdefghijklmnopqrstuvwxyz".split("")))).toBe("a1");
  });
});

describe("gaps of a card", () => {
  it("are what the schema of the plugin refuses", () => {
    const bad = value({
      name: " ",
      formula: "a".repeat(201),
      inputs: [input("A", "u:a"), input("b", "")],
    });
    expect(gaps(bad)).toEqual([
      { field: "name", input: null, code: "required" },
      { field: "formula", input: null, code: "too_long" },
      { field: "inputs", input: 0, code: "bad_name" },
      { field: "inputs", input: 1, code: "no_source" },
    ]);
    expect(gaps(value({ name: "x".repeat(101) }))).toEqual([{ field: "name", input: null, code: "too_long" }]);
    expect(gaps(value({ formula: "" }))).toEqual([{ field: "formula", input: null, code: "required" }]);
    expect(gaps(value())).toEqual([]);
  });
});

describe("what is fixed", () => {
  const saved = new Set(["v"]);

  it("a stored value the platform never created is not locked", () => {
    expect(isLocked("v", "g", saved, new Set())).toBe(false);
    expect(isLocked("v", "g", saved, new Set([ownUid("g", "v")]))).toBe(true);
    expect(isLocked("n", "g", saved, new Set([ownUid("g", "n")]))).toBe(false);
  });

  it("the readers of a value are named", () => {
    const draft = [value({ key: "x" }), value({ key: "y", inputs: [input("a", ownUid("g", "x"))] })];
    expect(readersOf(draft, "g", "x").map((v) => v.key)).toEqual(["y"]);
  });

  it("a changed stored counter warns of a jump", () => {
    const counter = value({ value_behavior: "total_increasing" });
    const formula = { ...counter, formula: "a * 2" };
    const source = { ...counter, inputs: [input("a", "u:z")] };
    expect(needsJumpWarning(formula, counter, true)).toBe(true);
    expect(needsJumpWarning(source, counter, true)).toBe(true);
    expect(needsJumpWarning({ ...counter, name: "Neu" }, counter, true)).toBe(false);
    expect(needsJumpWarning(formula, counter, false)).toBe(false);
    expect(needsJumpWarning({ ...value(), formula: "a * 2" }, value(), true)).toBe(false);
  });
});

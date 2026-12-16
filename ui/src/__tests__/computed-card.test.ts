import { control, defined, instance } from "./helpers";
import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { CatalogReply, Finding, Preview } from "../api/types";
import ValueCard from "../components/computed/ValueCard.vue";
import type { CardResult } from "../stores/computedCheck";
import type { ValueDraft } from "../stores/computedDraft";
import type { SourceOption } from "../stores/computedSources";
import { language } from "../text";

const CATALOG: CatalogReply = {
  measurement_classes: [
    { key: "power", units: ["W", "kW"], counter: false },
    { key: "energy", units: ["Wh", "kWh"], counter: true },
    { key: "other", units: null, counter: true },
  ],
  units: ["W", "kW", "Wh", "kWh", "V"],
};
const SOURCES: SourceOption[] = [
  { uid: "u:a", device: "WR1", name: "Leistung", value: "2100", unit: "W", own: false },
  { uid: "u:b", device: "WR2", name: "Leistung", value: null, unit: "W", own: false },
];

const input = (name: string, source: string, replacement = "") => ({ name, source, replacement, rest: {} });
function value(patch: Partial<ValueDraft> = {}): ValueDraft {
  return {
    key: "v", name: "PV gesamt", measurement_class: "power", unit: "W", value_behavior: "measurement",
    formula: "a + b", inputs: [input("a", "u:a"), input("b", "u:b")], rest: {}, ...patch,
  };
}
const finding = (patch: Partial<Finding & { inputRow: number | null }>) => ({
  severity: "error" as const, code: "x", index: 0, field: null, input: null, params: {},
  message: "Meldung", hint: "Rat", inputRow: null, ...patch,
});
const result = (preview: Partial<Preview> | null, findings: CardResult["findings"] = []): CardResult => ({
  preview: preview === null ? null : { value: null, incomplete: false, reason: null, ...preview },
  findings,
});

let wrapper: ReturnType<typeof mount<typeof ValueCard>>;
/** The value the card was given last, as its owner holds it. */
let current: ValueDraft;
function card(props: { value?: ValueDraft; [prop: string]: unknown } = {}) {
  current = props.value ?? value();
  wrapper = mount(ValueCard, {
    attachTo: document.body,
    props: {
      open: true, locked: false, catalog: CATALOG, sources: SOURCES, showGaps: false,
      // the card is controlled: its owner gives the new value back
      "onUpdate:value": (next: ValueDraft) => {
        current = next;
        return wrapper.setProps({ value: next });
      },
      ...props,
      value: current,
    },
  });
  return wrapper;
}
const now = () => current;
const part = (name: string) => wrapper.get(`[data-test='${name}']`);
const has = (name: string) => wrapper.find(`[data-test='${name}']`).exists();
const choices = (name: string) => part(name).findAll("option").map((o) => o.text());
const disabled = (name: string) => control(part(name).element).disabled;

beforeEach(() => (language.value = "de"));
afterEach(() => wrapper?.unmount());

describe("the card of a computed value", () => {
  it("a closed card shows name and preview", () => {
    card({ open: false, result: result({ value: "2230", incomplete: true }) });
    expect(wrapper.text()).toContain("PV gesamt");
    expect(part("card-summary").text()).toContain("2.230 W");
    expect(part("card-summary").text()).toContain("unvollständig");
    expect(has("value-name")).toBe(false);
  });

  it("its head opens and closes it", async () => {
    card({ open: false });
    await part("card-head").trigger("click");
    expect(wrapper.emitted("toggle")).toHaveLength(1);
    expect(part("card-head").attributes("aria-expanded")).toBe("false");
  });

  it("a closed card shows that it has something to fix", () => {
    card({ open: false, result: result(null, [finding({ field: "formula" })]) });
    expect(has("card-attention")).toBe(true);
    wrapper.unmount();
    card({ open: false, value: value({ formula: "" }), showGaps: true });
    expect(has("card-attention")).toBe(true);
  });

  it("is fixed after the first save", async () => {
    card({ locked: true, value: value({ measurement_class: "energy", unit: "kWh" }) });
    expect(disabled("value-class")).toBe(true);
    expect(disabled("value-unit")).toBe(true);
    expect(disabled("value-behavior")).toBe(true);
    expect(part("value-fixed").text()).toContain("nicht mehr ändern");
    await part("value-copy").trigger("click");
    expect(wrapper.emitted("copy")).toHaveLength(1);
  });

  it("takes its choices from the catalog", async () => {
    card();
    expect(choices("value-class")).toEqual(["Leistung", "Energie", "Sonstiges"]);
    expect(choices("value-unit")).toEqual(["W", "kW"]);
    expect(has("value-behavior")).toBe(false); // a power is never a counter
    await part("value-class").setValue("other");
    expect(now().unit).toBe("W"); // still allowed
    expect(choices("value-unit")).toEqual(["ohne Einheit", "W", "kW", "Wh", "kWh", "V"]);
    await part("value-behavior").setValue("total_increasing");
    await part("value-class").setValue("energy");
    expect(now()).toMatchObject({ unit: "Wh", value_behavior: "total_increasing" });
    await part("value-class").setValue("power");
    expect(now()).toMatchObject({ unit: "W", value_behavior: "measurement" });
  });

  it("shows a stored unit or class the catalog refuses, and lets it be changed", async () => {
    card({ value: value({ unit: "kw" }) });
    const unit = instance(part("value-unit").element, HTMLSelectElement);
    expect(unit.value).toBe("kw");
    expect(choices("value-unit")).toContain("kw (unzulässig)");
    await part("value-unit").setValue("kW");
    expect(now().unit).toBe("kW");
    wrapper.unmount();
    card({ value: value({ measurement_class: "watts", value_behavior: "total_increasing" }) });
    expect(instance(part("value-class").element, HTMLSelectElement).value).toBe("watts");
    expect(choices("value-class")).toContain("watts (unzulässig)");
    expect(instance(part("value-behavior").element, HTMLSelectElement).value).toBe("total_increasing");
  });

  it("takes no replacement for a counter, but shows one that is there", async () => {
    const counter = { measurement_class: "energy", unit: "kWh", value_behavior: "total_increasing" as const };
    card({ value: value({ ...counter, inputs: [input("a", "u:a", "5"), input("b", "u:b")] }) });
    expect(disabled("input-replacement-0")).toBe(true);
    expect(instance(part("input-replacement-0").element, HTMLInputElement).value).toBe("5");
    expect(wrapper.text()).toContain("Bei einem Zählerstand gibt es keinen Ersatzwert");
    expect(has("input-replacement-remove-1")).toBe(false);
    await part("input-replacement-remove-0").trigger("click");
    expect(defined(now().inputs[0]).replacement).toBe("");
  });

  it("inserts names and functions at the cursor", async () => {
    card({ value: value({ formula: "a + " }) });
    const field = instance(part("value-formula").element, HTMLInputElement);
    field.setSelectionRange(4, 4);
    await part("insert-b").trigger("click");
    await flushPromises();
    expect(now().formula).toBe("a + b");
    expect(field.selectionStart).toBe(5);
    field.setSelectionRange(0, 5);
    await part("insert-round").trigger("click");
    await flushPromises();
    expect(now().formula).toBe("round(, 0)");
    expect(field.selectionStart).toBe(6);
    expect(document.activeElement).toBe(field);
  });

  it("explains every function with an example", () => {
    card();
    const help = part("formula-help").text();
    for (const example of ["min(a, b)", "max(a, 0)", "abs(a)", "round(a, 1)", "sum(a, b)", "if(a > 0, a, 0)"]) {
      expect(help).toContain(example);
    }
    expect(help).toContain("Punkt");
  });

  it("searches and chooses a source", async () => {
    card({ value: value({ inputs: [input("a", "")] }) });
    await part("source-button-0").trigger("click");
    expect(has("source-option-u:a")).toBe(true);
    await part("source-search-0").setValue("wr2");
    expect(has("source-option-u:a")).toBe(false);
    expect(part("source-option-u:b").text()).toContain("WR2 · Leistung");
    expect(part("source-option-u:b").text()).toContain("kein Wert");
    await part("source-option-u:b").trigger("click");
    expect(defined(now().inputs[0]).source).toBe("u:b");
    expect(has("source-search-0")).toBe(false);
    expect(part("source-button-0").text()).toContain("WR2 · Leistung");
  });

  it("says when a chosen source is gone", () => {
    card({ value: value({ inputs: [input("a", "u:gone")] }) });
    expect(part("source-button-0").text()).toContain("Quelle fehlt");
  });

  it("suggests the short name of a new input and removes one", async () => {
    card();
    await part("input-add").trigger("click");
    expect(now().inputs.map((i) => i.name)).toEqual(["a", "b", "c"]);
    await part("input-remove-1").trigger("click");
    expect(now().inputs.map((i) => i.name)).toEqual(["a", "c"]);
  });

  it("leaves the formula alone when an input is renamed", async () => {
    card();
    await part("input-name-0").setValue("x");
    expect(defined(now().inputs[0]).name).toBe("x");
    expect(now().formula).toBe("a + b");
    await wrapper.setProps({
      result: result(null, [finding({ code: "unknown_name", field: "formula", message: "Unbekannt: a" })]),
    });
    expect(part("findings-formula").text()).toContain("Unbekannt: a");
  });

  it("takes no more than 32 inputs", () => {
    card({ value: value({ inputs: Array.from({ length: 32 }, (_, n) => input(`i${n}`, "u:a")) }) });
    expect(disabled("input-add")).toBe(true);
  });

  it.each([
    [{ code: "waiting", names: ["b"], message: "M" }, "WR2 · Leistung hat gerade keinen Wert"],
    [{ code: "waiting", names: ["a", "b"], message: "M" }, "Gerade ohne Wert: WR1 · Leistung, WR2 · Leistung"],
    [{ code: "source_missing", names: ["z"], message: "M" }, "Quelle fehlt: Eingang „z“"],
    [{ code: "no_result", names: [], message: "Aus den Werten ergibt sich nichts." }, "Aus den Werten ergibt sich nichts."],
  ])("says why there is no result (%o)", (reason, expected) => {
    card({ result: result({ reason }) });
    expect(part("value-preview").text()).toContain(expected);
  });

  it("speaks english too", () => {
    language.value = "en";
    card({ result: result({ reason: { code: "waiting", names: ["b"], message: "M" } }) });
    expect(part("value-preview").text()).toContain("WR2 · Leistung has no value right now");
    expect(choices("value-class")).toEqual(["Power", "Energy", "Other"]);
  });

  it("shows findings at their field and input row", () => {
    card({
      result: result(null, [
        finding({ field: "unit", message: "Einheit falsch" }),
        finding({ field: "inputs", inputRow: 1, severity: "hint", message: "Quelle weg" }),
        finding({ field: "key", message: "Kennung belegt" }),
      ]),
    });
    expect(part("findings-unit").text()).toContain("Einheit falsch");
    expect(part("findings-unit").text()).toContain("Rat");
    expect(part("findings-input-1").text()).toContain("Quelle weg");
    expect(has("findings-input-0")).toBe(false);
    expect(part("findings-card").text()).toContain("Kennung belegt");
  });

  it("names what is missing only after a try to save", async () => {
    card({ value: value({ name: "", inputs: [input("A", "")] }) });
    expect(has("gap-name")).toBe(false);
    await wrapper.setProps({ showGaps: true });
    expect(part("gap-name").text()).not.toBe("");
    expect(part("gap-input-0").text()).toContain("Kurzname");
    expect(part("gap-input-0").text()).toContain("Quelle");
    expect(has("gap-formula")).toBe(false);
  });

  it("warns of a jump when the calculation of a stored counter changes", async () => {
    const before = value({ measurement_class: "energy", unit: "kWh", value_behavior: "total_increasing" });
    card({ value: before, before, locked: true });
    expect(has("value-jump")).toBe(false);
    await part("value-formula").setValue("a + b + 1");
    expect(part("value-jump").text()).toContain("Sprung");
  });

  it("asks its owner to remove it", async () => {
    card();
    await part("value-remove").trigger("click");
    expect(wrapper.emitted("remove")).toHaveLength(1);
  });
});

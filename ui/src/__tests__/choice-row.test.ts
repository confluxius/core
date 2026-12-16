import { instance } from "./helpers";
import { mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it } from "vitest";
import type { Choice } from "../api/types";
import ChoiceRow from "../components/exports/ChoiceRow.vue";
import type { EntityRecord } from "../stores/devices";
import { settleDraft } from "../stores/exportSelection";
import { language } from "../text";

const entity = (point: string, label: string): EntityRecord => ({
  uid: `m:a:${point}`, entity_id: `sensor.${point}`, device_uid: "m:a", point, name_text: label, unit: "W",
  measurement_class: "power",
});
const OWN = [entity("p", "Leistung"), entity("e", "Energie")];

/** The row with a parent that takes every change over, as the pages do. */
function open(value: Choice, before?: Choice, disabled = false) {
  const wrapper = mount(ChoiceRow, {
    props: {
      id: "m:a", label: "Stromzähler", detail: "Zähler", own: OWN, modelValue: value, before, disabled,
      "onUpdate:modelValue": (next: Choice) => void wrapper.setProps({ modelValue: next }),
    },
  });
  const emitted = () => (wrapper.emitted("update:modelValue") ?? []).map((x) => x[0]);
  const select = () => wrapper.get("[data-test='choice-m:a']");
  const box = (point: string) => wrapper.get(`[data-test='point-m:a-${point}']`);
  return { wrapper, emitted, select, box };
}

beforeEach(() => (language.value = "de"));

describe("the choice of one row", () => {
  it("offers the three choices and names the device", () => {
    const { wrapper, select } = open("all");
    expect(wrapper.text()).toContain("Stromzähler");
    expect(wrapper.text()).toContain("Zähler");
    expect(select().findAll("option").map((o) => o.text())).toEqual(["Alle Werte", "Ausgewählte Werte", "Nichts"]);
    expect(wrapper.find("[data-test='points-m:a']").exists()).toBe(false);
  });

  it("from all values every value the device has is ticked", async () => {
    const { wrapper, emitted, select } = open("all");
    await select().setValue("some");
    expect(emitted().at(-1)).toEqual(["p", "e"]);
    expect(wrapper.text()).toContain("2 von 2");
  });

  it("from nothing none is ticked, and the row says that nothing goes out", async () => {
    const { wrapper, emitted, select, box } = open("none");
    await select().setValue("some");
    expect(emitted().at(-1)).toEqual([]);
    expect(instance(select().element, HTMLSelectElement).value).toBe("some");
    expect(wrapper.text()).toContain("Ohne Häkchen wird nichts gesendet.");
    await box("e").setValue(true);
    expect(emitted().at(-1)).toEqual(["e"]);
    expect(wrapper.text()).not.toContain("Ohne Häkchen");
  });

  it("a stored value the device does not have stays until somebody unticks it", async () => {
    const { wrapper, emitted, box } = open(["weg"], ["weg"]);
    expect(wrapper.text()).toContain("derzeit nicht vorhanden");
    expect(instance(box("weg").element, HTMLInputElement).checked).toBe(true);
    await box("p").setValue(true);
    expect(emitted().at(-1)).toEqual(["p", "weg"]);
    await box("weg").setValue(false);
    expect(emitted().at(-1)).toEqual(["p"]);
    await box("weg").setValue(true); // still offered: the stored choice names it
    expect(emitted().at(-1)).toEqual(["p", "weg"]);
  });

  it("a locked row cannot be changed", () => {
    const { select, box } = open(["p"], ["p"], true);
    expect(instance(select().element, HTMLSelectElement).disabled).toBe(true);
    expect(instance(box("p").element, HTMLInputElement).disabled).toBe(true);
  });
});

describe("a draft when the stored choice moves under it", () => {
  const on = { new_devices: true };
  const without = { new_devices: true, devices: { a: "none" as const } };

  it("keeps an open change", () => {
    expect(settleDraft({ devices: { a: ["p"] } }, on, on)).toEqual({ devices: { a: ["p"] } });
    expect(settleDraft({ devices: { a: ["p"] } }, on, without)).toEqual({ devices: { a: ["p"] } });
  });
  it("drops a change that arrived", () => {
    expect(settleDraft({ devices: { a: "none" } }, on, without)).toEqual({ devices: {} });
    expect(settleDraft({ newDevices: false, devices: {} }, on, { new_devices: false })).toEqual({ devices: {} });
  });
  it("keeps what looks like no change while nothing moves, an empty list of ticks", () => {
    expect(settleDraft({ devices: { a: [] } }, without, without)).toEqual({ devices: { a: [] } });
  });
  it("drops what was no change once somebody else moves the stored choice", () => {
    expect(settleDraft({ devices: { a: "all" } }, on, without)).toEqual({ devices: {} });
    expect(settleDraft({ newDevices: true, devices: {} }, on, { new_devices: false })).toEqual({ devices: {} });
  });
});

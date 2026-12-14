import { mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it } from "vitest";
import type { CompareRow } from "../compareChoice";
import ProfileQuestion from "../components/ProfileQuestion.vue";
import { language } from "../text";

function r(point: string, unit: string | null, comparable = true): CompareRow {
  return { point, label: point.toUpperCase(), value: "795", unit, comparable };
}

const ROWS = [r("ac_power", "W"), r("pv_power", "W"), r("energy_today", "kWh"), r("ac_voltage", "V")];

beforeEach(() => {
  language.value = "de";
});

describe("the question whether the device shows the same", () => {
  it("shows three values and the three answers", () => {
    const wrapper = mount(ProfileQuestion, { props: { rows: ROWS } });
    expect(wrapper.findAll("[data-test^=question-row-]")).toHaveLength(3);
    expect(wrapper.get("[data-test=question-row-ac_power]").text()).toContain("795 W");
    expect(wrapper.text()).toContain("Zeigt Ihr Gerät");
    for (const answer of ["yes", "no", "later"]) expect(wrapper.find(`[data-test=question-${answer}]`).exists()).toBe(true);
  });

  it("answers no", async () => {
    const wrapper = mount(ProfileQuestion, { props: { rows: ROWS } });
    await wrapper.get("[data-test=question-no]").trigger("click");
    expect(wrapper.emitted("answer")).toEqual([["no"]]);
  });

  it("asks nothing without a value to compare", () => {
    const wrapper = mount(ProfileQuestion, { props: { rows: [r("ac_power", "W", false)] } });
    expect(wrapper.find("[data-test=question-none]").exists()).toBe(true);
    expect(wrapper.find("[data-test=question-yes]").exists()).toBe(false);
  });

  it("does not answer while busy", () => {
    const wrapper = mount(ProfileQuestion, { props: { rows: ROWS, busy: true } });
    expect(wrapper.get("[data-test=question-yes]").attributes("disabled")).toBeDefined();
  });
});

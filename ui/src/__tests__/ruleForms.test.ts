import { defined, instance, entityRecord } from "./helpers";
import { mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it } from "vitest";
import ConditionForm from "../components/rules/ConditionForm.vue";
import EntityPicker from "../components/rules/EntityPicker.vue";
import TriggerForm from "../components/rules/TriggerForm.vue";
import type { FormCond, FormTrigger } from "../stores/ruleForm";
import { limitValid } from "../stores/ruleForm";
import { language } from "../text";

const entities = [
  entityRecord({ uid: "1", entity_id: "sensor.pv", device_uid: "d", name_text: "PV-Leistung" }),
  entityRecord({ uid: "2", entity_id: "sensor.soc", device_uid: "d", name_text: "Batterie", name: "Akku" }),
  entityRecord({ uid: "3", entity_id: "sensor.temp", device_uid: "d" }),
];

beforeEach(() => {
  language.value = "de";
});

const last = (wrapper: ReturnType<typeof mount>) => {
  const events = defined(wrapper.emitted("update:modelValue"));
  return defined(events[events.length - 1])[0];
};

describe("TriggerForm", () => {
  const time: FormTrigger = { kind: "time", at: "07:00", days: [] };

  it("the day buttons switch the days", async () => {
    const wrapper = mount(TriggerForm, { props: { modelValue: time, hasLocation: true, entities } });
    await wrapper.get("[data-test=day-mo]").trigger("click");
    expect(last(wrapper)).toEqual({ kind: "time", at: "07:00", days: ["mo"] });
    const withDay = mount(TriggerForm, {
      props: { modelValue: { ...time, days: ["mo", "fr"] }, hasLocation: true, entities },
    });
    await withDay.get("[data-test=day-mo]").trigger("click");
    expect(last(withDay)).toEqual({ kind: "time", at: "07:00", days: ["fr"] });
  });

  it("the time of day is passed on", async () => {
    const wrapper = mount(TriggerForm, { props: { modelValue: time, hasLocation: true, entities } });
    await wrapper.get("[data-test=trigger-at]").setValue("21:30");
    expect(last(wrapper)).toEqual({ kind: "time", at: "21:30", days: [] });
  });

  it("the sun without a place says that it never fires; the offset stays within 180 minutes", async () => {
    const sun: FormTrigger = { kind: "sun", event: "sunset", offset: 0 };
    const wrapper = mount(TriggerForm, { props: { modelValue: sun, hasLocation: false, entities } });
    expect(wrapper.find("[data-test=no-location]").exists()).toBe(true);
    await wrapper.get("[data-test=trigger-offset]").setValue("500");
    expect(last(wrapper)).toEqual({ kind: "sun", event: "sunset", offset: 180 });
    await wrapper.get("[data-test=trigger-offset]").setValue("-999");
    expect(last(wrapper)).toEqual({ kind: "sun", event: "sunset", offset: -180 });
    const placed = mount(TriggerForm, { props: { modelValue: sun, hasLocation: true, entities } });
    expect(placed.find("[data-test=no-location]").exists()).toBe(false);
  });

  it("a value trigger takes an operator, a limit and a deadline within 1440 minutes", async () => {
    const value: FormTrigger = { kind: "value", entity: "sensor.soc", op: "below", limit: "", forMinutes: 0 };
    const wrapper = mount(TriggerForm, { props: { modelValue: value, hasLocation: true, entities } });
    await wrapper.get("[data-test=trigger-op]").setValue("above");
    expect(last(wrapper)).toMatchObject({ op: "above" });
    await wrapper.get("[data-test=trigger-limit]").setValue("20");
    expect(last(wrapper)).toMatchObject({ limit: "20" });
    await wrapper.get("[data-test=trigger-for]").setValue("5000");
    expect(last(wrapper)).toMatchObject({ forMinutes: 1440 });
  });

  it("a limit above or below keeps only a number; equals may be text", async () => {
    const value: FormTrigger = { kind: "value", entity: "sensor.soc", op: "below", limit: "", forMinutes: 0 };
    const wrapper = mount(TriggerForm, { props: { modelValue: value, hasLocation: true, entities } });
    await wrapper.get("[data-test=trigger-limit]").setValue("1,5abc");
    expect(last(wrapper)).toMatchObject({ limit: "1.5" });
    const equals = mount(TriggerForm, {
      props: { modelValue: { ...value, op: "equals" as const }, hasLocation: true, entities },
    });
    await equals.get("[data-test=trigger-limit]").setValue("auto");
    expect(last(equals)).toMatchObject({ limit: "auto" });
  });

  it("does not change the object it was given", async () => {
    const wrapper = mount(TriggerForm, { props: { modelValue: time, hasLocation: true, entities } });
    await wrapper.get("[data-test=day-di]").trigger("click");
    expect(time.days).toEqual([]);
  });
});

describe("ConditionForm", () => {
  it("a window passes on from and to", async () => {
    const cond: FormCond = { kind: "between", from: "08:00", to: "18:00", negate: false };
    const wrapper = mount(ConditionForm, { props: { modelValue: cond, entities } });
    await wrapper.get("[data-test=cond-from]").setValue("20:00");
    expect(last(wrapper)).toMatchObject({ from: "20:00", to: "18:00" });
    await wrapper.get("[data-test=cond-to]").setValue("06:00");
    expect(last(wrapper)).toMatchObject({ to: "06:00" });
  });

  it("day or night, and the not switch", async () => {
    const cond: FormCond = { kind: "sun_is", is: "night", negate: false };
    const wrapper = mount(ConditionForm, { props: { modelValue: cond, entities } });
    await wrapper.get("[data-test=cond-is]").setValue("day");
    expect(last(wrapper)).toMatchObject({ is: "day" });
    await wrapper.get("[data-test=negate]").setValue(true);
    expect(last(wrapper)).toMatchObject({ negate: true });
  });

  it("a value condition passes on operator and limit", async () => {
    const cond: FormCond = { kind: "value", entity: "sensor.pv", op: "below", limit: "", negate: false };
    const wrapper = mount(ConditionForm, { props: { modelValue: cond, entities } });
    await wrapper.get("[data-test=cond-op]").setValue("above");
    expect(last(wrapper)).toMatchObject({ op: "above" });
    await wrapper.get("[data-test=cond-limit]").setValue("400");
    expect(last(wrapper)).toMatchObject({ limit: "400" });
  });
});

describe("EntityPicker", () => {
  it("filters by what is typed, by name or id, and picks one", async () => {
    const wrapper = mount(EntityPicker, { props: { modelValue: "", entities } });
    await wrapper.get("[data-test=entity-search]").setValue("akku");
    expect(wrapper.findAll("[data-test^=entity-option-]")).toHaveLength(1);
    await wrapper.get("[data-test=entity-search]").setValue("sensor.");
    expect(wrapper.findAll("[data-test^=entity-option-]")).toHaveLength(3);
    await wrapper.get("[data-test='entity-option-sensor.pv']").trigger("click");
    expect(last(wrapper)).toBe("sensor.pv");
  });

  it("shows the name of the chosen value; one that is gone is shown as unknown", () => {
    const known = mount(EntityPicker, { props: { modelValue: "sensor.pv", entities } });
    expect(instance(known.get("[data-test=entity-search]").element, HTMLInputElement).value).toBe("PV-Leistung");
    const gone = mount(EntityPicker, { props: { modelValue: "sensor.weg", entities } });
    expect(gone.get("[data-test=entity-unknown]").text()).toContain("nicht");
    expect(instance(gone.get("[data-test=entity-search]").element, HTMLInputElement).value).toBe("sensor.weg");
  });
});

describe("limitValid", () => {
  it("needs a number above and below, and anything but nothing for equals", () => {
    expect(limitValid("above", "5")).toBe(true);
    expect(limitValid("below", "-1.5")).toBe(true);
    expect(limitValid("above", "")).toBe(false);
    expect(limitValid("above", "abc")).toBe(false);
    expect(limitValid("equals", "auto")).toBe(true);
    expect(limitValid("equals", " ")).toBe(false);
  });
});

describe("the small things of the review", () => {
  it("a limit keeps its exponent and its sign", async () => {
    const value: FormTrigger = { kind: "value", entity: "sensor.soc", op: "below", limit: "", forMinutes: 0 };
    const wrapper = mount(TriggerForm, { props: { modelValue: value, hasLocation: true, entities } });
    await wrapper.get("[data-test=trigger-limit]").setValue("1e-7");
    expect(last(wrapper)).toMatchObject({ limit: "1e-7" });
    await wrapper.get("[data-test=trigger-limit]").setValue("+3");
    expect(last(wrapper)).toMatchObject({ limit: "+3" });
  });

  it("text that was typed but not picked is dropped when the picker loses the focus", async () => {
    const wrapper = mount(EntityPicker, {
      props: { modelValue: "sensor.pv", entities },
      attachTo: document.body,
    });
    const input = wrapper.get("[data-test=entity-search]");
    await input.setValue("zzz");
    expect(instance(input.element, HTMLInputElement).value).toBe("zzz");
    await wrapper.get(".picker").trigger("focusout", { relatedTarget: null });
    expect(instance(input.element, HTMLInputElement).value).toBe("PV-Leistung");
    wrapper.unmount();
  });

  it("the search field has a name for assistive technology", () => {
    const wrapper = mount(EntityPicker, { props: { modelValue: "", entities } });
    expect(wrapper.get("[data-test=entity-search]").attributes("aria-label")).toBeTruthy();
  });
});

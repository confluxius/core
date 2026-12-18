import { defined } from "./helpers";
import { mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it } from "vitest";
import type { OutputItem, OutputKind, OutputSettings } from "../api/types";
import ActionForm from "../components/rules/ActionForm.vue";
import type { FormOutputAction } from "../stores/ruleForm";
import { language } from "../text";

const out = (key: string, kind: OutputKind, settings: Partial<OutputSettings> = {}): OutputItem =>
  ({
    device_uid: "dev",
    device_key: "dk",
    instance: "i",
    key,
    kind,
    editable: true,
    attached_choices: ["other", "cover"],
    settings: { allowed: true, attached: kind === "roller" ? "cover" : "other", confirm: false, name: key, ...settings },
    withdrawn: false,
    blocked: null,
    values: [],
  });

const OUTPUTS = [
  out("relay", "switch"),
  out("lamp", "light"),
  out("roller", "roller"),
  out("level", "value"),
  out("locked", "switch", { allowed: false }),
  out("asks", "switch", { confirm: true }),
];
const blank: FormOutputAction = { device: "", output: "", do: "", value: null };

beforeEach(() => {
  language.value = "de";
});

const last = (wrapper: ReturnType<typeof mount>) => {
  const events = defined(wrapper.emitted("update:modelValue"));
  return defined(events[events.length - 1])[0];
};
const mountForm = (modelValue: FormOutputAction) => mount(ActionForm, { props: { modelValue, outputs: OUTPUTS } });
const choose = (wrapper: ReturnType<typeof mount>, key: string) =>
  wrapper.get("[data-test=action-output]").setValue(`dev|${key}`);

describe("ActionForm", () => {
  it("offers switches, lights and rollers but not plain values", () => {
    const wrapper = mountForm(blank);
    const values = wrapper.findAll("[data-test=action-output] option").map((o) => o.attributes("value"));
    expect(values).toContain("dev|relay");
    expect(values).toContain("dev|lamp");
    expect(values).toContain("dev|roller");
    expect(values).not.toContain("dev|level");
  });

  it("choosing an output sets device and output and a fitting first action", async () => {
    const wrapper = mountForm(blank);
    await choose(wrapper, "relay");
    expect(last(wrapper)).toEqual({ device: "dev", output: "relay", do: "on", value: null });
    const roller = mountForm(blank);
    await choose(roller, "roller");
    expect(last(roller)).toEqual({ device: "dev", output: "roller", do: "up", value: null });
  });

  it("changing the kind drops an action that no longer fits", async () => {
    const wrapper = mountForm({ device: "dev", output: "relay", do: "pulse", value: null });
    await choose(wrapper, "roller");
    expect(last(wrapper)).toMatchObject({ output: "roller", do: "up", value: null });
    const keeps = mountForm({ device: "dev", output: "relay", do: "off", value: null });
    await choose(keeps, "lamp");
    expect(last(keeps)).toMatchObject({ output: "lamp", do: "off" });
  });

  it("the actions of each kind", () => {
    const doOptions = (key: string) =>
      mountForm({ device: "dev", output: key, do: "", value: null })
        .findAll("[data-test=action-do] option")
        .map((o) => o.attributes("value"))
        .filter(Boolean);
    expect(doOptions("relay")).toEqual(["on", "off", "pulse"]);
    expect(doOptions("lamp")).toEqual(["on", "off", "level"]);
    expect(doOptions("roller")).toEqual(["up", "down", "stop", "position"]);
  });

  it("a value appears for position and level only, within 0 to 100, and goes away otherwise", async () => {
    const roller = mountForm({ device: "dev", output: "roller", do: "up", value: null });
    expect(roller.find("[data-test=action-value]").exists()).toBe(false);
    await roller.get("[data-test=action-do]").setValue("position");
    expect(last(roller)).toMatchObject({ do: "position", value: 50 });
    const position = mountForm({ device: "dev", output: "roller", do: "position", value: 40 });
    await position.get("[data-test=action-value]").setValue("150");
    expect(last(position)).toMatchObject({ value: 100 });
    await position.get("[data-test=action-value]").setValue("-5");
    expect(last(position)).toMatchObject({ value: 0 });
    await position.get("[data-test=action-do]").setValue("down");
    expect(last(position)).toMatchObject({ do: "down", value: null });
  });

  it("warns about an output that is not released and about one that asks first", () => {
    const locked = mountForm({ device: "dev", output: "locked", do: "on", value: null });
    expect(locked.find("[data-test=warn-not-released]").exists()).toBe(true);
    expect(locked.find("[data-test=warn-confirm]").exists()).toBe(false);
    const asks = mountForm({ device: "dev", output: "asks", do: "on", value: null });
    expect(asks.find("[data-test=warn-confirm]").exists()).toBe(true);
    expect(asks.find("[data-test=warn-not-released]").exists()).toBe(false);
    const stop = mountForm({ device: "dev", output: "asks", do: "off", value: null });
    expect(stop.find("[data-test=warn-confirm]").exists()).toBe(true);
    const plain = mountForm({ device: "dev", output: "relay", do: "on", value: null });
    expect(plain.find("[data-test=warn-not-released]").exists()).toBe(false);
    expect(plain.find("[data-test=warn-confirm]").exists()).toBe(false);
  });

  it("stop at an output that asks first is not warned about", () => {
    const roller = [out("r2", "roller", { confirm: true })];
    const wrapper = mount(ActionForm, {
      props: { modelValue: { device: "dev", output: "r2", do: "stop", value: null }, outputs: roller },
    });
    expect(wrapper.find("[data-test=warn-confirm]").exists()).toBe(false);
  });

  it("an output that is gone is shown as unknown and does not break the form", () => {
    const wrapper = mountForm({ device: "weg", output: "x", do: "on", value: null });
    expect(wrapper.get("[data-test=action-gone]").text()).toContain("nicht");
    expect(wrapper.find("[data-test=action-do]").exists()).toBe(false);
  });

  it("does not change the object it was given", async () => {
    const action: FormOutputAction = { device: "dev", output: "relay", do: "on", value: null };
    const wrapper = mountForm(action);
    await wrapper.get("[data-test=action-do]").setValue("off");
    expect(action.do).toBe("on");
  });
});

describe("the small things of the review", () => {
  it("clearing the value gives no value instead of 0", async () => {
    const wrapper = mountForm({ device: "dev", output: "roller", do: "position", value: 40 });
    await wrapper.get("[data-test=action-value]").setValue("");
    expect(last(wrapper)).toMatchObject({ value: null });
  });

  it("an output that exists but that automations cannot switch says so", () => {
    const wrapper = mountForm({ device: "dev", output: "level", do: "", value: null });
    expect(wrapper.find("[data-test=action-unsupported]").exists()).toBe(true);
  });
});

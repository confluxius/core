import { defined, instance } from "./helpers";
import { mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it } from "vitest";
import type { OutputItem } from "../api/types";
import ActionForm from "../components/rules/ActionForm.vue";
import type { EntityRecord } from "../stores/devices";
import { actionText } from "../stores/automationText";
import { fromRule, toRule } from "../stores/ruleForm";
import type { FormAction } from "../stores/ruleForm";
import { language } from "../text";

const mode: OutputItem = {
  device_uid: "dev", device_key: "dk", instance: "i", key: "mode", kind: "value", editable: true,
  attached_choices: ["other"],
  settings: { allowed: true, attached: "other", confirm: false, name: "Betriebsart" },
  withdrawn: false, blocked: null,
  values: [
    {
      entity_id: "nu.mode", point: "mode", entity_type: "number", action: null, writable: true,
      limits: { minimum: "0", maximum: "2", step: "1", values: [], unit: null },
    },
  ],
};
const entities: EntityRecord[] = [
  { uid: "u", entity_id: "nu.mode", device_uid: "dev", unit: null, measurement_class: null,
    value_texts: { "0": "Netz zuerst", "1": "Akku zuerst", "2": "Eigenverbrauch" } },
];
const blank: FormAction = { device: "", output: "", do: "", value: null };

beforeEach(() => {
  language.value = "de";
});

const last = (w: ReturnType<typeof mount>) => {
  const events = defined(w.emitted("update:modelValue"));
  return defined(events[events.length - 1])[0];
};

describe("the action set value", () => {
  it("a value output is offered and starts with the action set", async () => {
    const w = mount(ActionForm, { props: { modelValue: blank, outputs: [mode], entities } });
    await w.get("[data-test=action-output]").setValue("dev|mode");
    expect(last(w)).toEqual({ device: "dev", output: "mode", do: "set", value: null });
  });

  it("a choice without a value shows an empty placeholder and picks nothing", () => {
    const w = mount(ActionForm, {
      props: { modelValue: { device: "dev", output: "mode", do: "set", value: null }, outputs: [mode], entities },
    });
    const select = w.get("[data-test=action-set]");
    expect(instance(select.element, HTMLSelectElement).value).toBe("");
    const first = defined(w.findAll("[data-test=action-set] option")[0]);
    expect(first.attributes("value")).toBe("");
    expect(first.attributes("disabled")).toBeDefined();
  });

  it("a number input without a value stays empty", () => {
    const plain: OutputItem = { ...mode, values: [{ ...defined(mode.values[0]), limits: { minimum: "0", maximum: "9", step: "1", values: [], unit: null } }] };
    const w = mount(ActionForm, {
      props: { modelValue: { device: "dev", output: "mode", do: "set", value: null }, outputs: [plain], entities: [] },
    });
    expect(instance(w.get("[data-test=action-set]").element, HTMLInputElement).value).toBe("");
  });

  it("a switch with state texts is a choice and saves the number", async () => {
    const w = mount(ActionForm, {
      props: { modelValue: { device: "dev", output: "mode", do: "set", value: 0 }, outputs: [mode], entities },
    });
    const options = w.findAll("[data-test=action-set] option").map((o) => o.text());
    expect(options).toEqual(["Netz zuerst", "Akku zuerst", "Eigenverbrauch"]);
    await w.get("[data-test=action-set]").setValue("1");
    expect(last(w)).toEqual({ device: "dev", output: "mode", do: "set", value: 1 });
  });

  it("the rule carries the value as a number", () => {
    const rule = toRule(
      { name: "n", enabled: true, minInterval: 60, triggers: [{ kind: "time", at: "07:00", days: [] }],
        conditions: [], actions: [{ device: "dev", output: "mode", do: "set", value: 1 }] },
      "r",
    );
    expect(rule.action).toEqual([{ output: { device: "dev", output: "mode", do: "set", value: 1 } }]);
    expect(fromRule(rule)?.actions[0]).toMatchObject({ do: "set" });
  });

  it("an output without a given name is called by the name of its value", async () => {
    const unnamed: OutputItem = { ...mode, settings: { ...mode.settings, name: "" } };
    const named: EntityRecord[] = [{ ...defined(entities[0]), name_text: "Leistungsgrenze" }];
    const w = mount(ActionForm, { props: { modelValue: blank, outputs: [unnamed], entities: named } });
    const options = w.findAll("[data-test=action-output] option").map((o) => o.text());
    expect(options.some((text) => text.startsWith("Leistungsgrenze ("))).toBe(true);
    const text = actionText({ device: "dev", output: "mode", do: "set", value: 1 }, [unnamed], [], named);
    expect(text).toBe("Leistungsgrenze: Akku zuerst");
  });

  it("the list names the state", () => {
    const text = actionText({ device: "dev", output: "mode", do: "set", value: 1 }, [mode], [], entities);
    expect(text).toBe("Betriebsart: Akku zuerst");
  });
});

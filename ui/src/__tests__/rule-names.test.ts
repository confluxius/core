import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import type { OutputItem } from "../api/types";
import ActionForm from "../components/rules/ActionForm.vue";
import ConditionForm from "../components/rules/ConditionForm.vue";
import TriggerForm from "../components/rules/TriggerForm.vue";
import { createAppRouter } from "../router";
import { actionText } from "../stores/automationText";
import type { DeviceRecord, EntityRecord } from "../stores/devices";
import type { FormCond, FormTrigger } from "../stores/ruleForm";
import { useSession } from "../stores/session";
import { language, t } from "../text";
import AutomationsView from "../views/AutomationsView.vue";
import { mockApi, reply } from "./helpers";

const devices = [{ uid: "mqtt:wp", device_key: "wp", name: "Wärmepumpe" }] as DeviceRecord[];
const entities = [
  { uid: "1", entity_id: "text.wp_v_1", device_uid: "mqtt:wp", entity_type: "text", name_text: "Modus" },
  { uid: "2", entity_id: "sensor.wp_v_2", device_uid: "mqtt:wp", entity_type: "sensor", name_text: "Leistung" },
] as EntityRecord[];
const output = {
  device_uid: "shelly:AABB",
  device_key: "AABB",
  key: "switch_0",
  kind: "switch",
  settings: { allowed: true, confirm: false, name: "" },
} as unknown as OutputItem;
const plug = [{ uid: "shelly:AABB", device_key: "AABB", name: "Stecker Küche" }] as DeviceRecord[];

beforeEach(() => {
  sessionStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

const last = (wrapper: ReturnType<typeof mount>) => {
  const events = wrapper.emitted("update:modelValue")!;
  return events[events.length - 1]![0];
};
const options = (wrapper: ReturnType<typeof mount>, name: string) =>
  wrapper.findAll(`[data-test=${name}] option`).map((o) => o.attributes("value"));

describe("names in rules", () => {
  it("the list names device and value, not the id", async () => {
    mockApi({
      "GET /api/v1/automations": reply(200, {
        revision: 1,
        from_yaml: false,
        items: [
          {
            rule: { id: "r", name: "R", trigger: [{ value: { entity: "text.wp_v_1", equals: "heizen" } }], action: [] },
            status: null,
          },
        ],
      }),
      "GET /api/v1/entities": reply(200, { items: entities }),
      "GET /api/v1/devices": reply(200, { items: devices }),
    } as never);
    const pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    const wrapper = mount(AutomationsView, { global: { plugins: [pinia, createAppRouter(createMemoryHistory())] } });
    await flushPromises();
    expect(wrapper.get("[data-test=summary]").text()).toBe("Wenn Wärmepumpe – Modus gleich heizen wird");
    wrapper.unmount();
  });

  it("an output is named after its device, not after the device key", () => {
    const wrapper = mount(ActionForm, {
      props: { modelValue: { device: "", output: "", do: "", value: null }, outputs: [output], devices: plug },
    });
    expect(wrapper.get("[data-test=action-output] option:not([disabled])").text()).toBe("switch_0 (Stecker Küche)");
    const action = { device: "shelly:AABB", output: "switch_0", do: "on", value: null };
    expect(actionText(action, [output], plug)).toBe("Stecker Küche – switch_0: einschalten");
  });

  it("without an output that can be switched the form says why the list is empty", () => {
    const wrapper = mount(ActionForm, {
      props: { modelValue: { device: "", output: "", do: "", value: null }, outputs: [] },
    });
    expect(wrapper.get("[data-test=action-none]").text()).toBe(t("automations.editor.field.output_none"));
  });
});

describe("a text value is only compared for equality", () => {
  const trigger: FormTrigger = { kind: "value", entity: "", op: "below", limit: "5", forMinutes: 0 };
  const cond: FormCond = { kind: "value", entity: "", op: "above", limit: "5", negate: false };

  it("picking it changes the comparison of a trigger and of a condition", async () => {
    for (const [component, model, extra] of [
      [TriggerForm, trigger, { hasLocation: true }],
      [ConditionForm, cond, {}],
    ] as const) {
      const wrapper = mount(component as typeof TriggerForm, {
        props: { modelValue: model as FormTrigger, entities, ...(extra as { hasLocation: boolean }) },
      });
      await wrapper.get("[data-test=entity-search]").setValue("Modus");
      await wrapper.get("[data-test='entity-option-text.wp_v_1']").trigger("click");
      expect(last(wrapper)).toMatchObject({ entity: "text.wp_v_1", op: "equals" });
    }
  });

  it("offers equality only; a number offers all three", () => {
    const text = mount(TriggerForm, {
      props: { modelValue: { ...trigger, entity: "text.wp_v_1", op: "equals" }, hasLocation: true, entities },
    });
    expect(options(text, "trigger-op")).toEqual(["equals"]);
    const number = mount(ConditionForm, { props: { modelValue: { ...cond, entity: "sensor.wp_v_2" }, entities } });
    expect(options(number, "cond-op")).toEqual(["above", "below", "equals"]);
  });

  it("a switch keeps all three: the engine reads it as 0 and 1", () => {
    const plug = [{ uid: "3", entity_id: "switch.plug", device_uid: "d", entity_type: "switch" }] as EntityRecord[];
    const wrapper = mount(ConditionForm, {
      props: { modelValue: { ...cond, entity: "switch.plug" }, entities: plug },
    });
    expect(options(wrapper, "cond-op")).toEqual(["above", "below", "equals"]);
  });

  it("a stored comparison that does not fit stays visible", () => {
    const old = mount(TriggerForm, {
      props: { modelValue: { ...trigger, entity: "text.wp_v_1" }, hasLocation: true, entities },
    });
    expect(options(old, "trigger-op")).toEqual(["below", "equals"]);
  });
});

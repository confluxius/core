import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import StepName from "../components/wizard/StepName.vue";
import { rolesForUnit } from "../components/roles";
import { useWizard } from "../stores/wizard";
import { language, t } from "../text";
import { nth } from "./helpers";

beforeEach(() => {
  language.value = "de";
});

describe("rolesForUnit", () => {
  it("offers the power roles for a power value", () => {
    const roles = rolesForUnit("W");
    for (const role of ["grid_power", "battery_power", "grid_import", "grid_export", "pv_production", "house_consumption", "battery_charge", "battery_discharge", "none"]) {
      expect(roles).toContain(role);
    }
  });

  it("offers no signed role for an energy value", () => {
    const roles = rolesForUnit("kWh");
    expect(roles).toContain("house_consumption");
    expect(roles).toContain("battery_discharge");
    expect(roles).not.toContain("grid_power");
    expect(roles).not.toContain("battery_power");
  });

  it("keeps the usual roles for an unknown unit and keeps a role the point has", () => {
    expect(rolesForUnit(null)).toEqual(["grid_import", "grid_export", "pv_production", "none"]);
    expect(rolesForUnit("V", "grid_power")).toContain("grid_power");
  });

  it("has a text for every role in both languages", () => {
    for (const role of rolesForUnit("W")) {
      language.value = "de";
      expect(t(`wizard.role.${role}`)).not.toBe(`wizard.role.${role}`);
      language.value = "en";
      expect(t(`wizard.role.${role}`)).not.toBe(`wizard.role.${role}`);
    }
  });
});

describe("the roles in the step name", () => {
  it("names a value as the test told it, not by its point", () => {
    setActivePinia(createPinia());
    const wizard = useWizard();
    wizard.testResult = {
      ok: true,
      state: "ok",
      entities: [
        { point: "ac_power", value: "107", quality: "good", unit: "W", name_text: "AC-Leistung", role_default: "pv_production", role_suggested: null },
        { point: "obis_1_0_1_8_0_255", value: "1", quality: "good", unit: "kWh", role_default: null, role_suggested: null },
        { point: "odd_point", value: "1", quality: "good", unit: "W", role_default: null, role_suggested: null },
      ],
      items: [],
    };
    wizard.roles = { ac_power: "pv_production", obis_1_0_1_8_0_255: "grid_import", odd_point: "none" };
    const labels = mount(StepName).findAll("label").map((l) => l.text());
    expect(labels).toContain("AC-Leistung");
    expect(labels).toContain("Bezug gesamt (1.8.0)");
    expect(labels).toContain("odd_point");
    expect(labels).not.toContain("ac_power");
  });

  it("offers all power roles for a power value of the test", () => {
    setActivePinia(createPinia());
    const wizard = useWizard();
    wizard.testResult = {
      ok: true,
      state: "ok",
      entities: [{ point: "ac_power", value: "3000", quality: "good", unit: "W", role_default: "pv_production", role_suggested: null }],
      items: [],
    };
    wizard.roles = { ac_power: "pv_production" };
    const wrapper = mount(StepName);
    const options = wrapper.get("[data-test=role-ac_power]").findAll("option").map((o) => o.element.value);
    expect(options).toContain("house_consumption");
    expect(options).toContain("battery_discharge");
    expect(options).toContain("pv_production");
  });
});

import { entityRoles, rolesFromTest } from "../components/roles";

const ENTITIES = [
  { point: "ac_power", value: "3000", quality: "good", unit: "W", role_default: "pv_production", role_suggested: null },
  { point: "pv_power", value: "4000", quality: "good", unit: "W", role_default: null, role_suggested: null },
  { point: "energy_today", value: "14.2", quality: "good", unit: "kWh", role_default: null, role_suggested: null },
  { point: "ac_voltage_l1", value: "231", quality: "good", unit: "V", role_default: null, role_suggested: null },
];

describe("the rows of the roles step", () => {
  it("adds the other power and energy values with no role where the profile suggests one", () => {
    expect(rolesFromTest(ENTITIES)).toEqual({ ac_power: "pv_production", pv_power: "none", energy_today: "none" });
  });

  it("shows nothing where the profile suggests no role", () => {
    expect(rolesFromTest(ENTITIES.slice(1))).toEqual({});
  });

  it("takes the suggestion of a point when it has no default", () => {
    const entities = [{ ...nth(ENTITIES, 0), role_default: null, role_suggested: "grid_import" }, nth(ENTITIES, 1)];
    expect(rolesFromTest(entities)).toEqual({ ac_power: "grid_import", pv_power: "none" });
  });

  it("sends no role for an added row left at none, but every role that was chosen", () => {
    const chosen = { ac_power: "none", pv_power: "none", energy_today: "house_consumption" };
    expect(entityRoles(chosen, ENTITIES)).toEqual({
      ac_power: { role: "none" },
      energy_today: { role: "house_consumption" },
    });
  });

  it("sends a role of a point the test does not know", () => {
    expect(entityRoles({ obis: "grid_import", empty: "" }, [])).toEqual({ obis: { role: "grid_import" } });
  });
});

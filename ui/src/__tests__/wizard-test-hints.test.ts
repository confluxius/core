import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import StepTest from "../components/wizard/StepTest.vue";
import { useWizard } from "../stores/wizard";

const ENTITY = { point: "import_power", value: "3205", quality: "valid", unit: "W", entity_type: "sensor", role_default: null, role_suggested: "grid_import", name_text: "Bezug Leistung", value_texts: {} };

describe("the notes of a plugin on the test step", () => {
  beforeEach(() => setActivePinia(createPinia()));

  it("shows each hint text of a successful test", () => {
    const wizard = useWizard();
    wizard.testResult = { ok: true, state: "ok", entities: [ENTITY], items: [], hint_texts: ["Vergeben Sie die Rollen nur an einem der beiden Geräte."] };
    const page = mount(StepTest);
    expect(page.findAll("[data-test=test-hint]").map((p) => p.text())).toEqual(["Vergeben Sie die Rollen nur an einem der beiden Geräte."]);
  });

  it("shows no note when the plugin has none", () => {
    const wizard = useWizard();
    wizard.testResult = { ok: true, state: "ok", entities: [ENTITY], items: [] };
    expect(mount(StepTest).find("[data-test=test-hint]").exists()).toBe(false);
  });
});

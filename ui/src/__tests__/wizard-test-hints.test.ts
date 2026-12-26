import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import StepTest from "../components/wizard/StepTest.vue";
import de from "../locales/de.json";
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

describe("a device that does not answer in time", () => {
  beforeEach(() => setActivePinia(createPinia()));

  function problemAt(kind: "serial" | "tcp" | "network", existing = ""): string {
    const wizard = useWizard();
    wizard.attachmentKind = kind;
    wizard.existingResource = existing;
    wizard.testResult = { ok: false, state: "failed", problem: "timeout", entities: [], items: [] };
    return mount(StepTest).get("[data-test=test-problem]").text();
  }

  it("names the settings of the line at a new serial connection", () => {
    const text = problemAt("serial");
    expect(text).toBe(de["wizard.test.problem.timeout_serial"]);
    for (const word of ["Baudrate", "Parität", "Geräteadresse"]) expect(text).toContain(word);
  });

  it("does not doubt the settings of a line another device uses already", () => {
    expect(problemAt("serial", "bus1")).toBe(de["wizard.test.problem.timeout_shared"]);
  });

  it.each(["tcp", "network"] as const)("keeps the plain text for %s", (kind) => {
    expect(problemAt(kind)).toBe(de["wizard.test.problem.timeout"]);
  });
});

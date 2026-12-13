import { mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it } from "vitest";
import OutputSettings from "../components/OutputSettings.vue";
import type { OutputItem, OutputKind } from "../api/types";
import { draftOf, type OutputDraft } from "../stores/outputDraft";
import { language } from "../text";
import { nth } from "./helpers";

function item(key: string, kind: OutputKind | null, settings: Partial<OutputItem["settings"]> = {}, extra: Partial<OutputItem> = {}): OutputItem {
  return {
    device_uid: "d",
    device_key: "AABB",
    instance: "hof",
    key,
    kind,
    editable: true,
    attached_choices: ["light", "socket", "door", "other"],
    settings: { allowed: false, attached: null, confirm: false, name: "", ...settings },
    withdrawn: false,
    blocked: null,
    values: [],
    ...extra,
  };
}

function open(drafts: OutputDraft[], props: Record<string, unknown> = {}) {
  return mount(OutputSettings, { props: { drafts, readonly: false, ...props } });
}

beforeEach(() => {
  language.value = "de";
});

describe("output settings", () => {
  it("allowing needs a choice of what is attached", async () => {
    const w = open([draftOf(item("relay_0", "switch"))]);
    const allow = w.get("[data-test=output-allow-relay_0]");
    expect(allow.attributes("disabled")).toBeDefined();
    expect(w.text()).toContain("Erst wählen, was angeschlossen ist.");
    await w.get("[data-test=output-attached-relay_0]").setValue("door");
    const emitted = w.emitted("update:drafts") as OutputDraft[][][];
    const next = nth(nth(emitted, emitted.length - 1), 0);
    expect(nth(next, 0).attached).toBe("door");
    expect(nth(next, 0).confirm).toBe(true);
  });

  it("a withdrawn release says why and how to undo it", () => {
    const w = open([draftOf(item("relay_0", "switch", {}, { withdrawn: true }))]);
    expect(w.text()).toContain("Die Freigabe wurde zurückgenommen");
    expect(w.text()).toContain("Speichern gibt ihn wieder frei.");
  });

  it("an output not reached since the start can only be locked", () => {
    const off = open([draftOf(item("relay_0", null, { allowed: false }))]);
    expect(off.text()).toContain("Gerät seit dem Start nicht erreicht; nur Sperren ist möglich.");
    expect(off.get("[data-test=output-allow-relay_0]").attributes("disabled")).toBeDefined();
    expect(off.get("[data-test=output-name-relay_0]").attributes("disabled")).toBeDefined();
    const on = open([draftOf(item("relay_0", null, { allowed: true, attached: "socket" }))]);
    expect(on.get("[data-test=output-allow-relay_0]").attributes("disabled")).toBeUndefined();
    expect(on.get("[data-test=output-attached-relay_0]").attributes("disabled")).toBeDefined();
  });

  it("read only shows where the file is", () => {
    const w = open([draftOf(item("relay_0", "switch"))], { readonly: true, where: "Steht in der Konfigurationsdatei." });
    expect(w.text()).toContain("Steht in der Konfigurationsdatei.");
    for (const field of ["allow", "attached", "confirm", "name"]) {
      expect(w.get(`[data-test=output-${field}-relay_0]`).attributes("disabled")).toBeDefined();
    }
  });
});

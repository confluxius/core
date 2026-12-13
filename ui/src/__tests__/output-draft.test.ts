import { describe, expect, it } from "vitest";
import type { OutputItem, OutputKind } from "../api/types";
import { confirmDefault, draftOf, outputsChange, shownInSettings, withAttached } from "../stores/outputDraft";
import { nth } from "./helpers";

function item(key: string, kind: OutputKind | null, settings: Partial<OutputItem["settings"]> = {}, extra: Partial<OutputItem> = {}): OutputItem {
  return {
    device_uid: "d",
    device_key: "AABB",
    instance: "hof",
    key,
    kind,
    editable: true,
    attached_choices: kind === "roller" ? ["cover", "door", "other"] : ["light", "socket", "door", "other"],
    settings: { allowed: false, attached: null, confirm: false, name: "", ...settings },
    withdrawn: false,
    blocked: null,
    values: [],
    ...extra,
  };
}

describe("output draft", () => {
  it("choosing door ticks confirm, choosing another choice clears it", () => {
    const d = draftOf(item("relay_0", "switch"));
    const door = withAttached(d, "door");
    expect(door.attached).toBe("door");
    expect(door.confirm).toBe(true);
    const socket = withAttached(door, "socket");
    expect(socket.confirm).toBe(false);
    expect(confirmDefault("door")).toBe(true);
    expect(confirmDefault("socket")).toBe(false);
    expect(confirmDefault(null)).toBe(false);
  });

  it("clearing attached also clears allowed", () => {
    const d = withAttached(draftOf(item("relay_0", "switch", { allowed: true, attached: "socket" })), null);
    expect(d.attached).toBeNull();
    expect(d.allowed).toBe(false);
  });

  it("sends all four fields of each changed output and nothing else", () => {
    const before = [
      draftOf(item("relay_0", "switch", { allowed: false })),
      draftOf(item("relay_1", "switch", { allowed: true, attached: "socket", name: "Pumpe" })),
    ];
    const now = [{ ...withAttached(nth(before, 0), "door"), allowed: true, name: "  Garagentor " }, nth(before, 1)];
    expect(outputsChange(before, now)).toEqual({
      AABB: { relay_0: { allowed: true, attached: "door", confirm: true, name: "Garagentor" } },
    });
  });

  it("no change gives null", () => {
    const drafts = [draftOf(item("relay_0", "switch"))];
    expect(outputsChange(drafts, drafts.map((d) => ({ ...d })))).toBeNull();
  });

  it("an output of kind value is not shown, an unknown one is", () => {
    expect(shownInSettings(item("x", "value"))).toBe(false);
    expect(shownInSettings(item("x", null))).toBe(true);
    expect(shownInSettings(item("x", "switch"))).toBe(true);
    expect(shownInSettings(item("x", "light"))).toBe(true);
    expect(shownInSettings(item("x", "roller"))).toBe(true);
  });
});

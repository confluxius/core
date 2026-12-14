import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { CompareRow } from "../compareChoice";
import DeviceProfileCheck from "../components/DeviceProfileCheck.vue";
import { useSession } from "../stores/session";
import { language } from "../text";
import { mockApi, reply } from "./helpers";

function r(point: string, comparable: boolean): CompareRow {
  return { point, label: point, value: "5", unit: "W", comparable };
}

const IN_USE = { profile: "p", variant: "modbus", content_hash: "h", model: "M", firmware: "F" };

beforeEach(() => {
  language.value = "de";
  setActivePinia(createPinia());
  useSession().token = "tok";
});
afterEach(() => vi.unstubAllGlobals());

describe("the question in the list of devices", () => {
  it("confirms the values it showed, even when the live values changed meanwhile", async () => {
    const api = mockApi({
      "POST /api/v1/setup/profile-check": reply(200, { profile_check: { compared: ["a"] } }),
      "GET /api/v1/integrations/i": reply(200, { revision: 3 }),
      "PATCH /api/v1/integrations/i": reply(200, { ok: true }),
      "GET /api/v1/devices/x/raw-values": reply(200, { kind: "none" }),
    });
    const wrapper = mount(DeviceProfileCheck, {
      props: {
        plugin: "dev",
        instance: "i",
        inUse: IN_USE,
        ask: true,
        fromFile: false,
        rows: [r("a", true), r("b", false)],
        input: { plugin: "dev", profile: "p", variant: "modbus", contentHash: "h", programVersion: "1", pluginVersion: null, model: "M", firmware: "F", attachment: "serial", points: [], warnings: [], date: "2026-12-13" },
        initialVerdict: "fails",
        loadRaws: () => Promise.resolve({ kind: "none" }),
        loadDay: () => Promise.resolve([]),
      },
    });
    await wrapper.setProps({ rows: [r("a", false), r("b", true)] });
    expect(wrapper.find("[data-test=question-row-a]").exists()).toBe(true);
    await wrapper.get("[data-test=question-yes]").trigger("click");
    await flushPromises();
    expect((api.calls.find((c) => c.key === "POST /api/v1/setup/profile-check")?.body as { compared: string[] }).compared).toEqual(["a"]);
  });
});

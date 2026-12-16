import { defined, instance } from "./helpers";
import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import { createMemoryHistory } from "vue-router";
import { ApiError } from "../api/client";
import type { ExportsReply, ExportTarget } from "../api/types";
import SendTo from "../components/exports/SendTo.vue";
import { createAppRouter } from "../router";
import { readWithExports } from "../stores/exportPair";
import { useDevices } from "../stores/devices";
import { language } from "../text";
import { EXPORT_ENTITIES, exportTarget } from "./exportHelpers";

/** Reads that answer with one revision after the other. */
function reads(details: number[], targets: number[]) {
  const calls = { details: 0, exports: 0 };
  return {
    calls,
    read: async () => ({ revision: defined(details[Math.min(calls.details++, details.length - 1)]) }),
    exports: async (): Promise<ExportsReply> => ({
      revision: defined(targets[Math.min(calls.exports++, targets.length - 1)]), items: [],
    }),
  };
}

describe("a device and the targets from one version", () => {
  it("one read when both name the same", async () => {
    const r = reads([7], [7]);
    const pair = await readWithExports(r.read, r.exports);
    expect([pair.details.revision, pair.exports?.revision]).toEqual([7, 7]);
    expect(r.calls).toEqual({ details: 1, exports: 1 });
  });
  it("reads both again when they differ", async () => {
    const r = reads([7, 8], [8, 8]);
    const pair = await readWithExports(r.read, r.exports);
    expect([pair.details.revision, pair.exports?.revision]).toEqual([8, 8]);
    expect(r.calls).toEqual({ details: 2, exports: 2 });
  });
  it("gives no targets when they keep differing", async () => {
    const r = reads([7, 8], [8, 9]);
    const pair = await readWithExports(r.read, r.exports);
    expect(pair.exports).toBeNull();
    expect(pair.details.revision).toBe(8);
    expect(r.calls).toEqual({ details: 2, exports: 2 });
  });
  it("gives no targets when they cannot be read, and passes on a failed read of the device", async () => {
    const refused = async (): Promise<never> => {
      throw new ApiError(503, "config_unavailable", {}, "no");
    };
    const pair = await readWithExports(async () => ({ revision: 7 }), refused);
    expect(pair.exports).toBeNull();
    await expect(readWithExports(refused, reads([7], [7]).exports)).rejects.toThrow(ApiError);
  });
});

async function open(targets: ExportTarget[]) {
  const pinia = createPinia();
  setActivePinia(pinia);
  useDevices().entities = EXPORT_ENTITIES.items;
  const router = createAppRouter(createMemoryHistory());
  return mount(SendTo, { props: { deviceUid: "m:a", targets, picks: {} }, global: { plugins: [pinia, router] } });
}

beforeEach(() => (language.value = "de"));

describe("send the data of a device to", () => {
  it("one row per target, with its stored choice", async () => {
    const wrapper = await open([
      exportTarget({ id: "keller", title: "MQTT im Keller", selection: { new_devices: false } }),
      exportTarget({ id: "ha" }),
    ]);
    expect(wrapper.text()).toContain("Daten senden an");
    expect(wrapper.text()).toContain("MQTT im Keller");
    expect(instance(wrapper.get("[data-test='choice-keller']").element, HTMLSelectElement).value).toBe("none");
    expect(instance(wrapper.get("[data-test='choice-ha']").element, HTMLSelectElement).value).toBe("all");
    await wrapper.get("[data-test='choice-ha']").setValue("some");
    expect(defined(defined(wrapper.emitted("update:picks")).at(-1))[0]).toEqual({ ha: ["p", "e", "u"] });
  });

  it("a target of the file has no field, and its lists are named", async () => {
    const wrapper = await open([exportTarget({ id: "datei", editable: false, file_filter: true })]);
    expect(wrapper.find("[data-test='choice-datei']").exists()).toBe(false);
    expect(wrapper.text()).toContain("datei");
    expect(wrapper.text()).toContain("steht in der Konfigurationsdatei");
    expect(wrapper.text()).toContain("die Datei filtert zusätzlich");
  });

  it("without a target links to the exports", async () => {
    const wrapper = await open([]);
    expect(wrapper.find("a[href='/exporte']").exists()).toBe(true);
  });
});

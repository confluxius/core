import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { buildReport, mailtoLink, type ProfileReportInput } from "../profileReport";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { language } from "../text";
import DevicesView from "../views/DevicesView.vue";
import { mockApi, reply, START } from "./helpers";

const DEVICES = {
  items: [
    { uid: "d1", integration: "dev", instance: "a", device_key: "k1", name: "Keller", manufacturer: "Example", model: "EX", firmware: null },
  ],
};

async function open(extra: Record<string, unknown>) {
  mockApi({
    "GET /api/v1/devices": reply(200, DEVICES),
    "GET /api/v1/entities": reply(200, { items: [] }),
    "GET /api/v1/states": reply(200, { items: [] }),
    "GET /api/v1/integrations": reply(200, { items: [{ id: "a", plugin: "dev", state: "running", ...extra }] }),
    "GET /api/v1/ui/start": reply(200, START),
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete");
  await router.isReady();
  const wrapper = mount(DevicesView, { global: { plugins: [pinia, router] } });
  await flushPromises();
  return wrapper;
}

const FILE = "device-profiles/device-a.yaml";

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => vi.unstubAllGlobals());

describe("the profile file of a device in the list", () => {
  it("names the file of a device", async () => {
    const w = await open({ profile_check_state: "not_required", profile_file: FILE, profile_newer: false });
    expect(w.get("[data-test=profile-file-d1]").text()).toContain(FILE);
    expect(w.find("[data-test=profile-newer-d1]").exists()).toBe(false);
  });

  it("says nothing about a device without a file", async () => {
    const w = await open({ profile_file: "" });
    expect(w.find("[data-test=profile-file-d1]").exists()).toBe(false);
    expect(w.find("[data-test=profile-newer-d1]").exists()).toBe(false);
  });

  it("tells that a changed profile is read only", async () => {
    const note = (await open({ profile_check_state: "modified", profile_file: FILE })).get("[data-test=profile-check-d1]");
    expect(note.text()).toBe("Profil lokal geändert – nur Lesen.");
  });

  it("says what is wrong with a profile file", async () => {
    const problem = { code: "device_profile_invalid", message: "Die Profildatei ist fehlerhaft (Zeile 2)." };
    const w = await open({ state: "config_invalid", profile_file: FILE, problem });
    expect(w.get("[data-test=profile-problem-d1]").text()).toContain("Zeile 2");
  });

  it("hints at a newer profile in the plugin", async () => {
    const w = await open({ profile_file: FILE, profile_newer: true });
    expect(w.get("[data-test=profile-newer-d1]").text()).toContain("Im Plugin gibt es einen neueren Profilstand");
  });

  it("reports a changed profile as such, without the path", async () => {
    const w = await open({ profile_check_state: "modified", profile_file: FILE });
    await w.get("[data-test=profile-feedback-d1]").trigger("click");
    const report = w.get("[data-test=feedback-preview]").text();
    expect(report).toContain("Profil lokal geändert: ja");
    expect(report).not.toContain("device-profiles");
  });
});

describe("the report", () => {
  const input: ProfileReportInput = {
    plugin: "eastron", profile: "sdm120", variant: "modbus", contentHash: "x", programVersion: "0.1.0",
    pluginVersion: null, model: "", firmware: "", attachment: "unknown", points: [], warnings: [],
    verdict: "works", note: "", date: "2026-12-04",
  };

  it("says nothing about local changes of an unchanged profile", () => {
    expect(buildReport(input)).not.toContain("lokal geändert");
  });

  it("carries the local change into the mail", () => {
    expect(decodeURIComponent(mailtoLink({ ...input, modified: true }))).toContain("Profil lokal geändert: ja");
  });
});

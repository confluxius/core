import { mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FEEDBACK_ADDRESS, buildReport, type ProfileReportInput } from "../profileReport";
import ProfileFeedback from "../components/ProfileFeedback.vue";
import { language } from "../text";

vi.mock("../clipboard", () => ({ copyText: vi.fn() }));
import { copyText } from "../clipboard";

const INPUT: Omit<ProfileReportInput, "verdict" | "note"> = {
  plugin: "growatt",
  profile: "mod_tl3x",
  variant: "rtu",
  contentHash: "abc123",
  programVersion: "0.1.0",
  pluginVersion: null,
  model: "MOD 10000TL3-X",
  firmware: "GH1.0",
  attachment: "serial",
  points: [{ point: "pv_power", value: "4200", unit: "W", verdict: "plausible", compared: true }],
  warnings: [],
  date: "2026-12-03",
};

function open(initialVerdict?: "works" | "partly" | "fails") {
  return mount(ProfileFeedback, { props: { input: INPUT, initialVerdict } });
}

beforeEach(() => {
  language.value = "de";
  vi.mocked(copyText).mockReset();
});
afterEach(() => vi.restoreAllMocks());

describe("ProfileFeedback", () => {
  it("shows the address and the report", () => {
    const w = open("works");
    expect(w.get('[data-test="feedback-address"]').text()).toContain(FEEDBACK_ADDRESS);
    expect(w.get('[data-test="feedback-preview"]').text()).toContain("pv_power");
    expect(w.get('[data-test="feedback-preview"]').text()).toContain("Läuft");
  });

  it("follows the verdict in preview and mail link", async () => {
    const w = open("works");
    await w.get('[data-test="feedback-verdict-fails"]').setValue(true);
    expect(w.get('[data-test="feedback-preview"]').text()).toContain("Läuft nicht");
    const href = w.get('[data-test="feedback-mail"]').attributes("href") ?? "";
    expect(decodeURIComponent(href)).toContain("Läuft nicht");
  });

  it("puts the note into the preview", async () => {
    const w = open("works");
    await w.get('[data-test="feedback-note"]').setValue("Display zeigt dasselbe");
    expect(w.get('[data-test="feedback-preview"]').text()).toContain("Display zeigt dasselbe");
  });

  it("copies the whole report and says so", async () => {
    vi.mocked(copyText).mockResolvedValue(true);
    const w = open("works");
    await w.get('[data-test="feedback-copy"]').trigger("click");
    await vi.waitFor(() => expect(w.find('[data-test="feedback-copied"]').exists()).toBe(true));
    expect(vi.mocked(copyText).mock.calls[0][0]).toBe(buildReport({ ...INPUT, verdict: "works", note: "" }));
  });

  it("says so when copying is not possible", async () => {
    vi.mocked(copyText).mockResolvedValue(false);
    const w = open("works");
    await w.get('[data-test="feedback-copy"]').trigger("click");
    await vi.waitFor(() => expect(w.find('[data-test="feedback-copy-failed"]').exists()).toBe(true));
  });

  it("saves the report as a file named after plugin and profile", async () => {
    const urls: Blob[] = [];
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: (b: Blob) => (urls.push(b), "blob:x") });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: () => undefined });
    const names: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      names.push(this.download);
    });
    const w = open("works");
    await w.get('[data-test="feedback-save"]').trigger("click");
    expect(names).toEqual(["profilrueckmeldung-growatt-mod_tl3x.txt"]);
    expect(urls).toHaveLength(1);
  });

  it("closes with the button and with Escape", async () => {
    const w = open("works");
    await w.get('[data-test="feedback-close"]').trigger("click");
    await w.get('[data-test="feedback-dialog"]').trigger("keydown.esc");
    expect(w.emitted("close")).toHaveLength(2);
  });
});

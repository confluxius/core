import { instance } from "./helpers";
import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { RawValues } from "../api/types";
import MeterFeedback from "../components/MeterFeedback.vue";
import ProfileFeedback from "../components/ProfileFeedback.vue";
import type { SendResult } from "../feedbackPost";
import { profileSubject, type ProfileReportInput } from "../profileReport";
import { language } from "../text";

vi.mock("../feedbackPost", async (original) => ({
  ...(await original<typeof import("../feedbackPost")>()),
  sendReport: vi.fn(),
}));
vi.mock("../clipboard", () => ({ copyText: vi.fn() }));
import { sendReport } from "../feedbackPost";

const INPUT: Omit<ProfileReportInput, "verdict" | "note"> = {
  plugin: "growatt",
  profile: "legacy_v305",
  variant: "modbus",
  contentHash: "abc123",
  programVersion: "0.5.0",
  pluginVersion: null,
  model: "1650S",
  firmware: "G.1.8",
  attachment: "serial",
  points: [{ point: "ac_power", value: "1200", unit: "W", verdict: "plausible", compared: true }],
  warnings: [],
  date: "2026-12-14",
};

const sent = vi.mocked(sendReport);

function profile() {
  return mount(ProfileFeedback, { props: { input: INPUT, initialVerdict: "works" } });
}

function meter() {
  const load = (): Promise<RawValues> => Promise.resolve({ kind: "message", message: null });
  return mount(MeterFeedback, { props: { programVersion: "0.5.0", known: [], load } });
}

beforeEach(() => {
  language.value = "de";
  sent.mockReset();
});
afterEach(() => {
  vi.clearAllMocks();
});

describe.each([
  ["profile", profile],
  ["meter", meter],
] as const)("direct sending of the %s feedback", (kind, open) => {
  it("offers sending as the main button and an empty field for the address", async () => {
    const w = open();
    await flushPromises();
    expect(w.get('[data-test="feedback-send"]').classes()).toContain("primary");
    expect(w.get('[data-test="feedback-mail"]').classes()).not.toContain("primary");
    expect(instance(w.get('[data-test="feedback-contact"]').element, HTMLInputElement).value).toBe("");
  });

  it("sends the shown report once, with the address apart from it", async () => {
    let finish: (r: SendResult) => void = () => undefined;
    sent.mockReturnValue(new Promise<SendResult>((resolve) => (finish = resolve)));
    const w = open();
    await flushPromises();
    await w.get('[data-test="feedback-contact"]').setValue("tester@example.org");
    await w.get('[data-test="feedback-send"]').trigger("click");
    await w.get('[data-test="feedback-send"]').trigger("click");
    expect(sent).toHaveBeenCalledTimes(1);
    const post = sent.mock.calls[0]?.[0];
    expect(post?.kind).toBe(kind);
    expect(post?.contact).toBe("tester@example.org");
    expect(post?.report).toBe(w.get('[data-test="feedback-preview"]').text());
    expect(post?.report).not.toContain("tester@example.org");
    expect(post?.subject).toBe(decodeURIComponent(/subject=([^&]*)/.exec(w.get('[data-test="feedback-mail"]').attributes("href") ?? "")?.[1] ?? ""));
    finish({ ok: true, id: "20261214-150000-abcdef" });
    await flushPromises();
    expect(w.get('[data-test="feedback-sent"]').text()).toBe("Gesendet, danke!");
    expect(w.get('[data-test="feedback-send"]').attributes("disabled")).toBeDefined();
  });

  it.each(["offline", "timeout", "rejected"] as const)("falls back to the mail when %s", async (reason) => {
    sent.mockResolvedValue({ ok: false, reason });
    const w = open();
    await flushPromises();
    await w.get('[data-test="feedback-send"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-test="feedback-send-failed"]').exists()).toBe(true);
    expect(w.get('[data-test="feedback-mail"]').classes()).toContain("primary");
    expect(w.get('[data-test="feedback-send"]').classes()).not.toContain("primary");
  });

  it("offers only sending at first; the other ways wait apart", async () => {
    const w = open();
    await flushPromises();
    const direct = w.get('[data-test="feedback-direct"]');
    const other = w.get('[data-test="feedback-other"]');
    expect(direct.find('[data-test="feedback-contact"]').exists()).toBe(true);
    expect(direct.find('[data-test="feedback-send"]').exists()).toBe(true);
    for (const way of ["feedback-mail", "feedback-copy", "feedback-save"]) {
      expect(other.find(`[data-test="${way}"]`).exists()).toBe(true);
      expect(direct.find(`[data-test="${way}"]`).exists()).toBe(false);
    }
    expect(other.find('[data-test="feedback-contact"]').exists()).toBe(false);
    expect(other.isVisible()).toBe(false);
    expect(direct.find('[data-test="feedback-close"]').exists()).toBe(false);
    expect(other.find('[data-test="feedback-close"]').exists()).toBe(false);
  });

  it("shows the other ways when sending fails", async () => {
    sent.mockResolvedValue({ ok: false, reason: "offline" });
    const w = open();
    await flushPromises();
    await w.get('[data-test="feedback-send"]').trigger("click");
    await flushPromises();
    expect(w.get('[data-test="feedback-other"]').isVisible()).toBe(true);
  });

  it("says when the report is too large to send", async () => {
    sent.mockResolvedValue({ ok: false, reason: "too_big" });
    const w = open();
    await flushPromises();
    await w.get('[data-test="feedback-send"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-test="feedback-send-too-big"]').exists()).toBe(true);
    expect(w.get('[data-test="feedback-mail"]').classes()).toContain("primary");
  });

  it("names an invalid address and sends nothing", async () => {
    const w = open();
    await flushPromises();
    await w.get('[data-test="feedback-contact"]').setValue("kein");
    await w.get('[data-test="feedback-send"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-test="feedback-contact-invalid"]').exists()).toBe(true);
    expect(sent).not.toHaveBeenCalled();
  });

  it("shows at the field when the website refuses the address", async () => {
    sent.mockResolvedValue({ ok: false, reason: "rejected", code: "contact" });
    const w = open();
    await flushPromises();
    await w.get('[data-test="feedback-send"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-test="feedback-contact-invalid"]').exists()).toBe(true);
    expect(w.find('[data-test="feedback-send-failed"]').exists()).toBe(false);
  });

  it("may send again after the report changed", async () => {
    sent.mockResolvedValue({ ok: true, id: "x" });
    const w = open();
    await flushPromises();
    await w.get('[data-test="feedback-send"]').trigger("click");
    await flushPromises();
    await w.get('[data-test="feedback-note"]').setValue("Nachtrag");
    expect(w.get('[data-test="feedback-send"]').attributes("disabled")).toBeUndefined();
    expect(w.find('[data-test="feedback-sent"]').exists()).toBe(false);
  });
});

describe("subjects", () => {
  it("names plugin, profile and verdict for a profile", () => {
    expect(profileSubject({ ...INPUT, verdict: "partly", note: "" })).toBe(
      "Profilrückmeldung: growatt legacy_v305 – Läuft teilweise",
    );
  });
});

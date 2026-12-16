import { flushPromises, mount } from "@vue/test-utils";
import type { RawValues } from "../api/types";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FEEDBACK_ADDRESS, buildReport, type ProfileReportInput } from "../profileReport";
import ProfileFeedback from "../components/ProfileFeedback.vue";
import { language } from "../text";

vi.mock("../clipboard", () => ({ copyText: vi.fn() }));
import { copyText } from "../clipboard";
import { nth } from "./helpers";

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
    expect(nth(vi.mocked(copyText).mock.calls, 0)[0]).toBe(buildReport({ ...INPUT, verdict: "works", note: "", rawsMissing: true }));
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

describe("a report too long for a mail link", () => {
  const many = {
    ...INPUT,
    points: Array.from({ length: 120 }, (_, n) => ({ point: `cell_voltage_${n}`, value: "3.301", unit: "V", verdict: "plausible", compared: n === 0 })),
  };

  it("says so before the mail opens and copies the whole report when it opens", async () => {
    vi.mocked(copyText).mockResolvedValue(true);
    const wrapper = mount(ProfileFeedback, { props: { input: many } });
    expect(wrapper.get("[data-test=feedback-too-long]").text()).toContain("Zwischenablage");
    expect(wrapper.find("[data-test=feedback-other] [data-test=feedback-too-long]").exists()).toBe(true);
    await wrapper.get("[data-test=feedback-mail]").trigger("click");
    expect(copyText).toHaveBeenCalledWith(buildReport({ ...many, verdict: "works", note: "", rawsMissing: true }));
  });

  it("says nothing and copies nothing when the report fits", async () => {
    const wrapper = open();
    expect(wrapper.find("[data-test=feedback-too-long]").exists()).toBe(false);
    await wrapper.get("[data-test=feedback-mail]").trigger("click");
    expect(copyText).not.toHaveBeenCalled();
  });
});

const RAWS: RawValues = {
  kind: "profile",
  blocks: [
    {
      profile: "mod_tl3x",
      variant: "rtu",
      addressing: "register",
      defaults: {},
      groups: [{ group: "main", started_at: "2026-12-12T09:00:05Z", error: null, requests: [] }],
      points: [
        {
          point: "ac_power",
          group: "main",
          role: "measured",
          address: { table: "input", address: 35, width: 2 },
          decode: "u32",
          raw: [0, 4320],
          raw_kind: "words",
          truncated: false,
          decoded: "4320",
          value: "4320",
          unit: "W",
          quality: "valid",
          reason: null,
          refs: [],
        },
      ],
      withheld: 0,
    },
  ],
};

function withLoader(initialVerdict: "works" | "partly" | "fails", loadRaws = vi.fn(() => Promise.resolve(RAWS))) {
  const wrapper = mount(ProfileFeedback, { props: { input: INPUT, initialVerdict, loadRaws } });
  return { wrapper, loadRaws };
}

const preview = (w: ReturnType<typeof open>) => w.get('[data-test="feedback-preview"]').text();

describe("raw data in the feedback dialog", () => {
  it("is always attached, also when the device works, without a box to tick", async () => {
    const { wrapper, loadRaws } = withLoader("works");
    await flushPromises();
    expect(loadRaws).toHaveBeenCalledTimes(1);
    expect(wrapper.find('[data-test="feedback-raws"]').exists()).toBe(false);
    expect(preview(wrapper)).toContain("ac_power = 4320 W");
  });

  it("is loaded once, whatever the verdict", async () => {
    const { wrapper, loadRaws } = withLoader("fails");
    await wrapper.get('[data-test="feedback-verdict-partly"]').setValue(true);
    await flushPromises();
    expect(loadRaws).toHaveBeenCalledTimes(1);
  });

  it("does not say they are missing before the loading has begun", () => {
    const { wrapper } = withLoader("fails", vi.fn(() => new Promise<RawValues>(() => undefined)));
    expect(preview(wrapper)).not.toContain("Rohwerte: nicht verfügbar");
  });

  it("says that it is loading", async () => {
    const { wrapper } = withLoader("fails", vi.fn(() => new Promise<RawValues>(() => undefined)));
    await flushPromises();
    expect(wrapper.find('[data-test="feedback-raws-loading"]').exists()).toBe(true);
  });

  it("says in the report when they cannot be loaded, and the report can still be sent", async () => {
    const { wrapper } = withLoader("fails", vi.fn(() => Promise.reject(new Error("no"))));
    await flushPromises();
    expect(wrapper.find('[data-test="feedback-raws-failed"]').exists()).toBe(true);
    expect(preview(wrapper)).toContain("Rohwerte: nicht verfügbar");
    expect(wrapper.find('[data-test="feedback-copy"]').exists()).toBe(true);
  });

  it("takes raw data that is already there", async () => {
    const wrapper = mount(ProfileFeedback, { props: { input: INPUT, initialVerdict: "fails", raws: RAWS } });
    await flushPromises();
    expect(preview(wrapper)).toContain("ac_power = 4320 W");
    expect(wrapper.find('[data-test="feedback-raws-loading"]').exists()).toBe(false);
  });

  it("says that they are missing when there is no way to get them", () => {
    expect(preview(open("works"))).toContain("Rohwerte: nicht verfügbar");
  });

  it("says when the device has not been read yet", async () => {
    const { wrapper } = withLoader("fails", vi.fn(() => Promise.resolve<RawValues>({ kind: "none" })));
    await flushPromises();
    expect(preview(wrapper)).toContain("Kein Lesedurchlauf");
  });
});

describe("the last 24 hours in the feedback dialog", () => {
  const DAY = [{ point: "pv_power", unit: "W", minimum: "0", mean: "1200", maximum: "4300", increase: null }];

  it("are loaded and added to the report", async () => {
    const loadDay = vi.fn(() => Promise.resolve(DAY));
    const wrapper = mount(ProfileFeedback, { props: { input: INPUT, initialVerdict: "works", loadDay } });
    await flushPromises();
    expect(loadDay).toHaveBeenCalledTimes(1);
    expect(preview(wrapper)).toContain("pv_power=0/1200/4300 W");
  });

  it("are left out without a word when they cannot be loaded", async () => {
    const loadDay = vi.fn(() => Promise.reject(new Error("503")));
    const wrapper = mount(ProfileFeedback, { props: { input: INPUT, initialVerdict: "works", loadDay } });
    await flushPromises();
    expect(preview(wrapper)).not.toContain("24 Stunden");
    expect(wrapper.find('[role="alert"]').exists()).toBe(false);
  });
});

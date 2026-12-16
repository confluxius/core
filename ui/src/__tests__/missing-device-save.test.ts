import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useSubmission, type ConnectionChoice } from "../stores/submission";
import { language } from "../text";
import MissingDeviceView from "../views/MissingDeviceView.vue";
import { mockApi, reply, START, defined, instance, readPath, nth } from "./helpers";
import type { SendResult } from "../feedbackPost";

vi.mock("../feedbackPost", async (original) => ({
  ...(await original<typeof import("../feedbackPost")>()),
  sendReport: vi.fn(),
}));
import { sendReport } from "../feedbackPost";
const posted = vi.mocked(sendReport);

const PREVIEW = "POST /api/v1/setup/submission/preview";
const DELETE = "DELETE /api/v1/setup/submission/d1";
const RLO = String.fromCharCode(0x202e);

function shown(extra: Record<string, unknown> = {}) {
  const text = JSON.stringify({ device: { manufacturer: "Acme", model: "Meter 5" }, note: `a${RLO}b <img src=x> GEHEIM-INHALT` });
  return {
    filename: "geraet-Acme-Meter5.json",
    text,
    view: "Antwort: <img src=x>",
    state: "checked",
    replaced: [],
    has_readings: true,
    captures: [{ label: "ruhig", dropped: false, blocks: [{ table: "holding", start: 100, count: 20 }] }],
    ...extra,
  };
}

type Routes = Parameters<typeof mockApi>[0];

let mounted: VueWrapper | null = null;

/** The wizard with one capture taken, on the preview step. */
async function preview(extra: Routes = {}, answer: Record<string, unknown> = {}, facts?: (s: ReturnType<typeof useSubmission>) => void) {
  const api = mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/system/ports": reply(200, { ports: [] }),
    [PREVIEW]: reply(200, shown(answer)),
    [DELETE]: reply(204),
    ...extra,
  });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/geraete/fehlt");
  await router.isReady();
  const wrapper = mount(MissingDeviceView, { global: { plugins: [pinia, router] }, attachTo: document.body });
  mounted = wrapper;
  await flushPromises();
  const store = useSubmission();
  store.facts.manufacturer = "Acme";
  store.facts.model = "Meter 5";
  store.connection = "modbus_tcp";
  store.draft = "d1";
  store.taken = 1;
  facts?.(store);
  store.step = store.steps.indexOf("preview");
  await flushPromises();
  return { wrapper, api, router, store };
}

async function click(w: VueWrapper, test: string) {
  await w.get(`[data-test='${test}']`).trigger("click");
  await flushPromises();
}

const next = (w: VueWrapper) => w.get<HTMLButtonElement>("[data-test=wizard-next]");
const sent = (api: ReturnType<typeof mockApi>, key = PREVIEW) => api.calls.filter((c) => c.key === key);

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
  document.body.innerHTML = "";
});
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("preview of a submission", () => {
  const field = (w: VueWrapper) => w.get<HTMLTextAreaElement>("[data-test=file-text]");

  it("shows the whole file in a field the person can change, with one hint", async () => {
    const { wrapper, api } = await preview();
    expect(sent(api)).toHaveLength(1);
    expect(sent(api)[0]?.body).toEqual({
      draft: "d1",
      facts: { manufacturer: "Acme", model: "Meter 5" },
      edits: { words: [], captures: [] },
    });
    expect(field(wrapper).element.value).toContain("GEHEIM-INHALT");
    expect(field(wrapper).element.value).toContain("<img src=x>");
    expect(wrapper.find("img").exists()).toBe(false);
    expect(wrapper.get("[data-test=personal]").text()).toContain("persönliche Daten");
    expect(next(wrapper).element.disabled).toBe(false);
  });

  it.each([
    ["www.buderus.de", "https://www.buderus.de"],
    ["  buderus.de/doku  ", "https://buderus.de/doku"],
    ["http://buderus.de/a", "http://buderus.de/a"],
    ["HTTPS://buderus.de", "HTTPS://buderus.de"],
  ])("sends the link %j as %j, so that a missing https:// is no reason to refuse it", async (typed, sent_) => {
    const { api } = await preview({}, {}, (s) => (s.facts.document_url = typed));
    expect(readPath(nth(sent(api), 0).body, "facts", "document_url")).toBe(sent_);
  });

  it("writes direction and control characters as escapes, so that the text reads as it is", async () => {
    const { wrapper } = await preview();
    expect(field(wrapper).element.value).not.toContain(RLO);
    expect(field(wrapper).element.value).toContain(String.fromCharCode(92) + "u202e");
    expect(() => JSON.parse(field(wrapper).element.value)).not.toThrow();
  });

  it("keeps what was changed when the person goes back and forward", async () => {
    const { wrapper, api } = await preview();
    await field(wrapper).setValue('{"device": {"model": "geändert"}}');
    await click(wrapper, "wizard-back");
    await click(wrapper, "wizard-next");
    expect(field(wrapper).element.value).toBe('{"device": {"model": "geändert"}}');
    expect(sent(api)).toHaveLength(1);
  });

  it.each([
    ["a fact", (s: ReturnType<typeof useSubmission>) => (s.facts.note = "neu")],
    ["a new capture", (s: ReturnType<typeof useSubmission>) => (s.taken = 2)],
  ])("builds the file again after %s changed in front", async (_name, change) => {
    const { wrapper, api, store } = await preview();
    await field(wrapper).setValue("{}");
    await click(wrapper, "wizard-back");
    change(store);
    await click(wrapper, "wizard-next");
    expect(sent(api)).toHaveLength(2);
    expect(field(wrapper).element.value).toContain("GEHEIM-INHALT");
  });

  it.each(["", "kein json", "[1, 2]", "null", '{"a": '])("does not go on with the text %j and says so", async (text) => {
    const { wrapper } = await preview();
    await field(wrapper).setValue(text);
    expect(next(wrapper).element.disabled).toBe(true);
    expect(wrapper.find("[data-test=text-invalid]").exists()).toBe(true);
  });

  it("does not go on with the old text when building it again fails", async () => {
    let calls = 0;
    const refused = reply(422, { error: { code: "document_not_public", params: {}, message: "x" } });
    const { wrapper, store } = await preview({
      [PREVIEW]: () => (++calls === 1 ? reply(200, shown()) : refused),
    });
    await click(wrapper, "wizard-back");
    store.facts.document_url = "http://192.168.1.5/x";
    await click(wrapper, "wizard-next");
    expect(calls).toBe(2);
    expect(next(wrapper).element.disabled).toBe(true);
  });

  it("does not let the person change the text while it is built again", async () => {
    let answer: (r: Response) => void = () => {};
    let calls = 0;
    const { wrapper, store } = await preview({
      [PREVIEW]: () => (++calls === 1 ? reply(200, shown()) : new Promise<Response>((done) => (answer = done))),
    });
    await click(wrapper, "wizard-back");
    store.facts.note = "neu";
    await click(wrapper, "wizard-next");
    expect(field(wrapper).element.readOnly).toBe(true);
    answer(reply(200, shown()));
    await flushPromises();
    expect(field(wrapper).element.readOnly).toBe(false);
  });

  it("has nothing of the redaction any more", async () => {
    const { wrapper } = await preview();
    for (const test of ["words", "drop-0", "blank-0-start-0", "update-preview", "unchecked", "no-data"]) {
      expect(wrapper.find(`[data-test='${test}']`).exists()).toBe(false);
    }
  });

  it("leads back to the device when a fact is refused", async () => {
    const refused = reply(422, { error: { code: "document_not_public", params: {}, message: "x" } });
    const { wrapper, store } = await preview({ [PREVIEW]: refused });
    expect(next(wrapper).element.disabled).toBe(true);
    await click(wrapper, "to-device");
    expect(store.steps[store.step]).toBe("device");
  });
});

describe("saving a submission", () => {
  async function saved(answer: Record<string, unknown> = {}, edited?: string) {
    const opened = await preview({}, answer);
    if (edited !== undefined) await opened.wrapper.get("[data-test=file-text]").setValue(edited);
    await click(opened.wrapper, "wizard-next");
    return opened;
  }

  function capture() {
    const blobs: Blob[] = [];
    URL.createObjectURL = vi.fn((made: Blob | MediaSource) => {
      blobs.push(instance(made, Blob));
      return "blob:x";
    });
    URL.revokeObjectURL = vi.fn();
    const names: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      names.push(this.download);
    });
    return { blobs, names };
  }

  it("downloads exactly the text in the field under the name the platform suggested", async () => {
    const { blobs, names } = capture();
    const edited = '{"device": {"manufacturer": "Acme", "model": "Meter 6"},\n "note": "ohne Namen"}';
    const { wrapper } = await saved({}, edited);
    await click(wrapper, "download");
    expect(names).toEqual(["geraet-Acme-Meter5.json"]);
    expect(await defined(blobs[0]).text()).toBe(edited);
  });

  it("names the edited device in the mail, and the link carries nothing of the file", async () => {
    const edited = '{"device": {"manufacturer": "Acme", "model": "Meter 6"}, "note": "GEHEIM-INHALT"}';
    const { wrapper } = await saved({}, edited);
    const link = decodeURIComponent(wrapper.get("[data-test=mail]").attributes("href") ?? "");
    expect(link.startsWith("mailto:profile@confluxius.com?subject=Neues Gerät: Acme Meter 6")).toBe(true);
    expect(link).not.toContain("GEHEIM-INHALT");
    expect(wrapper.text()).toContain("profile@confluxius.com");
    expect(wrapper.find("[data-test=no-readings]").exists()).toBe(false);
  });

  it("still names the device when the edited text has no device", async () => {
    const { wrapper } = await saved({}, '{"a": 1}');
    const link = decodeURIComponent(wrapper.get("[data-test=mail]").attributes("href") ?? "");
    expect(link.startsWith("mailto:profile@confluxius.com?subject=Neues Gerät:&body=")).toBe(true);
    expect(link).toContain("ich möchte ein neues Gerät einreichen.");
  });

  it("names only text and numbers of the device in the mail, nothing else of the file", async () => {
    const { wrapper } = await saved({}, '{"device": {"manufacturer": {"name": "Acme"}, "model": 6}}');
    const link = decodeURIComponent(wrapper.get("[data-test=mail]").attributes("href") ?? "");
    expect(link.startsWith("mailto:profile@confluxius.com?subject=Neues Gerät: 6&body=")).toBe(true);
    expect(link).not.toContain("[object Object]");
  });

  it("asks in the mail to paste the copied report or to attach the file", async () => {
    const { wrapper } = await saved();
    const link = decodeURIComponent(wrapper.get("[data-test=mail]").attributes("href") ?? "");
    const body = link.slice(link.indexOf("&body=") + "&body=".length);
    expect(body).toContain("ich möchte ein neues Gerät einreichen: Acme Meter 5.");
    expect(body).toContain("„Bericht kopieren“");
    expect(body).toContain("Strg+V");
    expect(body).toContain("geraet-Acme-Meter5.json");
  });

  describe("copying the report", () => {
    function clipboard(write: (text: string) => Promise<void>) {
      Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: write } });
    }
    afterEach(() => {
      Reflect.deleteProperty(navigator, "clipboard");
    });

    it("puts exactly the text of the field into the clipboard and says so", async () => {
      const copied: string[] = [];
      clipboard(async (text) => void copied.push(text));
      const edited = '{"device": {"model": "Meter 6"},\n "note": "ohne Namen"}';
      const { wrapper } = await saved({}, edited);
      await click(wrapper, "copy");
      expect(copied).toEqual([edited]);
      expect(wrapper.get("[data-test=copied]").text()).toContain("Zwischenablage");
    });

    it("says when nothing could be copied", async () => {
      clipboard(async () => Promise.reject(new Error("refused")));
      document.execCommand = vi.fn(() => false);
      const { wrapper } = await saved();
      await click(wrapper, "copy");
      expect(wrapper.find("[data-test=copied]").exists()).toBe(false);
      expect(wrapper.get("[data-test=copy-failed]").text()).toContain("Datei speichern");
    });
  });

  it("repeats the warning about missing readings", async () => {
    const { wrapper } = await saved({ has_readings: false });
    expect(wrapper.find("[data-test=no-readings]").exists()).toBe(true);
  });

  it.each<ConnectionChoice>(["unknown", "other"])("does not ask for readings that could not be typed with the connection %s", async (choice) => {
    const opened = await preview({}, { has_readings: false }, (s) => (s.connection = choice));
    await click(opened.wrapper, "wizard-next");
    expect(opened.wrapper.find("[data-test=no-readings]").exists()).toBe(false);
  });

  it("discards the draft when done", async () => {
    const { wrapper, api, router, store } = await saved();
    await click(wrapper, "done");
    expect(sent(api, DELETE)).toHaveLength(1);
    expect(store.draft).toBeNull();
    await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("devices"));
  });
});

describe("sending a submission directly", () => {
  beforeEach(() => {
    posted.mockReset();
  });

  async function onSave(edited?: string) {
    const opened = await preview();
    if (edited !== undefined) await opened.wrapper.get("[data-test=file-text]").setValue(edited);
    await click(opened.wrapper, "wizard-next");
    return opened;
  }

  it("offers sending first, with an empty field for the address", async () => {
    const { wrapper } = await onSave();
    expect(wrapper.get("[data-test=send]").classes()).toContain("primary");
    expect(wrapper.get("[data-test=download]").classes()).not.toContain("primary");
    expect(wrapper.get("[data-test=mail]").classes()).not.toContain("primary");
    expect(instance(wrapper.get("[data-test=contact]").element, HTMLInputElement).value).toBe("");
  });

  it("sends exactly the text of the field once, named like the mail", async () => {
    let finish: (r: SendResult) => void = () => undefined;
    posted.mockReturnValue(new Promise<SendResult>((resolve) => (finish = resolve)));
    const edited = '{"device": {"manufacturer": "Acme", "model": "Meter 6"}}';
    const { wrapper } = await onSave(edited);
    await wrapper.get("[data-test=contact]").setValue("tester@example.org");
    await click(wrapper, "send");
    await click(wrapper, "send");
    expect(posted).toHaveBeenCalledTimes(1);
    expect(posted.mock.calls[0]?.[0]).toEqual({
      kind: "device",
      subject: "Neues Gerät: Acme Meter 6",
      report: edited,
      contact: "tester@example.org",
    });
    finish({ ok: true, id: "20261214-160000-abcdef" });
    await flushPromises();
    expect(wrapper.get("[data-test=sent]").text()).toBe("Gesendet, danke!");
    expect(wrapper.get("[data-test=send]").attributes("disabled")).toBeDefined();
  });

  it("falls back to the mail when sending fails", async () => {
    const { wrapper } = await onSave();
    posted.mockResolvedValue({ ok: false, reason: "offline" });
    await click(wrapper, "send");
    await flushPromises();
    expect(wrapper.find("[data-test=send-failed]").exists()).toBe(true);
    expect(wrapper.get("[data-test=save-other]").isVisible()).toBe(true);
    expect(wrapper.get("[data-test=mail]").classes()).toContain("primary");
    expect(wrapper.get("[data-test=send]").classes()).not.toContain("primary");
  });

  it("says when the file is too large to send", async () => {
    const { wrapper } = await onSave();
    posted.mockResolvedValue({ ok: false, reason: "too_big" });
    await click(wrapper, "send");
    await flushPromises();
    expect(wrapper.find("[data-test=send-too-big]").exists()).toBe(true);
  });

  it("names an invalid address and sends nothing", async () => {
    const { wrapper } = await onSave();
    await wrapper.get("[data-test=contact]").setValue("kein");
    await click(wrapper, "send");
    expect(wrapper.find("[data-test=contact-invalid]").exists()).toBe(true);
    expect(posted).not.toHaveBeenCalled();
  });

  it("shows at the field when the website refuses the address", async () => {
    const { wrapper } = await onSave();
    posted.mockResolvedValue({ ok: false, reason: "rejected", code: "contact" });
    await click(wrapper, "send");
    await flushPromises();
    expect(wrapper.find("[data-test=contact-invalid]").exists()).toBe(true);
    expect(wrapper.find("[data-test=send-failed]").exists()).toBe(false);
  });

  it("cannot send a text that is no JSON object", async () => {
    const { wrapper, store } = await onSave();
    store.text = "kein json";
    await flushPromises();
    expect(wrapper.get("[data-test=send]").attributes("disabled")).toBeDefined();
  });

  it("may send again after the text changed", async () => {
    const { wrapper, store } = await onSave();
    posted.mockResolvedValue({ ok: true, id: "x" });
    await click(wrapper, "send");
    await flushPromises();
    store.text = '{"device": {"model": "Meter 7"}}';
    await flushPromises();
    expect(wrapper.find("[data-test=sent]").exists()).toBe(false);
    expect(wrapper.get("[data-test=send]").attributes("disabled")).toBeUndefined();
  });
});

describe("the buttons of the last step", () => {
  it("stand in the step, sending apart from the other ways; only done stays below", async () => {
    const { wrapper } = await preview();
    await click(wrapper, "wizard-next");
    const direct = wrapper.get("[data-test=save-direct]");
    const other = wrapper.get("[data-test=save-other]");
    expect(direct.find("[data-test=contact]").exists()).toBe(true);
    expect(direct.find("[data-test=send]").exists()).toBe(true);
    for (const test of ["download", "copy", "mail"]) {
      expect(other.find(`[data-test=${test}]`).exists()).toBe(true);
      expect(wrapper.find(`.wizard .actions [data-test=${test}]`).exists()).toBe(false);
    }
    expect(wrapper.find(".wizard .actions [data-test=send]").exists()).toBe(false);
    expect(wrapper.find(".wizard .actions [data-test=done]").exists()).toBe(true);
    expect(wrapper.find(".wizard .actions [data-test=wizard-cancel]").exists()).toBe(false);
    expect(other.isVisible()).toBe(false);
  });

  it("names the manual as a PDF where it shows without unfolding", async () => {
    const { wrapper } = await preview();
    await click(wrapper, "wizard-next");
    expect(wrapper.get("[data-test=save-direct] [data-test=manual]").text()).toContain("PDF");
  });
});

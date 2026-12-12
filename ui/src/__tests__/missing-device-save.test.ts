import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { createAppRouter } from "../router";
import { useSession } from "../stores/session";
import { useSubmission } from "../stores/submission";
import { language } from "../text";
import MissingDeviceView from "../views/MissingDeviceView.vue";
import { mockApi, reply, START } from "./helpers";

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
    expect((sent(api)[0]?.body as { facts: Record<string, string> }).facts.document_url).toBe(sent_);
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
    URL.createObjectURL = vi.fn((blob: Blob) => (blobs.push(blob), "blob:x")) as typeof URL.createObjectURL;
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
    expect(await blobs[0]!.text()).toBe(edited);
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
      delete (navigator as unknown as Record<string, unknown>).clipboard;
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

  it.each(["unknown", "other"])("does not ask for readings that could not be typed with the connection %s", async (choice) => {
    const opened = await preview({}, { has_readings: false }, (s) => (s.connection = choice as never));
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

describe("the buttons of the last step", () => {
  it("stand in one row", async () => {
    const { wrapper } = await preview();
    await click(wrapper, "wizard-next");
    for (const test of ["download", "copy", "mail", "done"]) {
      expect(wrapper.find(`.wizard .actions [data-test=${test}]`).exists()).toBe(true);
    }
  });
});

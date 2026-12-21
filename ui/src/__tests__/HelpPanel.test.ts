import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import AppShell from "../components/AppShell.vue";
import EntityPicker from "../components/rules/EntityPicker.vue";
import { createAppRouter } from "../router";
import { useHelp } from "../stores/help";
import { useSession } from "../stores/session";
import { language } from "../text";
import { entityRecord, mockApi, reply, START } from "./helpers";

const PAGES: Record<string, { title: string; html: string }> = {
  a: {
    title: "Seite A",
    html: '<h2 id="hilfe-ziel">Ziel</h2><p><a href="#x" data-help-page="b" data-help-anchor="x">weiter</a></p>',
  },
  b: { title: "Seite B", html: '<h2 id="hilfe-x">X</h2>' },
  slow: { title: "Langsam", html: "<p>spät</p>" },
  m: {
    title: "Handbuch",
    html: [
      '<h1 id="hilfe-handbuch">Handbuch</h1><p>Einleitung</p>',
      '<h2 id="hilfe-eins">Eins</h2><p>erstens <a href="#x" data-help-page="b" data-help-anchor="x">nach X</a>',
      '<a href="#x" data-help-page="b" data-help-anchor="x">nochmal X</a>',
      '<a href="#zwei" data-help-page="m" data-help-anchor="zwei">zu Zwei</a>',
      '<a href="#eins-a" data-help-page="m" data-help-anchor="eins-a">eigener</a></p>',
      '<h3 id="hilfe-eins-a">Eins A</h3><p>unterpunkt</p>',
      '<h2 id="hilfe-zwei">Zwei</h2><p>zweitens</p>',
      '<h2 id="hilfe-drei">Drei</h2><p>drittens</p>',
    ].join(""),
  },
  many: {
    title: "Viele",
    html:
      '<h2 id="hilfe-start">Start</h2><p>' +
      Array.from({ length: 9 }, (_, i) => `<a data-help-page="b" data-help-anchor="x${i}">Ziel ${i}</a>`).join(" ") +
      "</p>",
  },
};

/** Holds back the answer for the page `slow` until `release()` is called. */
let release: () => void = () => {};
let gate: Promise<void> = Promise.resolve();
function holdSlow(): void {
  gate = new Promise<void>((resolve) => {
    release = resolve;
  });
}

/** The help pages come from here; every other request goes to the API mock set up before. */
function stubFetch(broken: boolean, fetched: string[]) {
  const api = globalThis.fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      if (!url.includes("/hilfe/")) return api(url, init);
      fetched.push(url);
      const name = /\/hilfe\/de\/(\w+)\.json$/.exec(url)?.[1] ?? "";
      if (name === "slow") await gate;
      if (broken || !(name in PAGES)) return reply(404);
      return reply(200, PAGES[name]);
    }),
  );
}

/** Every wrapper of a test; all are unmounted afterwards so no panel keeps its listeners. */
const mounted: VueWrapper[] = [];

async function shell(broken = false) {
  const fetched: string[] = [];
  mockApi({
    "GET /api/v1/ui/start": reply(200, START),
    "GET /api/v1/health": reply(200, { status: "ok", mode: "normal", version: "1" }),
    "GET /api/v1/system/update": reply(503, { detail: "x" }),
    "POST /api/v1/auth/logout": reply(204),
  });
  const pinia = createPinia();
  stubFetch(broken, fetched);
  setActivePinia(pinia);
  /* the store of this shell: leftovers of earlier tests can switch the active pinia later */
  const help = useHelp();
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push("/stammdaten");
  await router.isReady();
  const wrapper = mount(AppShell, {
    attachTo: document.body,
    slots: { default: "<p>inhalt</p>" },
    global: { plugins: [pinia, router] },
  });
  mounted.push(wrapper);
  await flushPromises();
  return Object.assign(wrapper, { fetched, help });
}

function focusOf(element: Element): void {
  if (element instanceof HTMLElement) element.focus();
}

let scrolled: string[] = [];
const tops = new WeakMap<Element, number>();

/** Fake layout: the target sits 300px down the page, the panel starts at 100px. */
function rect(this: Element): DOMRect {
  let top = 0;
  if (this.id === "hilfe-ziel" || this.id === "hilfe-eins") top = 300;
  else if (this.id === "hilfe-x") top = 500;
  else if (this.classList.contains("help-panel")) top = 100;
  return new DOMRect(0, top, 0, 0);
}

/** The stub keeps the change listeners, so a test can resize the "window". */
let resized: ((matches: boolean) => void) | null = null;

function narrow(matches: boolean): void {
  const listeners = new Set<(event: { matches: boolean }) => void>();
  resized = (now) => {
    for (const listener of listeners) listener({ matches: now });
  };
  vi.stubGlobal("matchMedia", (media: string) => ({
    matches,
    media,
    addEventListener: (_type: string, listener: (event: { matches: boolean }) => void) => listeners.add(listener),
    removeEventListener: (_type: string, listener: (event: { matches: boolean }) => void) => listeners.delete(listener),
  }));
}

const originals = {
  rect: Element.prototype.getBoundingClientRect,
  scrollIntoView: Element.prototype.scrollIntoView,
  scrollTop: Object.getOwnPropertyDescriptor(Element.prototype, "scrollTop"),
};

beforeEach(() => {
  language.value = "de";
  scrolled = [];
  holdSlow();
  release();
  Element.prototype.scrollIntoView = function (this: Element) {
    scrolled.push(this.id);
  };
  Element.prototype.getBoundingClientRect = rect;
  Object.defineProperty(Element.prototype, "scrollTop", {
    get(this: Element) {
      return tops.get(this) ?? 0;
    },
    set(this: Element, value: number) {
      tops.set(this, value);
    },
    configurable: true,
  });
});
afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  resized = null;
  document.body.innerHTML = "";
  Element.prototype.getBoundingClientRect = originals.rect;
  Element.prototype.scrollIntoView = originals.scrollIntoView;
  if (originals.scrollTop) Object.defineProperty(Element.prototype, "scrollTop", originals.scrollTop);
  else Reflect.deleteProperty(Element.prototype, "scrollTop");
});

describe("help panel", () => {
  it("opens at the topic of the route and is closed before", async () => {
    const wrapper = await shell();
    expect(wrapper.find("[data-test=help-panel]").exists()).toBe(false);
    expect(wrapper.get("[data-test=help-button]").attributes("aria-expanded")).toBe("false");
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    expect(wrapper.get("[data-test=help-button]").attributes("aria-expanded")).toBe("true");
    expect(wrapper.find("[data-test=help-panel]").exists()).toBe(true);
  });

  it("scrolls to the anchor", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "a", anchor: "ziel", whole: true });
    await flushPromises();
    expect(wrapper.get("[data-test=help-panel] h2#help-title").text()).toBe("Seite A");
    expect(wrapper.get("[data-test=help-panel]").element.scrollTop).toBe(200);
  });

  it("scrolls only the panel, never the page", async () => {
    const wrapper = await shell();
    const page = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    wrapper.help.open({ page: "a", anchor: "ziel", whole: true });
    await flushPromises();
    expect(scrolled).toEqual([]);
    expect(page).not.toHaveBeenCalled();
    expect(wrapper.get("[data-test=help-panel]").element.scrollTop).toBe(200);
  });

  it("follows a link to another page", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "a", anchor: "ziel" });
    await flushPromises();
    await wrapper.get("[data-help-page=b]").trigger("click");
    await flushPromises();
    expect(wrapper.fetched.some((u) => u.endsWith("/b.json"))).toBe(true);
    expect(wrapper.get("#help-title").text()).toBe("Seite B");
    expect(wrapper.get("[data-test=help-panel]").element.scrollTop).toBe(0);
  });

  it("shows the notice in English, not in German", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "a", anchor: "ziel" });
    await flushPromises();
    expect(wrapper.find("[data-test=help-german-only]").exists()).toBe(false);
    language.value = "en";
    await flushPromises();
    expect(wrapper.get("[data-test=help-german-only]").text()).toBe("This guide is available in German only.");
  });

  it("shows unavailable when the fetch fails, the page keeps working", async () => {
    const wrapper = await shell(true);
    wrapper.help.open({ page: "a", anchor: "ziel" });
    await flushPromises();
    expect(wrapper.get("[data-test=help-unavailable]").text()).toBe("Die Hilfe kann gerade nicht geladen werden.");
    expect(wrapper.text()).toContain("inhalt");
  });

  it("Esc closes and gives focus back to the button", async () => {
    const wrapper = await shell();
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    expect(document.activeElement?.id).toBe("help-title");
    await wrapper.get("[data-test=help-panel]").trigger("keydown", { key: "Escape" });
    await flushPromises();
    expect(wrapper.find("[data-test=help-panel]").exists()).toBe(false);
    expect(document.activeElement).toBe(wrapper.get("[data-test=help-button]").element);
    expect(wrapper.get("[data-test=help-button]").attributes("aria-expanded")).toBe("false");
  });

  it("the context of the view wins over the route", async () => {
    const wrapper = await shell();
    wrapper.help.setContext({ page: "b" });
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    expect(wrapper.get("#help-title").text()).toBe("Seite B");
  });

  it("a page without an anchor starts at the top", async () => {
    const wrapper = await shell();
    const panelSelector = "[data-test=help-panel]";
    wrapper.help.open({ page: "a", anchor: "ziel", whole: true });
    await flushPromises();
    const aside = wrapper.get(panelSelector).element;
    let top = 80;
    Object.defineProperty(aside, "scrollTop", { get: () => top, set: (v: number) => (top = v), configurable: true });
    wrapper.help.open({ page: "b" });
    await flushPromises();
    expect(top).toBe(0);
  });

  it("a route change moves the open panel to the topic of the new page", async () => {
    const wrapper = await shell();
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    expect(wrapper.help.topic?.anchor).toBe("stammdaten");
    const router = wrapper.vm.$router;
    await router.push("/konto");
    await flushPromises();
    expect(wrapper.help.topic?.anchor).toBe("konto");
  });

  it("a route change ignores the context of the old view", async () => {
    const wrapper = await shell();
    wrapper.help.setContext({ page: "b" });
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    expect(wrapper.help.topic?.page).toBe("b");
    await wrapper.vm.$router.push("/konto");
    await flushPromises();
    expect(wrapper.help.topic).toEqual({ page: "oberflaeche", anchor: "konto", also: ["sicherheit"] });
  });

  it("a route change does not take the focus away from the page", async () => {
    const wrapper = await shell();
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    focusOf(wrapper.get("[data-test=help-button]").element);
    await wrapper.vm.$router.push("/konto");
    await flushPromises();
    expect(document.activeElement?.id).not.toBe("help-title");
    expect(document.activeElement).toBe(wrapper.get("[data-test=help-button]").element);
  });

  it("a new context from the view does not take the focus away either", async () => {
    const wrapper = await shell();
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    focusOf(wrapper.get("[data-test=help-button]").element);
    wrapper.help.setContext({ page: "b" });
    await flushPromises();
    expect(wrapper.help.topic?.page).toBe("b");
    expect(document.activeElement?.id).not.toBe("help-title");
  });

  it("focus is on the title as soon as the panel opens, before the page has loaded", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "a", anchor: "ziel" });
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();
    expect(document.activeElement?.id).toBe("help-title");
  });

  it("keeps the focus in the panel when a link inside it is followed", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "a", anchor: "ziel" });
    await flushPromises();
    focusOf(wrapper.get("[data-help-page=b]").element);
    await wrapper.get("[data-help-page=b]").trigger("click");
    await flushPromises();
    expect(document.activeElement?.id).toBe("help-title");
  });

  it("marks the German heading and content", async () => {
    const wrapper = await shell();
    language.value = "en";
    wrapper.help.open({ page: "a", anchor: "ziel" });
    await flushPromises();
    expect(wrapper.get("#help-title").attributes("lang")).toBe("de");
    expect(wrapper.get("[data-test=help-content]").attributes("lang")).toBe("de");
  });

  it("logging out closes the panel and clears the context", async () => {
    const wrapper = await shell();
    wrapper.help.setContext({ page: "b" });
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    expect(wrapper.help.topic).not.toBeNull();
    await wrapper.get("[data-test=logout]").trigger("click");
    await flushPromises();
    expect(wrapper.help.topic).toBeNull();
    expect(wrapper.help.context).toBeNull();
  });

  it("Esc closes the panel with the focus outside it, and leaves the focus where it is", async () => {
    const wrapper = await shell();
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    const logout = wrapper.get("[data-test=logout]").element;
    focusOf(logout);
    await wrapper.get("[data-test=logout]").trigger("keydown", { key: "Escape" });
    await flushPromises();
    expect(wrapper.help.topic).toBeNull();
    expect(document.activeElement).toBe(logout);
  });

  it("Esc inside another dialog is left to that dialog", async () => {
    const wrapper = await shell();
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "alertdialog");
    const ok = document.createElement("button");
    dialog.append(ok);
    document.body.append(dialog);
    ok.focus();
    ok.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await flushPromises();
    expect(wrapper.help.topic).not.toBeNull();
  });

  it("an Esc that something else already handled does not close the panel", async () => {
    const wrapper = await shell();
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    const field = document.createElement("input");
    field.addEventListener("keydown", (event) => event.preventDefault());
    document.body.append(field);
    field.focus();
    field.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    expect(wrapper.help.topic).not.toBeNull();
  });

  it("Esc in an open list of the entity picker only closes the list, the next one closes the panel", async () => {
    const wrapper = await shell();
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    const entities = [entityRecord({ entity_id: "sensor.pv", name_text: "PV-Leistung" })];
    const picker = mount(EntityPicker, { props: { modelValue: "", entities }, attachTo: document.body });
    mounted.push(picker);
    const input = picker.get("[data-test=entity-search]");
    await input.setValue("pv");
    expect(picker.find("[data-test^=entity-option-]").exists()).toBe(true);
    focusOf(input.element);
    await input.trigger("keydown", { key: "Escape" });
    expect(picker.find("[data-test^=entity-option-]").exists()).toBe(false);
    expect(wrapper.help.topic).not.toBeNull();
    await input.trigger("keydown", { key: "Escape" });
    expect(wrapper.help.topic).toBeNull();
  });

  it("Esc in the entity picker without a visible list is not swallowed", async () => {
    const wrapper = await shell();
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    const entities = [entityRecord({ entity_id: "sensor.pv", name_text: "PV-Leistung" })];
    const picker = mount(EntityPicker, { props: { modelValue: "", entities }, attachTo: document.body });
    mounted.push(picker);
    const input = picker.get("[data-test=entity-search]");
    await input.setValue("gibtsnicht"); // editing, but nothing matches: no list
    expect(picker.find("[data-test^=entity-option-]").exists()).toBe(false);
    await input.trigger("keydown", { key: "Escape" });
    expect(wrapper.help.topic).toBeNull();
  });

  it("the close button gives the focus back to the button", async () => {
    const wrapper = await shell();
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    focusOf(wrapper.get("[data-test=help-close]").element);
    await wrapper.get("[data-test=help-close]").trigger("click");
    await flushPromises();
    expect(document.activeElement).toBe(wrapper.get("[data-test=help-button]").element);
  });

  it("closes when the new route has no topic", async () => {
    const wrapper = await shell();
    wrapper.vm.$router.addRoute({ path: "/ohne", name: "ohne-hilfe", component: { render: () => null } });
    await wrapper.get("[data-test=help-button]").trigger("click");
    await flushPromises();
    expect(wrapper.help.topic).not.toBeNull();
    await wrapper.vm.$router.push("/ohne");
    await flushPromises();
    expect(wrapper.help.topic).toBeNull();
    expect(wrapper.find("[data-test=help-panel]").exists()).toBe(false);
  });

  it("shows no old content while the next page loads, then the page", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "a", anchor: "ziel" });
    await flushPromises();
    holdSlow();
    wrapper.help.open({ page: "slow" });
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();
    expect(wrapper.get("#help-title").text()).not.toBe("Seite A");
    expect(wrapper.find("[data-test=help-content]").exists()).toBe(false);
    expect(wrapper.get("[data-test=help-loading]").text()).toBe("Die Hilfe wird geladen …");
    release();
    await flushPromises();
    expect(wrapper.get("#help-title").text()).toBe("Langsam");
    expect(wrapper.find("[data-test=help-loading]").exists()).toBe(false);
  });

  it("the unavailable notice does not linger into the next page", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "gibtsnicht" });
    await flushPromises();
    expect(wrapper.find("[data-test=help-unavailable]").exists()).toBe(true);
    holdSlow();
    wrapper.help.open({ page: "slow" });
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();
    expect(wrapper.find("[data-test=help-unavailable]").exists()).toBe(false);
    release();
    await flushPromises();
    expect(wrapper.find("[data-test=help-unavailable]").exists()).toBe(false);
  });

  it("a slow first load that ends after a second open does not replace the second page", async () => {
    const wrapper = await shell();
    holdSlow();
    wrapper.help.open({ page: "slow" });
    await wrapper.vm.$nextTick();
    wrapper.help.open({ page: "a", anchor: "ziel" });
    await flushPromises();
    expect(wrapper.get("#help-title").text()).toBe("Seite A");
    release();
    await flushPromises();
    expect(wrapper.get("#help-title").text()).toBe("Seite A");
    expect(wrapper.find("[data-test=help-content]").text()).toContain("Ziel");
  });

  describe("narrow layout (overlay)", () => {
    async function opened() {
      narrow(true);
      const wrapper = await shell();
      wrapper.help.open({ page: "a", anchor: "ziel" });
      await flushPromises();
      return wrapper;
    }
    const tab = (shiftKey = false) => new KeyboardEvent("keydown", { key: "Tab", shiftKey, bubbles: true, cancelable: true });

    it("is a modal dialog", async () => {
      const wrapper = await opened();
      const panel = wrapper.get("[data-test=help-panel]");
      expect(panel.attributes("role")).toBe("dialog");
      expect(panel.attributes("aria-modal")).toBe("true");
    });

    it("Tab from the last element goes to the first, Shift+Tab back", async () => {
      const wrapper = await opened();
      const link = wrapper.get("[data-test=help-whole]").element; // the last element of the panel
      const close = wrapper.get("[data-test=help-close]").element;
      focusOf(link);
      const forward = tab();
      link.dispatchEvent(forward);
      expect(forward.defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(close);
      const backward = tab(true);
      close.dispatchEvent(backward);
      expect(backward.defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(link);
    });

    it("focus that lands behind the panel is brought back", async () => {
      const wrapper = await opened();
      focusOf(wrapper.get("[data-test=logout]").element);
      await flushPromises();
      expect(wrapper.get("[data-test=help-panel]").element.contains(document.activeElement)).toBe(true);
    });
  });

  describe("layout changes and cleanup", () => {
    it("releases the modal state when the window becomes wide", async () => {
      narrow(true);
      const wrapper = await shell();
      wrapper.help.open({ page: "a", anchor: "ziel" });
      await flushPromises();
      expect(wrapper.get("[data-test=help-panel]").attributes("aria-modal")).toBe("true");
      resized?.(false);
      await flushPromises();
      const panel = wrapper.get("[data-test=help-panel]");
      expect(panel.attributes("aria-modal")).toBeUndefined();
      expect(panel.attributes("role")).toBeUndefined();
      const logout = wrapper.get("[data-test=logout]").element;
      focusOf(logout);
      await flushPromises();
      expect(document.activeElement).toBe(logout);
    });

    it("removes the keydown and the focusin listener it added when it is unmounted while open", async () => {
      narrow(true);
      const added = vi.spyOn(document, "addEventListener");
      const removed = vi.spyOn(document, "removeEventListener");
      const wrapper = await shell();
      wrapper.help.open({ page: "a", anchor: "ziel" });
      await flushPromises();
      const listeners = (calls: typeof added.mock.calls, type: string) => calls.filter(([name]) => name === type).map(([, fn]) => fn);
      const keydown = listeners(added.mock.calls, "keydown").at(-1);
      const focusin = listeners(added.mock.calls, "focusin").at(-1);
      expect(keydown).toBeDefined();
      expect(focusin).toBeDefined();
      wrapper.unmount();
      mounted.splice(0);
      expect(listeners(removed.mock.calls, "keydown")).toContain(keydown);
      expect(listeners(removed.mock.calls, "focusin")).toContain(focusin);
    });

    it("takes its listeners off the document when it is unmounted while open", async () => {
      const wrapper = await shell();
      wrapper.help.open({ page: "a", anchor: "ziel" });
      await flushPromises();
      wrapper.unmount();
      mounted.splice(0);
      const spy = vi.spyOn(wrapper.help, "close");
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      expect(spy).not.toHaveBeenCalled();
      expect(wrapper.help.topic).not.toBeNull();
    });
  });

  describe("wide layout", () => {
    it("is not modal and lets the focus go", async () => {
      narrow(false);
      const wrapper = await shell();
      wrapper.help.open({ page: "a", anchor: "ziel" });
      await flushPromises();
      const panel = wrapper.get("[data-test=help-panel]");
      expect(panel.attributes("aria-modal")).toBeUndefined();
      expect(panel.attributes("role")).toBeUndefined();
      const link = wrapper.get("[data-help-page=b]").element;
      focusOf(link);
      const forward = new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
      link.dispatchEvent(forward);
      expect(forward.defaultPrevented).toBe(false);
      const logout = wrapper.get("[data-test=logout]").element;
      focusOf(logout);
      await flushPromises();
      expect(document.activeElement).toBe(logout);
    });
  });
});

const CONTENT = "[data-test=help-content]";

describe("help panel: sections", () => {
  it("shows only the section of the anchor, with its subsections, under the page title", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m", anchor: "eins" });
    await flushPromises();
    const text = wrapper.get(CONTENT).text();
    expect(text).toContain("erstens");
    expect(text).toContain("unterpunkt");
    expect(text).not.toContain("zweitens");
    expect(text).not.toContain("Einleitung");
    expect(wrapper.get("#help-title").text()).toBe("Handbuch");
    expect(wrapper.get("[data-test=help-panel]").element.scrollTop).toBe(0);
    expect(wrapper.get(CONTENT).attributes("lang")).toBe("de");
  });

  it("shows the further sections of `also` after the main one, in that order, and skips missing ones", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m", anchor: "drei", also: ["eins", "fehlt", "zwei"] });
    await flushPromises();
    const headings = wrapper.get(CONTENT).findAll("h2").map((h) => h.text());
    expect(headings).toEqual(["Drei", "Eins", "Zwei"]);
  });

  it("lists the links of the shown sections as „Siehe auch“, once each, without links to what is shown", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m", anchor: "eins" });
    await flushPromises();
    const items = wrapper.get("[data-test=help-see-also]").findAll("a");
    expect(items.map((a) => a.text())).toEqual(["nach X", "zu Zwei"]);
    expect(wrapper.get("[data-test=help-see-also]").text()).toContain("Siehe auch");
  });

  it("does not list a link to a section that `also` shows", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m", anchor: "eins", also: ["zwei"] });
    await flushPromises();
    expect(wrapper.get("[data-test=help-see-also]").findAll("a").map((a) => a.text())).toEqual(["nach X"]);
  });

  it("has no „Siehe auch“ when the sections link nowhere", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m", anchor: "zwei" });
    await flushPromises();
    expect(wrapper.find("[data-test=help-see-also]").exists()).toBe(false);
  });

  it("lists at most six links in „Siehe auch“", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "many", anchor: "start" });
    await flushPromises();
    expect(wrapper.get("[data-test=help-see-also]").findAll("a")).toHaveLength(6);
  });

  it("a link of „Siehe auch“ opens that section, in the panel", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m", anchor: "eins" });
    await flushPromises();
    await wrapper.get("[data-test=help-see-also] a").trigger("click");
    await flushPromises();
    expect(wrapper.help.topic).toEqual({ page: "b", anchor: "x" });
    expect(wrapper.get("#help-title").text()).toBe("Seite B");
  });

  it("a link inside the section opens its section only", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m", anchor: "eins" });
    await flushPromises();
    await wrapper.get(`${CONTENT} [data-help-anchor=zwei]`).trigger("click");
    await flushPromises();
    expect(wrapper.get(CONTENT).text()).toContain("zweitens");
    expect(wrapper.get(CONTENT).text()).not.toContain("erstens");
  });

  it("a topic without an anchor shows the intro and the contents of the page", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m" });
    await flushPromises();
    const text = wrapper.get(CONTENT).text();
    expect(text).toContain("Einleitung");
    expect(text).not.toContain("erstens");
    expect(wrapper.get("[data-test=help-contents]").findAll("a").map((a) => a.text())).toEqual(["Eins", "Zwei", "Drei"]);
    await wrapper.get("[data-test=help-contents] li:nth-child(2) a").trigger("click");
    await flushPromises();
    expect(wrapper.help.topic).toEqual({ page: "m", anchor: "zwei" });
    expect(wrapper.get(CONTENT).text()).toContain("zweitens");
  });

  it("an anchor the page does not have falls back to the intro and contents", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m", anchor: "gibts-nicht" });
    await flushPromises();
    expect(wrapper.get(CONTENT).text()).toContain("Einleitung");
    expect(wrapper.find("[data-test=help-contents]").exists()).toBe(true);
    expect(wrapper.find("[data-test=help-unavailable]").exists()).toBe(false);
  });

  it("a page without headings shows its text and no contents", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "slow" });
    await flushPromises();
    expect(wrapper.get(CONTENT).text()).toBe("spät");
    expect(wrapper.find("[data-test=help-contents]").exists()).toBe(false);
  });

  it("„Ganze Seite“ shows the whole page at the anchor, „Nur den Abschnitt“ goes back", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m", anchor: "eins" });
    await flushPromises();
    expect(wrapper.get("[data-test=help-whole]").text()).toBe("Ganze Seite: Handbuch");
    await wrapper.get("[data-test=help-whole]").trigger("click");
    await flushPromises();
    const text = wrapper.get(CONTENT).text();
    expect(text).toContain("Einleitung");
    expect(text).toContain("drittens");
    expect(wrapper.get("[data-test=help-panel]").element.scrollTop).toBe(200);
    expect(wrapper.find("[data-test=help-whole]").exists()).toBe(false);
    expect(wrapper.find("[data-test=help-see-also]").exists()).toBe(false);
    expect(wrapper.get("[data-test=help-section-only]").text()).toBe("Nur den Abschnitt zeigen");
    await wrapper.get("[data-test=help-section-only]").trigger("click");
    await flushPromises();
    expect(wrapper.help.topic).toEqual({ page: "m", anchor: "eins" });
    expect(wrapper.get(CONTENT).text()).not.toContain("drittens");
  });

  it("the whole page without an anchor offers the contents instead", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m" });
    await flushPromises();
    await wrapper.get("[data-test=help-whole]").trigger("click");
    await flushPromises();
    expect(wrapper.get(CONTENT).text()).toContain("drittens");
    expect(wrapper.find("[data-test=help-section-only]").exists()).toBe(false);
    await wrapper.get("[data-test=help-to-contents]").trigger("click");
    await flushPromises();
    expect(wrapper.help.topic).toEqual({ page: "m" });
  });

  it("the whole-page link and the section texts follow the language, the manual stays German", async () => {
    const wrapper = await shell();
    language.value = "en";
    wrapper.help.open({ page: "m", anchor: "eins" });
    await flushPromises();
    expect(wrapper.get("[data-test=help-whole]").text()).toBe("Whole page: Handbuch");
    expect(wrapper.get("[data-test=help-see-also]").text()).toContain("See also");
  });

  it("keeps the focus in the panel when it switches to the whole page", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m", anchor: "eins" });
    await flushPromises();
    focusOf(wrapper.get("[data-test=help-whole]").element);
    await wrapper.get("[data-test=help-whole]").trigger("click");
    await flushPromises();
    expect(document.activeElement?.id).toBe("help-title");
  });

  it("the small title is for sections only; the intro keeps the full-size title", async () => {
    const wrapper = await shell();
    wrapper.help.open({ page: "m", anchor: "eins" });
    await flushPromises();
    expect(wrapper.get("#help-title").classes()).toContain("crumb");
    wrapper.help.open({ page: "m" });
    await flushPromises();
    expect(wrapper.get("#help-title").classes()).not.toContain("crumb");
    wrapper.help.open({ page: "m", anchor: "eins", whole: true });
    await flushPromises();
    expect(wrapper.get("#help-title").classes()).not.toContain("crumb");
  });
});

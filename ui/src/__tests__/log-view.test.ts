import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import type { LogEntry } from "../api/types";
import AppShell from "../components/AppShell.vue";
import de from "../locales/de.json";
import en from "../locales/en.json";
import { createAppRouter } from "../router";
import { POLL_MS } from "../stores/logs";
import { useSession } from "../stores/session";
import { language } from "../text";
import LogView from "../views/LogView.vue";
import { mockApi, nth, reply, START } from "./helpers";

function entry(seq: number, extra: Partial<LogEntry> = {}): LogEntry {
  return {
    seq,
    time: "2026-11-24T10:00:00.123456Z",
    level: "INFO",
    logger: "confluxius.app",
    message: `message ${seq}`,
    ...extra,
  };
}

const FIRST = "GET /api/v1/logs?level=INFO&limit=200";
const AFTER2 = "GET /api/v1/logs?after=2&level=INFO&limit=2000";
const TWO = { items: [entry(1), entry(2)], last_seq: 2 };

async function open(routes: Record<string, Response | (() => Response)>, url = "/protokoll") {
  const api = mockApi({ "GET /api/v1/ui/start": reply(200, START), ...routes });
  const pinia = createPinia();
  setActivePinia(pinia);
  useSession().token = "tok";
  const router = createAppRouter(createMemoryHistory());
  await router.push(url);
  await router.isReady();
  const wrapper = mount(LogView, { global: { plugins: [pinia, router] }, attachTo: document.body });
  await flushPromises();
  return { api, wrapper, router };
}

/** jsdom has no layout: give the list the measures of a scrolled box. */
function measure(wrapper: ReturnType<typeof mount>, scrollHeight: number, clientHeight: number) {
  const list = wrapper.find("[data-test=log-list]").element as HTMLElement;
  let top = 0;
  Object.defineProperty(list, "scrollHeight", { configurable: true, get: () => scrollHeight });
  Object.defineProperty(list, "clientHeight", { configurable: true, get: () => clientHeight });
  Object.defineProperty(list, "scrollTop", { configurable: true, get: () => top, set: (v: number) => (top = v) });
  return list;
}

beforeEach(() => {
  vi.useFakeTimers();
  sessionStorage.clear();
  localStorage.clear();
  language.value = "de";
});
afterEach(() => {
  document.body.innerHTML = "";
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("log entry in the menu", () => {
  it("is an active link to /protokoll and stays the last entry", async () => {
    mockApi({
      "GET /api/v1/ui/start": reply(200, START),
      "GET /api/v1/health": reply(200, { status: "ok", mode: "normal", version: "1" }),
    });
    const pinia = createPinia();
    setActivePinia(pinia);
    useSession().token = "tok";
    const router = createAppRouter(createMemoryHistory());
    await router.push("/stammdaten");
    await router.isReady();
    const wrapper = mount(AppShell, { slots: { default: "<p/>" }, global: { plugins: [pinia, router] } });
    await flushPromises();
    const link = wrapper.find('a[href="/protokoll"]');
    expect(link.exists()).toBe(true);
    expect(link.text()).toContain("Protokoll");
    expect(wrapper.findAll("nav .item").at(-1)?.attributes("href")).toBe("/protokoll");
  });
});

describe("log view", () => {
  it("shows entries oldest first, the level as text and the time with milliseconds", async () => {
    const { wrapper } = await open({
      [FIRST]: reply(200, { items: [entry(1), entry(2, { level: "ERROR" })], last_seq: 2 }),
    });
    const rows = wrapper.findAll("[data-test=log-row]");
    expect(rows.map((r) => r.text().includes("message 1"))).toEqual([true, false]);
    expect(nth(rows, 1).text()).toContain("message 2");
    expect(nth(rows, 1).text()).toContain("ERROR");
    expect(nth(rows, 0).text()).toMatch(/\d\d:\d\d:\d\d\.123/);
    wrapper.unmount();
  });

  it("takes the search from the url and filters by it", async () => {
    const { wrapper } = await open(
      { [FIRST]: reply(200, { items: [entry(1, { message: "zaehler lost" }), entry(2)], last_seq: 2 }) },
      "/protokoll?q=zaehler",
    );
    expect((wrapper.find("[data-test=log-search]").element as HTMLInputElement).value).toBe("zaehler");
    expect(wrapper.findAll("[data-test=log-row]").length).toBe(1);
    wrapper.unmount();
  });

  it("asks again when the level changes", async () => {
    const errors = "GET /api/v1/logs?level=ERROR&limit=200";
    const { wrapper, api } = await open({ [FIRST]: reply(200, TWO), [errors]: reply(200, { items: [entry(9)], last_seq: 9 }) });
    await wrapper.find("[data-test=log-level]").setValue("ERROR");
    await flushPromises();
    expect(api.calls.map((c) => c.key)).toContain(errors);
    expect(wrapper.findAll("[data-test=log-row]").length).toBe(1);
    wrapper.unmount();
  });

  it("the live switch pauses and resumes", async () => {
    const { wrapper } = await open({ [FIRST]: reply(200, TWO) });
    const button = wrapper.find("[data-test=log-live]");
    expect(button.text()).toBe(de["logs.pause"]);
    await button.trigger("click");
    expect(button.text()).toBe(de["logs.resume"]);
    await button.trigger("click");
    expect(button.text()).toBe(de["logs.pause"]);
    wrapper.unmount();
  });

  it("hides an exception until opened and shows it as text", async () => {
    const { wrapper } = await open({
      [FIRST]: reply(200, { items: [entry(1, { exception: "<b>Boom</b>" })], last_seq: 1 }),
    });
    expect(wrapper.find("[data-test=log-exception]").exists()).toBe(false);
    await wrapper.find("[data-test=log-exception-toggle]").trigger("click");
    const box = wrapper.find("[data-test=log-exception]");
    expect(box.text()).toBe("<b>Boom</b>");
    expect(box.find("b").exists()).toBe(false);
    wrapper.unmount();
  });

  it("shows a message with markup as text", async () => {
    const { wrapper } = await open({
      [FIRST]: reply(200, { items: [entry(1, { message: "<script>x</script>" })], last_seq: 1 }),
    });
    expect(wrapper.find("[data-test=log-row]").text()).toContain("<script>x</script>");
    expect(wrapper.find("[data-test=log-row] script").exists()).toBe(false);
    wrapper.unmount();
  });

  it("at the bottom the list follows new entries", async () => {
    const { wrapper } = await open({
      [FIRST]: reply(200, TWO),
      [AFTER2]: reply(200, { items: [entry(3), entry(4)], last_seq: 4 }),
    });
    const list = measure(wrapper, 1000, 200);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    await flushPromises();
    expect(wrapper.findAll("[data-test=log-row]").length).toBe(4);
    expect(list.scrollTop).toBe(1000);
    expect(wrapper.find("[data-test=log-new]").exists()).toBe(false);
    wrapper.unmount();
  });

  it("scrolled up: it stops following and the new button counts", async () => {
    const { wrapper } = await open({
      [FIRST]: reply(200, TWO),
      [AFTER2]: reply(200, { items: [entry(3), entry(4)], last_seq: 4 }),
    });
    const list = measure(wrapper, 1000, 200);
    list.scrollTop = 0;
    await wrapper.find("[data-test=log-list]").trigger("scroll");
    await vi.advanceTimersByTimeAsync(POLL_MS);
    await flushPromises();
    expect(list.scrollTop).toBe(0);
    const button = wrapper.find("[data-test=log-new]");
    expect(button.exists()).toBe(true);
    expect(button.text()).toContain("2");
    await button.trigger("click");
    expect(list.scrollTop).toBe(1000);
    expect(wrapper.find("[data-test=log-new]").exists()).toBe(false);
    wrapper.unmount();
  });

  it("after the list was replaced it follows again and counts nothing as new", async () => {
    const debug = "GET /api/v1/logs?level=DEBUG&limit=200";
    const many = { items: Array.from({ length: 10 }, (_, i) => entry(i + 1)), last_seq: 10 };
    const { wrapper } = await open({ [FIRST]: reply(200, TWO), [debug]: reply(200, many) });
    const list = measure(wrapper, 1000, 200);
    list.scrollTop = 0;
    await wrapper.find("[data-test=log-list]").trigger("scroll");
    await wrapper.find("[data-test=log-level]").setValue("DEBUG");
    await flushPromises();
    expect(wrapper.findAll("[data-test=log-row]").length).toBe(10);
    expect(wrapper.find("[data-test=log-new]").exists()).toBe(false);
    expect(list.scrollTop).toBe(1000);
    wrapper.unmount();
  });

  it("shows a hint while the platform cannot be asked and drops it after the next success", async () => {
    let ok = false;
    const { wrapper } = await open({
      [FIRST]: reply(200, TWO),
      [AFTER2]: () => (ok ? reply(200, { items: [], last_seq: 2 }) : reply(500, { error: { code: "internal", message: "x" } })),
    });
    await vi.advanceTimersByTimeAsync(POLL_MS);
    await flushPromises();
    expect(wrapper.find("[data-test=log-lost]").exists()).toBe(true);
    ok = true;
    await vi.advanceTimersByTimeAsync(POLL_MS);
    await flushPromises();
    expect(wrapper.find("[data-test=log-lost]").exists()).toBe(false);
    wrapper.unmount();
  });

  it("shows the empty text when nothing is left to show", async () => {
    const { wrapper } = await open({ [FIRST]: reply(200, { items: [], last_seq: 0 }) });
    expect(wrapper.find("[data-test=log-empty]").exists()).toBe(true);
    wrapper.unmount();
  });

  it("explains above the log that Debug shows something only when it is switched on", async () => {
    const { wrapper } = await open({ [FIRST]: reply(200, TWO) });
    const hint = wrapper.get("[data-test=log-hint]");
    expect(hint.text()).toContain("logging.level");
    expect(hint.text()).toContain("DEBUG");
    const list = wrapper.get("[data-test=log-list]").element;
    expect(hint.element.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(en["logs.hint"]).toContain("logging.level");
    wrapper.unmount();
  });

  it("stops polling when the view is left", async () => {
    const { wrapper, api } = await open({ [FIRST]: reply(200, TWO), [AFTER2]: reply(200, { items: [], last_seq: 2 }) });
    wrapper.unmount();
    await vi.advanceTimersByTimeAsync(5 * POLL_MS);
    expect(api.calls.filter((c) => c.key.startsWith("GET /api/v1/logs")).length).toBe(1);
  });
});

describe("texts of the log view", () => {
  const keys = [
    "nav.logs",
    "logs.title",
    "logs.level",
    "logs.level.DEBUG",
    "logs.level.INFO",
    "logs.level.WARNING",
    "logs.level.ERROR",
    "logs.search",
    "logs.search.placeholder",
    "logs.live",
    "logs.pause",
    "logs.resume",
    "logs.new",
    "logs.lost",
    "logs.empty",
    "logs.exception.show",
    "logs.exception.hide",
    "logs.hint",
  ];
  it("exist in both languages", () => {
    for (const key of keys) {
      expect((de as Record<string, string>)[key], `de ${key}`).toBeTruthy();
      expect((en as Record<string, string>)[key], `en ${key}`).toBeTruthy();
    }
  });
});

describe("tabs of the log view", () => {
  it("opens the commands tab from the address", async () => {
    const { api, wrapper } = await open(
      {
        "GET /api/v1/devices": reply(200, { items: [] }),
        "GET /api/v1/entities": reply(200, { items: [] }),
        "GET /api/v1/outputs": reply(200, { control_active: true, items: [] }),
        "GET /api/v1/commands?limit=100": reply(200, { items: [] }),
      },
      "/protokoll?tab=befehle",
    );
    expect(wrapper.find("[data-test=command-list]").exists()).toBe(true);
    expect(wrapper.find("[data-test=log-list]").exists()).toBe(false);
    expect(api.calls.some((c) => c.key.startsWith("GET /api/v1/logs"))).toBe(false);
    wrapper.unmount();
  });

  it("the messages tab stays the default", async () => {
    const { wrapper } = await open({ [FIRST]: reply(200, TWO) });
    expect(wrapper.find("[data-test=log-list]").exists()).toBe(true);
    expect(wrapper.find("[data-test=command-list]").exists()).toBe(false);
    expect(wrapper.get("[data-test=tab-messages]").attributes("aria-selected")).toBe("true");
    wrapper.unmount();
  });
});

describe("the log is a framed group", () => {
  it("the messages sit in a fieldset, the controls stay above it", async () => {
    const { wrapper } = await open({ [FIRST]: reply(200, TWO) });
    const frame = wrapper.get("fieldset.group");
    expect(frame.get("legend").text()).toContain("Meldungen");
    expect(frame.find("[data-test=log-list]").exists()).toBe(true);
    expect(frame.find("[data-test=log-search]").exists()).toBe(false);
  });
});

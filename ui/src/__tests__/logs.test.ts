import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LogEntry, LogPage } from "../api/types";
import { MAX_ENTRIES, POLL_MS, useLogs } from "../stores/logs";
import { useSession } from "../stores/session";
import { mockApi, nth, reply } from "./helpers";

function entry(seq: number, extra: Partial<LogEntry> = {}): LogEntry {
  return {
    seq,
    time: "2026-11-24T10:00:00.000000Z",
    level: "INFO",
    logger: "confluxius.app",
    message: `message ${seq}`,
    ...extra,
  };
}
function page(from: number, to: number, last = to): LogPage {
  const items: LogEntry[] = [];
  for (let seq = from; seq <= to; seq++) items.push(entry(seq));
  return { items, last_seq: last };
}

const FIRST = "GET /api/v1/logs?level=INFO&limit=200";

function setup(routes: Record<string, Response | (() => Response)>) {
  const api = mockApi(routes);
  setActivePinia(createPinia());
  useSession().token = "tok";
  return { api, logs: useLogs() };
}
const logCalls = (api: { calls: { key: string }[] }) => api.calls.map((c) => c.key);

beforeEach(() => {
  vi.useFakeTimers();
  sessionStorage.clear();
  localStorage.clear();
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("log store", () => {
  it("reload loads INFO and up with limit 200", async () => {
    const { api, logs } = setup({ [FIRST]: reply(200, page(1, 3)) });
    await logs.reload();
    expect(logCalls(api)).toEqual([FIRST]);
    expect(logs.entries.map((e) => e.seq)).toEqual([1, 2, 3]);
    expect(logs.loaded).toBe(true);
  });

  it("poll asks only for what is new", async () => {
    const next = "GET /api/v1/logs?after=5&level=INFO&limit=2000";
    const { api, logs } = setup({ [FIRST]: reply(200, page(1, 5)), [next]: reply(200, page(6, 7)) });
    await logs.reload();
    await logs.poll();
    expect(logCalls(api)).toEqual([FIRST, next]);
    expect(logs.entries.map((e) => e.seq)).toEqual([1, 2, 3, 4, 5, 6, 7]);
    expect(logs.lost).toBe(false);
  });

  it("poll uses last_seq of the answer even when the filter hid entries", async () => {
    const hidden = "GET /api/v1/logs?after=5&level=INFO&limit=2000";
    const then = "GET /api/v1/logs?after=9&level=INFO&limit=2000";
    const { api, logs } = setup({
      [FIRST]: reply(200, page(1, 5)),
      [hidden]: reply(200, { items: [], last_seq: 9 }),
      [then]: reply(200, { items: [], last_seq: 9 }),
    });
    await logs.reload();
    await logs.poll();
    await logs.poll();
    expect(logCalls(api)).toEqual([FIRST, hidden, then]);
  });

  it("entries are capped at MAX_ENTRIES, oldest dropped", async () => {
    const next = `GET /api/v1/logs?after=${MAX_ENTRIES - 1}&level=INFO&limit=2000`;
    const { logs } = setup({
      [FIRST]: reply(200, page(1, MAX_ENTRIES - 1)),
      [next]: reply(200, page(MAX_ENTRIES, MAX_ENTRIES + 5)),
    });
    await logs.reload();
    await logs.poll();
    expect(logs.entries.length).toBe(MAX_ENTRIES);
    expect(nth(logs.entries, 0).seq).toBe(6);
    expect(nth(logs.entries, MAX_ENTRIES - 1).seq).toBe(MAX_ENTRIES + 5);
  });

  it("a smaller last_seq means the platform restarted: reload", async () => {
    const next = "GET /api/v1/logs?after=50&level=INFO&limit=2000";
    let firsts = 0;
    const { api, logs } = setup({
      [FIRST]: () => reply(200, firsts++ === 0 ? page(1, 50) : page(1, 3)),
      [next]: reply(200, { items: [entry(2)], last_seq: 3 }),
    });
    await logs.reload();
    await logs.poll();
    expect(logCalls(api)).toEqual([FIRST, next, FIRST]);
    expect(logs.entries.map((e) => e.seq)).toEqual([1, 2, 3]);
  });

  it("setLevel reloads with the new level", async () => {
    const errors = "GET /api/v1/logs?level=ERROR&limit=200";
    const { api, logs } = setup({ [FIRST]: reply(200, page(1, 2)), [errors]: reply(200, page(7, 7)) });
    await logs.reload();
    await logs.setLevel("ERROR");
    expect(logCalls(api)).toEqual([FIRST, errors]);
    expect(logs.level).toBe("ERROR");
    expect(logs.entries.map((e) => e.seq)).toEqual([7]);
  });

  it("an answer of an older request is dropped after the level changed", async () => {
    const errors = "GET /api/v1/logs?level=ERROR&limit=200";
    let release: (response: Response) => void = () => undefined;
    const slow = new Promise<Response>((resolve) => (release = resolve));
    const { api, logs } = setup({
      [FIRST]: (() => slow) as unknown as () => Response,
      [errors]: reply(200, page(7, 7)),
    });
    const old = logs.reload();
    await logs.setLevel("ERROR");
    release(reply(200, page(1, 2)));
    await old;
    expect(logs.entries.map((e) => e.seq)).toEqual([7]);
    expect(logCalls(api)).toEqual([FIRST, errors]);
  });

  it("query filters visible, case-insensitive and literal", async () => {
    const { logs } = setup({
      [FIRST]: reply(200, {
        items: [
          entry(1, { message: "Gateway lost" }),
          entry(2, { message: "value a.*( seen", logger: "confluxius.meter" }),
          entry(3, { message: "plain [x]" }),
        ],
        last_seq: 3,
      }),
    });
    await logs.reload();
    logs.query = "GATEWAY";
    expect(logs.visible.map((e) => e.seq)).toEqual([1]);
    logs.query = "a.*(";
    expect(logs.visible.map((e) => e.seq)).toEqual([2]);
    logs.query = "[";
    expect(logs.visible.map((e) => e.seq)).toEqual([3]);
    logs.query = "CONFLUXIUS.METER";
    expect(logs.visible.map((e) => e.seq)).toEqual([2]);
    logs.query = "";
    expect(logs.visible.length).toBe(3);
  });

  it("start loads at once and polls every second; pause stops, resume polls at once", async () => {
    const poll1 = "GET /api/v1/logs?after=2&level=INFO&limit=2000";
    const { api, logs } = setup({ [FIRST]: reply(200, page(1, 2)), [poll1]: reply(200, page(1, 0, 2)) });
    logs.start();
    await vi.advanceTimersByTimeAsync(0);
    expect(logCalls(api)).toEqual([FIRST]);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(logCalls(api)).toEqual([FIRST, poll1]);
    logs.setLive(false);
    await vi.advanceTimersByTimeAsync(3 * POLL_MS);
    expect(api.calls.length).toBe(2);
    logs.setLive(true);
    await vi.advanceTimersByTimeAsync(0);
    expect(api.calls.length).toBe(3);
    logs.stop();
  });

  it("a failure sets lost, the next success clears it and reloads", async () => {
    const next = "GET /api/v1/logs?after=2&level=INFO&limit=2000";
    let calls = 0;
    const { api, logs } = setup({
      [FIRST]: reply(200, page(1, 2)),
      [next]: () => (calls++ === 0 ? reply(500, { error: { code: "internal", message: "x" } }) : reply(200, page(3, 3))),
    });
    await logs.reload();
    await logs.poll();
    expect(logs.lost).toBe(true);
    await logs.poll();
    expect(logs.lost).toBe(false);
    expect(logCalls(api)).toEqual([FIRST, next, FIRST]);
    expect(logs.entries.map((e) => e.seq)).toEqual([1, 2]);
  });

  it("a failed first load is tried again by the next poll", async () => {
    let firsts = 0;
    const { api, logs } = setup({
      [FIRST]: () => (firsts++ === 0 ? reply(500, { error: { code: "internal", message: "x" } }) : reply(200, page(1, 2))),
    });
    logs.start();
    await vi.advanceTimersByTimeAsync(0);
    expect(logs.lost).toBe(true);
    expect(logs.entries).toEqual([]);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(logs.lost).toBe(false);
    expect(logs.entries.map((e) => e.seq)).toEqual([1, 2]);
    expect(logCalls(api)).toEqual([FIRST, FIRST]);
    logs.stop();
  });

  it("after a failure the numbers of a restarted platform that outran the old ones are not mixed in", async () => {
    const next = "GET /api/v1/logs?after=5&level=INFO&limit=2000";
    let firsts = 0;
    const { logs } = setup({
      [FIRST]: () => reply(200, firsts++ === 0 ? page(1, 5) : page(1, 9)),
      [next]: reply(500, { error: { code: "internal", message: "x" } }),
    });
    await logs.reload();
    await logs.poll(); // the platform is gone
    await logs.poll(); // it is back, with more entries than the old run had
    expect(logs.entries.map((e) => e.seq)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9]);
    expect(logs.entries.every((e) => e.message === `message ${e.seq}`)).toBe(true);
  });

  it("a hidden tab does not poll, becoming visible polls at once", async () => {
    const next = "GET /api/v1/logs?after=2&level=INFO&limit=2000";
    const state = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const { api, logs } = setup({ [FIRST]: reply(200, page(1, 2)), [next]: reply(200, page(1, 0, 2)) });
    logs.start();
    await vi.advanceTimersByTimeAsync(0);
    expect(logCalls(api)).toEqual([FIRST]); // the first load is not a poll
    await vi.advanceTimersByTimeAsync(3 * POLL_MS);
    expect(api.calls.length).toBe(1);
    state.mockReturnValue("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(0);
    expect(logCalls(api)).toEqual([FIRST, next]);
    logs.stop();
  });

  it("stop clears the timer and the handler", async () => {
    const next = "GET /api/v1/logs?after=2&level=INFO&limit=2000";
    const { api, logs } = setup({ [FIRST]: reply(200, page(1, 2)), [next]: reply(200, page(1, 0, 2)) });
    logs.start();
    await vi.advanceTimersByTimeAsync(0);
    logs.stop();
    await vi.advanceTimersByTimeAsync(5 * POLL_MS);
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(0);
    expect(api.calls.length).toBe(1);
  });
});

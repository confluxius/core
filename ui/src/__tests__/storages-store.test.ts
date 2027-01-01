import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useSession } from "../stores/session";
import { useStorages } from "../stores/storages";
import { mockApi, reply, type Routes } from "./helpers";
import { curveDoc, storages } from "./storageHelpers";

const NOW = "GET /api/v1/storages";
const CURVE = "GET /api/v1/storages/curve";

function store(routes: Routes = {}) {
  const api = mockApi({
    [NOW]: () => reply(200, storages()),
    [CURVE]: () => reply(200, curveDoc()),
    [`${CURVE}?date=2026-12-20`]: () => reply(200, curveDoc([], { date: "2026-12-20" })),
    ...routes,
  });
  setActivePinia(createPinia());
  useSession().token = "tok";
  return { found: useStorages(), count: (key: string) => api.calls.filter((c) => c.key === key).length };
}
const pass = (ms: number) => vi.advanceTimersByTimeAsync(ms);
function hide(hidden: boolean) {
  Object.defineProperty(document, "hidden", { configurable: true, value: hidden });
  document.dispatchEvent(new Event("visibilitychange"));
}

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  useStorages().stop();
  Object.defineProperty(document, "hidden", { configurable: true, value: false });
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the store of the storages", () => {
  it("reads the moment every ten seconds and the curve of today every minute", async () => {
    const { found, count } = store();
    found.start();
    found.open(null, true);
    await pass(0);
    expect([count(NOW), count(CURVE)]).toEqual([1, 1]);
    await pass(60_000);
    expect([count(NOW), count(CURVE)]).toEqual([7, 2]);
  });

  it("reads another day once and nothing of the moment", async () => {
    const { found, count } = store();
    found.start();
    found.open("2026-12-20", false);
    await pass(120_000);
    expect([count(NOW), count(`${CURVE}?date=2026-12-20`)]).toEqual([0, 1]);
    expect(found.now).toBeNull();
  });

  it("asks nothing for a month and while the page is hidden", async () => {
    const { found, count } = store();
    found.start();
    found.open(null, true);
    await pass(0);
    hide(true);
    await pass(60_000);
    expect([count(NOW), count(CURVE)]).toEqual([1, 1]);
    hide(false);
    await pass(0);
    expect([count(NOW), count(CURVE)]).toEqual([2, 2]);
    found.close();
    await pass(60_000);
    expect([count(NOW), count(CURVE)]).toEqual([2, 2]);
    expect([found.now, found.curve]).toEqual([null, null]);
  });

  it("drops the answer of a day that was left", async () => {
    let answer: (value: Response) => void = () => undefined;
    const late = new Promise<Response>((resolve) => {
      answer = resolve;
    });
    const { found } = store({ [`${CURVE}?date=2026-12-19`]: () => late });
    found.open("2026-12-19", false);
    found.open("2026-12-20", false);
    await pass(0);
    answer(reply(200, curveDoc([], { date: "2026-12-19" })));
    await pass(0);
    expect(found.curve?.date).toBe("2026-12-20");
  });

  it("shows nothing old after a failure and tries again", async () => {
    let broken = false;
    const { found } = store({ [NOW]: () => (broken ? reply(503, { error: { code: "x" } }) : reply(200, storages())) });
    found.start();
    found.open(null, true);
    await pass(0);
    expect(found.now?.items).toHaveLength(1);
    broken = true;
    await pass(10_000);
    expect(found.now).toBeNull();
    broken = false;
    await pass(10_000);
    expect(found.now?.items).toHaveLength(1);
  });
});

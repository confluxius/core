import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useEnergy } from "../stores/energy";
import { useSession } from "../stores/session";
import { energyDoc, energyNow } from "./energyHelpers";
import { mockApi, reply, type Routes } from "./helpers";

const VIEW = "GET /api/v1/balance/view";
const NOW = "GET /api/v1/balance/now";

function store(routes: Routes) {
  const api = mockApi({ "GET /api/v1/devices": reply(200, { items: [] }), [NOW]: reply(200, energyNow({})), ...routes });
  setActivePinia(createPinia());
  useSession().token = "tok";
  return { api, energy: useEnergy(), count: (key: string) => api.calls.filter((c) => c.key === key).length };
}
const settle = () => vi.advanceTimersByTimeAsync(0);
function hide(hidden: boolean) {
  Object.defineProperty(document, "hidden", { configurable: true, value: hidden });
  document.dispatchEvent(new Event("visibilitychange"));
}

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  useEnergy().stop();
  Object.defineProperty(document, "hidden", { configurable: true, value: false });
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the energy store", () => {
  it("reads today every minute and the powers every ten seconds", async () => {
    const key = `${VIEW}?span=day`;
    const { energy, count } = store({ [key]: reply(200, energyDoc()) });
    energy.start();
    void energy.open("day", null);
    await settle();
    expect([count(key), count(NOW)]).toEqual([1, 1]);
    await vi.advanceTimersByTimeAsync(60_000);
    expect([count(key), count(NOW)]).toEqual([2, 7]);
  });

  it("reads a finished period once and no powers", async () => {
    const key = `${VIEW}?span=day&date=2026-12-20`;
    const { energy, count } = store({ [key]: reply(200, energyDoc({ date: "2026-12-20" })) });
    energy.start();
    void energy.open("day", "2026-12-20");
    await vi.advanceTimersByTimeAsync(180_000);
    expect([count(key), count(NOW)]).toEqual([1, 0]);
    expect(energy.now).toBeNull();
  });

  it("asks nothing while the page is hidden and at once when it is back", async () => {
    const key = `${VIEW}?span=day`;
    const { energy, count } = store({ [key]: reply(200, energyDoc()) });
    energy.start();
    void energy.open("day", null);
    await settle();
    hide(true);
    await vi.advanceTimersByTimeAsync(300_000);
    expect(count(key)).toBe(1);
    hide(false);
    await settle();
    expect(count(key)).toBe(2);
  });

  it("drops a late answer to an earlier view", async () => {
    let answer: (r: Response) => void = () => undefined;
    const slow = new Promise<Response>((resolve) => (answer = resolve));
    const { energy } = store({
      [`${VIEW}?span=year&date=2026-01-01`]: () => slow,
      [`${VIEW}?span=day&date=2026-12-20`]: reply(200, energyDoc({ date: "2026-12-20" })),
    });
    void energy.open("year", "2026-01-01");
    await energy.open("day", "2026-12-20");
    answer(reply(200, energyDoc({ span: "year", date: "2026-01-01" })));
    await settle();
    expect(energy.view?.date).toBe("2026-12-20");
    expect(energy.loading).toBe(false);
  });

  it("shows no old numbers under a new date or after a lost connection", async () => {
    const key = `${VIEW}?span=day`;
    let lost = false;
    const { energy } = store({
      [key]: () => (lost ? Promise.reject(new TypeError("net")) : reply(200, energyDoc())),
      [`${VIEW}?span=day&date=2026-12-20`]: () => new Promise<Response>(() => undefined),
    });
    energy.start();
    await energy.open("day", null);
    lost = true;
    await vi.advanceTimersByTimeAsync(60_000);
    expect([energy.view, energy.failed]).toEqual([null, "lost"]);
    lost = false;
    await vi.advanceTimersByTimeAsync(60_000);
    expect([energy.view?.date, energy.failed]).toEqual(["2026-12-27", null]);
    void energy.open("day", "2026-12-20");
    expect([energy.view, energy.loading]).toEqual([null, true]);
  });

  it("a date the platform refuses leads to today", async () => {
    const refused = reply(422, { error: { code: "invalid_parameter", params: { name: "date" }, message: "" } });
    const { energy } = store({
      [`${VIEW}?span=day&date=2030-01-01`]: refused,
      [`${VIEW}?span=day`]: reply(200, energyDoc()),
    });
    await energy.open("day", "2030-01-01");
    expect(energy.view?.date).toBe("2026-12-27");
  });

  it("names the platform without statistics", async () => {
    const off = reply(503, { error: { code: "statistics_unavailable", params: {}, message: "" } });
    const { energy } = store({ [`${VIEW}?span=day`]: off });
    await energy.open("day", null);
    expect(energy.failed).toBe("unavailable");
  });
});

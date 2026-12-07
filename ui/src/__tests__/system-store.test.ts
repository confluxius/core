import { flushPromises } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useSession } from "../stores/session";
import { useSystem } from "../stores/system";
import { mockApi, reply } from "./helpers";

const READING = {
  cpu_percent: 12.5,
  memory_total: 1000,
  memory_used: 400,
  disk_total: 8000,
  disk_used: 3000,
  sunrise: null,
  sunset: null,
};

function store() {
  setActivePinia(createPinia());
  useSession().token = "tok";
  return useSystem();
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("system store", () => {
  it("load stores the reading", async () => {
    mockApi({ "GET /api/v1/system": reply(200, READING) });
    const system = store();
    await system.load();
    expect(system.reading).toEqual(READING);
    expect(system.reachable).toBe(true);
  });

  it("a failed load clears the reading", async () => {
    let fail = false;
    mockApi({
      "GET /api/v1/system": () => {
        if (fail) throw new TypeError("network");
        return reply(200, READING);
      },
    });
    const system = store();
    await system.load();
    fail = true;
    await system.load();
    expect(system.reading).toBeNull();
    expect(system.reachable).toBe(false);
  });

  it("it recovers", async () => {
    let fail = true;
    mockApi({
      "GET /api/v1/system": () => {
        if (fail) throw new TypeError("network");
        return reply(200, READING);
      },
    });
    const system = store();
    await system.load();
    expect(system.reachable).toBe(false);
    fail = false;
    await system.load();
    expect(system.reachable).toBe(true);
    expect(system.reading).toEqual(READING);
  });

  it("start polls and stop ends it", async () => {
    vi.useFakeTimers();
    const { fetchMock } = mockApi({ "GET /api/v1/system": reply(200, READING) });
    const system = store();
    system.start();
    await flushPromises();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(5000);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    system.stop();
    await vi.advanceTimersByTimeAsync(20000);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

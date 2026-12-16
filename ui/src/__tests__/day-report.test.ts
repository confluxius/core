import { describe, expect, it, vi } from "vitest";
import type { StatisticsReply } from "../api/types";
import { loadDay, summarizeDay } from "../dayReport";

type Hour = StatisticsReply["items"][number];
function hour(extra: Partial<Hour>): Hour {
  return {
    start: "2026-12-13T10:00:00Z",
    hours: 1,
    valid_seconds: 3600,
    mean: null,
    minimum: null,
    maximum: null,
    increase: null,
    energy_positive: null,
    energy_negative: null,
    ...extra,
  };
}

describe("the last 24 hours of a value", () => {
  it("weighs the mean by the valid seconds and takes the extremes", () => {
    const day = summarizeDay([
      hour({ valid_seconds: 3600, mean: "100", minimum: "0", maximum: "250" }),
      hour({ valid_seconds: 1800, mean: "400", minimum: "-5", maximum: "3120" }),
    ]);
    expect(day).toEqual({ minimum: "-5", mean: "200", maximum: "3120", increase: null });
  });

  it("adds up the increase of a counter", () => {
    expect(summarizeDay([hour({ increase: "0.4" }), hour({ increase: "0.2" })])?.increase).toBe("0.6");
  });

  it("is nothing without hours", () => {
    expect(summarizeDay([])).toBeNull();
  });

  it("asks the statistics of each value for the last 24 hours, and leaves out what fails", async () => {
    const get = vi.fn((path: string): Promise<StatisticsReply> =>
      path.startsWith("/api/v1/statistics/power")
        ? Promise.resolve({ items: [hour({ mean: "5", minimum: "1", maximum: "9" })] })
        : Promise.reject(new Error("503")),
    );
    const now = new Date("2026-12-13T12:00:00Z");
    const day = await loadDay({ get }, [
      { point: "ac_power", entity_id: "power", unit: "W" },
      { point: "temp", entity_id: "temp", unit: "°C" },
    ], now);
    expect(get).toHaveBeenCalledWith(
      "/api/v1/statistics/power?period=hour&from=2026-12-12T12%3A00%3A00.000Z&to=2026-12-13T12%3A00%3A00.000Z",
    );
    expect(day).toEqual([{ point: "ac_power", unit: "W", minimum: "1", mean: "5", maximum: "9", increase: null }]);
  });

  it("leaves out a value without hours", async () => {
    const get = vi.fn((_path: string): Promise<StatisticsReply> => Promise.resolve({ items: [] }));
    expect(await loadDay({ get }, [{ point: "a", entity_id: "a", unit: null }], new Date())).toEqual([]);
  });
});

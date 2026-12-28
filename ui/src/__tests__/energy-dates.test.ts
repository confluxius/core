import { afterEach, describe, expect, it, vi } from "vitest";
import { clampDate, clockIn, periodLabel, shiftDate, startOf } from "../energyDates";

describe("the dates of the energy page", () => {
  it.each([
    ["day", "2026-03-01", -1, "2026-02-28"],
    ["day", "2026-12-31", 1, "2027-01-01"],
    ["month", "2026-01-31", 1, "2026-02-28"],
    ["month", "2026-01-15", -1, "2025-12-15"],
    ["year", "2028-02-29", -1, "2027-02-28"],
  ] as const)("a %s from %s by %i is %s", (span, date, steps, expected) => {
    expect(shiftDate(span, date, steps)).toBe(expected);
  });

  it.each([
    ["2026-12-20", "2026-12-20"],
    [null, "2026-12-27"],
    ["2026-13-01", "2026-12-27"],
    ["2026-02-30", "2026-12-27"],
    ["quatsch", "2026-12-27"],
    ["2027-01-01", "2026-12-27"],
    ["2026-01-01", "2026-11-21"],
  ])("%s becomes %s", (date, expected) => {
    expect(clampDate(date, "2026-11-21", "2026-12-27")).toBe(expected);
  });

  it("without data the date stays as it is", () => {
    expect(clampDate("2026-01-01", null, "2026-12-27")).toBe("2026-01-01");
  });

  it("a period starts on its first day", () => {
    const spans = ["day", "month", "year"] as const;
    expect(spans.map((span) => startOf(span, "2026-12-27")))
      .toEqual(["2026-12-27", "2026-12-01", "2026-01-01"]);
  });

  it("the labels follow the language", () => {
    expect(periodLabel("day", "2026-12-27", "de")).toBe("So., 27.12.2026");
    expect(periodLabel("month", "2026-12-01", "de")).toBe("Dezember 2026");
    expect(periodLabel("month", "2026-12-01", "en")).toBe("December 2026");
    expect(periodLabel("year", "2026-01-01", "de")).toBe("2026");
  });
});

describe("the clock of the plant", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("does not depend on the zone of the browser", () => {
    vi.stubEnv("TZ", "America/New_York");
    expect(new Date("2026-12-27T13:00:00Z").getHours()).toBe(8);
    expect(clockIn("2026-12-27T13:00:00Z", "Europe/Berlin", "de")).toBe("14:00");
    expect(periodLabel("day", "2026-12-27", "de")).toBe("So., 27.12.2026");
    expect(shiftDate("day", "2026-12-27", 1)).toBe("2026-12-28");
  });

  it("an unknown zone falls back to UTC", () => {
    expect(clockIn("2026-12-27T13:00:00Z", "CustomZone(1)", "de")).toBe("13:00");
  });
});

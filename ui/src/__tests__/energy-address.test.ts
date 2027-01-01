import { describe, expect, it } from "vitest";
import { createMemoryHistory } from "vue-router";
import { readAddress, readingLink, writeAddress } from "../energyAddress";
import { createAppRouter } from "../router";

describe("the address of the energy page", () => {
  it("still opens the balance under its old addresses", () => {
    expect(readAddress({})).toEqual({ show: "balance", span: "day", date: null, values: [] });
    expect(readAddress({ ansicht: "monat", datum: "2026-12-01" })).toEqual({
      show: "balance", span: "month", date: "2026-12-01", values: [],
    });
  });
  it("comes back as it was written", () => {
    const address = { show: "readings", span: "year", date: "2026-01-01", values: ["sensor.a", "sensor.b"] } as const;
    const query = writeAddress({ ...address, values: [...address.values] });
    expect(query).toEqual({ zeige: "messwerte", ansicht: "jahr", datum: "2026-01-01", werte: "sensor.a,sensor.b" });
    expect(readAddress(query)).toEqual(address);
  });
  it("makes the best of a broken one", () => {
    const { values, date, show } = readAddress({ zeige: "x", datum: "2026-13-01", werte: "a,a,,b" });
    expect([values, date, show]).toEqual([["a", "b"], null, "balance"]);
    expect(readAddress({ werte: "1,2,3,4,5,6,7,8,9" }).values).toHaveLength(8);
    expect(readAddress({ werte: ["a", "b"] }).values).toEqual([]);
  });
  it("leads to one value today", () => {
    expect(readingLink("sensor.a")).toEqual({
      name: "energy", query: { zeige: "messwerte", ansicht: "tag", werte: "sensor.a" },
    });
  });
});

it("is an address the page is really found under", () => {
  const router = createAppRouter(createMemoryHistory());
  expect(router.resolve("/auswertung").name).toBe("energy");
  expect(router.resolve(readingLink("sensor.a")).path).toBe("/auswertung");
});

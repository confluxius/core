import { describe, expect, it } from "vitest";
import de from "../locales/de.json";
import en from "../locales/en.json";
import { backlogOf, deliveryStatus } from "../stores/exportDelivery";
import { statusOf } from "../stores/exportSelection";
import { delivery, exportTarget } from "./exportHelpers";

describe("what a history target says about itself, in words", () => {
  it.each([
    ["starting", "starting", "idle", "noch nichts gesendet", "nothing sent yet"],
    ["ok", "ok", "ok", "verbunden", "connected"],
    ["rejected", "rejected", "warn", "Werte abgelehnt", "values rejected"],
    ["history_off", "history_off", "warn", "Historie ist aus", "history is off"],
    ["unreachable", "unreachable", "bad", "nicht erreichbar", "unreachable"],
    ["login_refused", "login_refused", "bad", "Anmeldung abgelehnt", "login refused"],
    ["unknown_target", "unknown_target", "bad", "Ziel unbekannt", "target unknown"],
    ["too_large", "too_large", "bad", "Anfrage zu groß", "request too large"],
    ["all_refused", "all_refused", "bad", "angehalten, alles abgelehnt", "stopped, all rejected"],
    ["resource_credentials", "resource_credentials", "bad", "Verbindung hat eigene Anmeldung", "connection has its own login"],
    ["unknown", "unknown", "warn", "Zustand unbekannt", "state unknown"],
    ["something_new", "unknown", "warn", "Zustand unbekannt", "state unknown"],
    ["toString", "unknown", "warn", "Zustand unbekannt", "state unknown"],
    [null, "none", "idle", "keine Angabe", "no information"],
  ])("%s", (state, name, tone, german, english) => {
    const found = deliveryStatus(delivery({ state: state as string | null }));
    const key = `exports.delivery.status.${name}`;
    expect(found).toEqual({ key, tone });
    expect([(de as Record<string, string>)[key], (en as Record<string, string>)[key]]).toEqual([german, english]);
  });
});

describe("how far behind a history target is", () => {
  const of = (age: number | null, state: string | null = "ok") =>
    backlogOf(delivery({ state, backlog_age_seconds: age }));
  const current = { key: "exports.delivery.backlog.current", params: {} };
  const key = (name: string, count?: number) => ({
    key: `exports.delivery.backlog.${name}`,
    params: count === undefined ? {} : { count },
  });

  it.each([
    [null, current],
    [0, current],
    [119, current],
    [120, key("minutes", 2)],
    [3599, key("minutes", 59)],
    [3600, key("hour")],
    [7199, key("hour")],
    [7200, key("hours", 2)],
    [172799, key("hours", 47)],
    [172800, key("days", 2)],
  ])("%s seconds", (age, expected) => {
    expect(of(age)).toEqual(expected);
  });

  it("is up to date only where the last answer was an answer to values", () => {
    expect(of(30, "rejected")).toEqual(current);
    for (const state of ["starting", "unreachable", "login_refused", "unknown"]) {
      expect(of(null, state)).toBeNull();
      expect(of(30, state)).toBeNull();
    }
    expect(of(4000, "unreachable")).toEqual(key("hour"));
  });

  it("says nothing for a target that does not run or has no history", () => {
    expect(of(null, null)).toBeNull();
    expect(of(4000, null)).toBeNull();
    expect(of(4000, "history_off")).toBeNull();
  });
});

describe("the status of a history target in the list", () => {
  const of = (extra: Parameters<typeof exportTarget>[0]) =>
    statusOf(exportTarget({ connection: null, delivery: delivery(), ...extra }));

  it("follows what the target says while it runs, never a broker", () => {
    expect(of({})).toEqual({ key: "exports.delivery.status.ok", tone: "ok" });
    expect(of({ delivery: delivery({ state: "starting" }) })).toEqual({
      key: "exports.delivery.status.starting",
      tone: "idle",
    });
  });
  it("is grey while it does not run", () => {
    const off = { key: "exports.status.off", tone: "idle" };
    expect(of({ state: null, delivery: delivery({ state: null }) })).toEqual(off);
    expect(of({ state: "stopped", delivery: delivery({ state: null }) })).toEqual(off);
  });
  it("a failed instance stays a failure, a starting one is starting", () => {
    expect(of({ state: "failed" })).toEqual({ key: "exports.status.failed", tone: "bad" });
    expect(of({ state: "starting" })).toEqual({ key: "exports.status.starting", tone: "warn" });
  });
  it("an entry without the key is a target at a broker", () => {
    const old = exportTarget();
    delete (old as { delivery?: unknown }).delivery;
    expect(statusOf(old)).toEqual({ key: "exports.status.connected", tone: "ok" });
  });
});

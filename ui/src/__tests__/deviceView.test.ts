import { describe, expect, it } from "vitest";
import type { EntityRecord, IntegrationRecord, StateRecord } from "../stores/devices";
import { instanceFields, lastSeenOf, mainValueOf, statusOf } from "../stores/deviceView";

function entity(uid: string, unit: string | null, extra: Partial<EntityRecord> = {}): EntityRecord {
  return { uid, entity_id: `sensor.${uid}`, device_uid: "d1", unit, measurement_class: null, ...extra };
}
function state(uid: string, value: unknown, quality = "valid", at = "2026-12-15T10:00:00Z"): StateRecord {
  return { entity_uid: uid, value_type: "number", value, received_at: at, quality };
}
function states(...list: StateRecord[]): Record<string, StateRecord> {
  return Object.fromEntries(list.map((s) => [s.entity_uid, s]));
}

const POWER = entity("p", "W");
const ENERGY = entity("e", "Wh");

describe("the leading value", () => {
  it("is the power when it has a value", () => {
    expect(mainValueOf([POWER, ENERGY], states(state("p", 12), state("e", 3000)))).toEqual({ value: "12", unit: "W" });
  });

  it("is the meter reading when the power has no value", () => {
    expect(mainValueOf([POWER, ENERGY], states(state("p", null), state("e", 3000)))).toEqual({
      value: "3",
      unit: "kWh",
      reading: true,
    });
  });

  it("is nothing without a value", () => {
    expect(mainValueOf([POWER, ENERGY], states(state("e", null)))).toBeNull();
    expect(mainValueOf([POWER], {})).toBeNull();
  });
});

describe("the state of the row", () => {
  it("is a problem when the instance failed", () => {
    expect(statusOf([POWER], {}, "failed")).toEqual({ status: "problem", stateKey: "devices.state.failed" });
  });

  it("is unknown while the instance does not run", () => {
    expect(statusOf([POWER], {}, "starting")).toEqual({ status: "unknown", stateKey: "devices.state.starting" });
  });

  it("names the quality when the power is not valid", () => {
    expect(statusOf([POWER], states(state("p", 1, "stale")), "running")).toEqual({
      status: "unknown",
      stateKey: "devices.state.quality",
    });
  });

  // a switched off plug: a relay and a temperature, no power
  const RELAY = entity("r", null);
  const TEMPERATURE = entity("t", "°C");
  const off = states(state("r", null, "unavailable"), state("t", null, "unavailable"));

  it("is not reachable when no value of an attached device is available, whatever the units", () => {
    const expected = { status: "unknown", stateKey: "devices.state.unreachable" };
    expect(statusOf([RELAY, TEMPERATURE], off, "running", "network")).toEqual(expected);
    expect(statusOf([POWER], states(state("p", null, "unavailable")), "running", "serial")).toEqual(expected);
  });

  it("never says connected without a single valid value", () => {
    const expected = { status: "unknown", stateKey: "devices.state.quality" };
    expect(statusOf([RELAY, TEMPERATURE], off, "running")).toEqual(expected); // attached to nothing, as computed values
    const mixed = states(state("r", 1, "stale"), state("t", null, "unavailable"));
    expect(statusOf([RELAY, TEMPERATURE], mixed, "running", "network")).toEqual(expected);
  });

  it("is ok when only some values are missing", () => {
    const some = states(state("r", 1), state("t", null, "unavailable"));
    expect(statusOf([RELAY, TEMPERATURE], some, "running", "network").stateKey).toBe("devices.state.running");
  });

  it("waits for the first value", () => {
    expect(statusOf([POWER], {}, "running")).toEqual({ status: "unknown", stateKey: "devices.state.waiting" });
  });

  it("is ok when values arrive", () => {
    expect(statusOf([POWER], states(state("p", 1)), "running")).toEqual({ status: "ok", stateKey: "devices.state.running" });
    expect(statusOf([], {}, "running")).toEqual({ status: "ok", stateKey: "devices.state.running" });
  });
});

describe("the last value", () => {
  it("is the newest one received", () => {
    const list = states(state("p", 1, "valid", "2026-12-15T10:00:00Z"), state("e", 1, "valid", "2026-12-15T11:00:00Z"));
    expect(lastSeenOf([POWER, ENERGY], list)).toBe("2026-12-15T11:00:00Z");
    expect(lastSeenOf([POWER], {})).toBeNull();
  });
});

describe("what the instance says", () => {
  it("has defaults without an instance", () => {
    expect(instanceFields(undefined, [])).toEqual({
      editable: false,
      feedback: null,
      attachment: "unknown",
      link: null,
      profileCheck: "not_required",
      profileRecord: null,
      profileInUse: null,
      profileFile: "",
      profileNewer: false,
      profileProblem: "",
      problems: [],
    });
  });

  it("takes the profile problem and names the values without a result", () => {
    const record: IntegrationRecord = {
      id: "i",
      plugin: "computed",
      state: "running",
      problem: { code: "device_profile_invalid", message: "kaputt" },
      value_problems: [
        { point: "sum", code: "missing", message: "fehlt" },
        { point: "other", code: "missing", message: "fehlt auch" },
      ],
    };
    const fields = instanceFields(record, [entity("s", "W", { point: "sum", name_text: "Summe" })]);
    expect(fields.profileProblem).toBe("kaputt");
    expect(fields.problems).toEqual([
      { point: "sum", name: "Summe", message: "fehlt" },
      { point: "other", name: "other", message: "fehlt auch" },
    ]);
  });

  it("leaves other problems of the instance out", () => {
    const record: IntegrationRecord = { id: "i", plugin: "p", state: "failed", problem: { code: "connect_failed", message: "x" } };
    expect(instanceFields(record, []).profileProblem).toBe("");
  });
});

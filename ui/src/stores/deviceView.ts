// The parts of a device row that come from its values and its instance, each on its own.
import { asText } from "../asText";
import type { DeviceView, EntityRecord, IntegrationRecord, StateRecord } from "./devices";
import { reading } from "./display";

type States = Record<string, StateRecord>;
type InstanceFields = Pick<
  DeviceView,
  | "editable"
  | "profileCheck"
  | "feedback"
  | "attachment"
  | "link"
  | "profileRecord"
  | "profileInUse"
  | "profileFile"
  | "profileNewer"
  | "profileProblem"
  | "problems"
>;

const POWER_UNITS = ["W", "kW"];
const ENERGY_UNITS = ["Wh", "kWh", "MWh"];
const PROBLEM_STATES = new Set(["failed", "rejected", "config_invalid", "retrying"]);

/** The first value in one of the units that has a state, with that state. */
function firstWithState(
  own: EntityRecord[],
  states: States,
  units: string[],
): { entity: EntityRecord; state: StateRecord } | undefined {
  for (const entity of own) {
    const state = states[entity.uid];
    if (state && units.includes(entity.unit ?? "")) return { entity, state };
  }
  return undefined;
}

/** The newest time a value of the device was received. */
export function lastSeenOf(own: EntityRecord[], states: States): string | null {
  let newest: string | null = null;
  for (const e of own) {
    const at = states[e.uid]?.received_at;
    // the times are ISO 8601 in UTC: as text they order like the moments
    if (typeof at === "string" && (newest === null || at > newest)) newest = at;
  }
  return newest;
}

/** The text key for a device without a single valid value; null: it has one, or none has arrived.
 * Only a device on a connection can be out of reach, computed values cannot. */
function silentKey(own: EntityRecord[], states: States, attachment: IntegrationRecord["attachment"]): string | null {
  const known = own.flatMap((e) => states[e.uid]?.quality ?? []);
  if (known.length === 0 || known.includes("valid")) return null;
  const attached = attachment === "network" || attachment === "serial" || attachment === "bluetooth";
  return attached && known.every((q) => q === "unavailable") ? "devices.state.unreachable" : "devices.state.quality";
}

/** Whether the row shows a problem, and the text key of its state. "Connected" stands only where
 * the device delivers values. */
export function statusOf(
  own: EntityRecord[],
  states: States,
  instanceState: string,
  attachment?: IntegrationRecord["attachment"],
): Pick<DeviceView, "status" | "stateKey"> {
  if (PROBLEM_STATES.has(instanceState)) {
    return { status: "problem", stateKey: `devices.state.${instanceState}` };
  }
  if (instanceState !== "running") return { status: "unknown", stateKey: `devices.state.${instanceState}` };
  const silent = silentKey(own, states, attachment);
  if (silent !== null) return { status: "unknown", stateKey: silent };
  const power = firstWithState(own, states, POWER_UNITS);
  if (power && power.state.quality !== "valid") {
    return { status: "unknown", stateKey: "devices.state.quality" };
  }
  if (own.length > 0 && !own.some((e) => states[e.uid])) {
    return { status: "unknown", stateKey: "devices.state.waiting" };
  }
  return { status: "ok", stateKey: "devices.state.running" };
}

/** The value the row leads with: the power, else (also when the power has no value) the meter
 * reading, else nothing. */
export function mainValueOf(own: EntityRecord[], states: States): DeviceView["mainValue"] {
  const power = firstWithState(own, states, POWER_UNITS);
  if (power && power.state.value !== null) {
    return { value: asText(power.state.value), unit: power.entity.unit ?? "" };
  }
  const energy = firstWithState(own, states, ENERGY_UNITS);
  if (!energy || energy.state.value === null) return null;
  return { ...reading(asText(energy.state.value), energy.entity.unit ?? ""), reading: true };
}

type ProfileFields = Pick<
  DeviceView,
  "profileCheck" | "profileRecord" | "profileInUse" | "profileFile" | "profileNewer" | "profileProblem"
>;

/** The profile of the device as its instance reports it. */
function profileFields(record: IntegrationRecord | undefined): ProfileFields {
  const problem = record?.problem;
  return {
    profileCheck: record?.profile_check_state || "not_required",
    profileRecord: record?.profile_check || null,
    profileInUse: record?.profile_in_use || null,
    profileFile: record?.profile_file || "",
    profileNewer: record?.profile_newer === true,
    profileProblem: problem?.code.startsWith("device_profile_") ? problem.message : "",
  };
}

/** What the instance of the device says about it; `record` is undefined without a known instance. */
export function instanceFields(record: IntegrationRecord | undefined, own: EntityRecord[]): InstanceFields {
  return {
    editable: record?.editable === true,
    feedback: record?.feedback || null,
    attachment: record?.attachment || "unknown",
    link: record?.link || null,
    ...profileFields(record),
    problems: (record?.value_problems || []).map((p) => {
      const found = own.find((e) => e.point === p.point);
      return { point: p.point, name: found?.name || found?.name_text || p.point, message: p.message };
    }),
  };
}

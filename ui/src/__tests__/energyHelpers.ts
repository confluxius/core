import type { EnergyDoc, EnergyNow, EnergyPeriod, EnergyQuantity, EnergyValue } from "../api/types";

const QUANTITIES: EnergyQuantity[] = [
  "pv_production", "grid_import", "grid_export", "battery_charge", "battery_discharge", "house_consumption",
];
type Amounts = Partial<Record<EnergyQuantity, string | null>>;

function values(amounts: Amounts, complete: boolean): Record<EnergyQuantity, EnergyValue> {
  const one = (quantity: EnergyQuantity): EnergyValue => {
    const energy = amounts[quantity];
    const origin = quantity === "house_consumption" ? "calculated" : "measured";
    if (energy === undefined) return { energy_kwh: null, status: "not_assigned", origin };
    if (energy === null) return { energy_kwh: null, status: "not_computable", origin };
    return { energy_kwh: energy, status: complete ? "complete" : "partial", origin };
  };
  return {
    pv_production: one("pv_production"),
    grid_import: one("grid_import"),
    grid_export: one("grid_export"),
    battery_charge: one("battery_charge"),
    battery_discharge: one("battery_discharge"),
    house_consumption: one("house_consumption"),
  };
}

/** The plant of the examples: 7.8 kWh produced, 6 sold, 19.8 bought, 21.6 used, no battery. */
export const DAY: Amounts = {
  pv_production: "7.8", grid_import: "19.8", grid_export: "6", house_consumption: "21.6",
};

export function period(start: string, amounts: Amounts = DAY, extra: Partial<EnergyPeriod> = {}): EnergyPeriod {
  const complete = extra.complete ?? true;
  return {
    start,
    hours: 14,
    complete,
    values: values(amounts, complete),
    kpis: {
      self_consumption: { value: "1.8", reason: null },
      self_consumption_rate: { value: "0.230769", reason: null },
      autarky: { value: "0.083333", reason: null },
    },
    ...extra,
  };
}

/** Compared sums of an example: every amount that is known. */
export function known(amounts: Amounts): Partial<Record<EnergyQuantity, string>> {
  const found: Partial<Record<EnergyQuantity, string>> = {};
  for (const quantity of QUANTITIES) {
    const amount = amounts[quantity];
    if (typeof amount === "string") found[quantity] = amount;
  }
  return found;
}

export function energyDoc(extra: Partial<EnergyDoc> = {}): EnergyDoc {
  return {
    span: "day",
    date: "2026-12-27",
    today: "2026-12-27",
    zone: "Europe/Berlin",
    start: "2026-12-26T23:00:00Z",
    until: "2026-12-27T13:00:00Z",
    first_day: "2026-11-21",
    plausible: true,
    total: period("2026-12-27"),
    items: [],
    compared: known(DAY),
    curve: null,
    sources: [
      { quantity: "pv_production", device_uid: "wr", entity_id: "sensor.wr_ac", kind: "power", energy_kwh: "7.8", whole_kwh: false },
      { quantity: "grid_export", device_uid: "net", entity_id: "sensor.net_280", kind: "counter", energy_kwh: "6", whole_kwh: true },
      { quantity: "grid_import", device_uid: "weg", entity_id: "sensor.weg_180", kind: "counter", energy_kwh: null, whole_kwh: false },
    ],
    hints: [],
    ...extra,
  };
}

export function energyNow(watts: Partial<Record<EnergyQuantity, string>>): EnergyNow {
  const one = (quantity: EnergyQuantity) => {
    const power = watts[quantity];
    return power === undefined ? { power_w: null, status: "not_available" } : { power_w: power, status: "valid" };
  };
  return {
    values: {
      pv_production: one("pv_production"),
      grid_import: one("grid_import"),
      grid_export: one("grid_export"),
      battery_charge: one("battery_charge"),
      battery_discharge: one("battery_discharge"),
      house_consumption: one("house_consumption"),
    },
  };
}

import { watts } from "./energyText";
import { t } from "./text";

/** Below this the power is the noise of the measurement, not a direction. */
const RESTING_W = 10;

/** What a storage does with its power (charging is positive); null: not known. */
export function flowText(power: string | null, language: string): string | null {
  if (power === null) return null;
  const value = Number(power);
  if (Math.abs(value) < RESTING_W) return t("energy.storage.resting");
  const name = value > 0 ? "energy.storage.charging" : "energy.storage.discharging";
  return t(name, { power: watts(Math.abs(value), language) });
}

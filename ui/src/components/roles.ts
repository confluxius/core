import type { TestEntity } from "../api/types";
import type { EntityRecord } from "../stores/devices";
import { hasPoint } from "./hasPoint";

const VALUE_UNITS = new Set(["W", "kW", "Wh", "kWh", "MWh"]);

const isCharge = (entity: { measurement_class: string | null }) => entity.measurement_class === "battery_level";

/** The points of a device that can take a role: in the energy balance, or as the storage of the
 * plant on the energy page. */
export function rolePoints(entities: EntityRecord[]): string[] {
  return entities.filter(hasPoint).filter((e) => VALUE_UNITS.has(e.unit ?? "") || isCharge(e)).map((e) => e.point);
}

const POWER_UNITS = new Set(["W", "kW"]);
const ENERGY_UNITS = new Set(["Wh", "kWh", "MWh"]);
const DIRECTED_ROLES = ["grid_import", "grid_export", "pv_production", "house_consumption", "battery_charge", "battery_discharge"];
const SIGNED_ROLES = ["grid_power", "battery_power"];
/** What was offered before the unit of a value is known. */
const USUAL_ROLES = ["grid_import", "grid_export", "pv_production", "none"];

/** The roles a value can take in the energy balance, by its unit (as the catalog allows them):
 * power takes all, energy takes the directed ones, and the signed ones are for power only. A role
 * the point has already stays in the list. */
function rolesOfUnit(unitName: string): string[] {
  if (POWER_UNITS.has(unitName)) return [...SIGNED_ROLES, ...DIRECTED_ROLES, "none"];
  if (ENERGY_UNITS.has(unitName)) return [...DIRECTED_ROLES, "none"];
  return USUAL_ROLES;
}

export function rolesForUnit(unit: string | null | undefined, current?: string): string[] {
  const roles = rolesOfUnit(unit ?? "");
  return current && !roles.includes(current) ? [...roles, current] : roles;
}

/** The same for a value of a device; the state of charge is told by its class, not its unit. */
export function rolesForEntity(entity: Pick<EntityRecord, "unit" | "measurement_class">, current?: string): string[] {
  if (!isCharge(entity)) return rolesForUnit(entity.unit, current);
  const roles = ["battery_level", "none"];
  return current && !roles.includes(current) ? [...roles, current] : roles;
}

/** The stored `entities` with the changed roles. No profile gives the role of the storage, so
 * taking it away leaves nothing behind: the platform chooses by itself again. */
export function changedEntities(
  stored: Readonly<Record<string, { role?: string }>>, changed: Readonly<Record<string, string>>,
): Record<string, { role?: string }> {
  const result = { ...stored };
  for (const [point, role] of Object.entries(changed)) {
    const { role: before, ...rest } = stored[point] ?? {};
    if (role !== "none" || before !== "battery_level") result[point] = { ...rest, role };
    else if (Object.keys(rest).length > 0) result[point] = rest;
    else Reflect.deleteProperty(result, point);
  }
  return result;
}

/** The rows of the roles step from the test of a device: the roles the profile suggests and, where
 * it suggests any, the other power and energy values with "none", so that they can be given one
 * too. A device whose profile suggests no role gets no rows. Within one device the balance counts
 * one entity per quantity, so a second value with the same role does not count twice. */
export function rolesFromTest(entities: TestEntity[]): Record<string, string> {
  const roles: Record<string, string> = {};
  for (const entity of entities) {
    const role = entity.role_default ?? entity.role_suggested;
    if (role) roles[entity.point] = role;
  }
  if (Object.keys(roles).length === 0) return roles;
  for (const entity of entities) {
    if (entity.point in roles) continue;
    if (POWER_UNITS.has(entity.unit ?? "") || ENERGY_UNITS.has(entity.unit ?? "")) roles[entity.point] = "none";
  }
  return roles;
}

/** The `entities` of a new device: every chosen role, except "none" on a row the person was only
 * offered (the profile suggested nothing there). */
export function entityRoles(roles: Record<string, string>, entities: TestEntity[]): Record<string, { role: string }> {
  const suggested = new Set(entities.filter((e) => e.role_default ?? e.role_suggested).map((e) => e.point));
  const known = new Set(entities.map((e) => e.point));
  return Object.fromEntries(
    Object.entries(roles)
      .filter(([point, role]) => role !== "" && !(role === "none" && known.has(point) && !suggested.has(point)))
      .map(([point, role]) => [point, { role }]),
  );
}


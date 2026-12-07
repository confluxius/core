import type { SetupField } from "../api/types";

/** The value as the plugin will see it: what was typed, else the default of the field (a form
 *  starts empty, so a field whose default is "" counts as "" and its dependents show). */
export function valueOf(fields: SetupField[], values: Record<string, unknown>, name: string): unknown {
  const value = values[name];
  if (value !== undefined) return value;
  const spec = fields.find((f) => f.name === name);
  return spec && spec.default !== null && spec.default !== undefined ? spec.default : undefined;
}

/** The fields that show for the values given: a field with `visible_when` shows when all named
 *  fields have the wanted value. */
export function visibleFields(fields: SetupField[], values: Record<string, unknown>): SetupField[] {
  return fields.filter((f) =>
    f.visible_when === null || f.visible_when === undefined
      ? true
      : Object.entries(f.visible_when).every(([key, wanted]) => valueOf(fields, values, key) === wanted),
  );
}

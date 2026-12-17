import type { SetupField } from "../api/types";

/** The value as the plugin will see it: what was typed, else the default of the field (a form
 *  starts empty, so a field whose default is "" counts as "" and its dependents show). */
export function valueOf(fields: SetupField[], values: Record<string, unknown>, name: string): unknown {
  const value = values[name];
  if (value !== undefined) return value;
  const spec = fields.find((f) => f.name === name);
  return spec?.default ?? undefined;
}

/** Whether a field shows: every field its `visible_when` names has the wanted value and, if it
 *  is among `fields`, shows itself (the rule of the server, `schema._visible`; a cycle counts as
 *  hidden). */
function shows(fields: SetupField[], values: Record<string, unknown>, field: SetupField, visiting: string[]): boolean {
  const condition = field.visible_when;
  if (condition === null || condition === undefined) return true;
  if (visiting.includes(field.name)) return false;
  return Object.entries(condition).every(([key, wanted]) => {
    // a field of another form step is not in `fields`: only its value counts then
    const target = fields.find((f) => f.name === key);
    const targetShows = target === undefined || shows(fields, values, target, [...visiting, field.name]);
    return targetShows && valueOf(fields, values, key) === wanted;
  });
}

/** The fields that show for the values given: a field with `visible_when` shows when all named
 *  fields show and have the wanted value. */
export function visibleFields(fields: SetupField[], values: Record<string, unknown>): SetupField[] {
  return fields.filter((f) => shows(fields, values, f, []));
}

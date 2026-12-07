import type { EntityRecord } from "../stores/devices";
import { t } from "../text";

/** What a person can read: the text of the platform, else the name the plugin gives the value
 * ("Leistung 1"), else the technical name. */
export function pointText(own: EntityRecord[], point: string): string {
  const text = t(`wizard.point.${point}`);
  if (text !== `wizard.point.${point}`) return text;
  return own.find((e) => e.point === point)?.name_text || point;
}

import type { DeviceRecord, EntityRecord } from "./devices";

/** What the rules call devices and values: names, not the ids of the configuration. */

export function deviceName(uid: string | null, devices: DeviceRecord[]): string {
  const found = devices.find((device) => device.uid === uid);
  return found ? (found.name ?? found.device_key) : "";
}

export const valueLabel = (entity: EntityRecord): string => entity.name || entity.name_text || entity.entity_id;

export const withDevice = (name: string, device: string): string => (device ? `${device} – ${name}` : name);

/** A value of a rule in words; one that is not known stays as it is written. */
export function valueName(id: string, entities: EntityRecord[], devices: DeviceRecord[]): string {
  const entity = entities.find((item) => item.entity_id === id);
  return entity ? withDevice(valueLabel(entity), deviceName(entity.device_uid, devices)) : id;
}

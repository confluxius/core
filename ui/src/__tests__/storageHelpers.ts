import type { StorageCurveDoc, StorageCurveItem, StorageItem, StoragesDoc } from "../api/types";

export function storage(extra: Partial<StorageItem> = {}): StorageItem {
  return {
    entity_id: "sensor.bank_soc", name: "Victron-Speicher", soc: "68.0", power_w: "850", remaining: "272.00",
    capacity: "400.00", measured_at: "2026-12-27T13:04:30Z", group: null, ...extra,
  };
}
export function storages(items: StorageItem[] = [storage()], extra: Partial<StoragesDoc> = {}): StoragesDoc {
  return { items, candidates: 0, suggest_group: false, counted: true, ...extra };
}
export function curveItem(extra: Partial<StorageCurveItem> = {}): StorageCurveItem {
  return {
    entity_id: "sensor.bank_soc", name: "Victron-Speicher", slot_seconds: 900, values: ["40", null, "23"],
    lowest: { value: "23", at: "2026-12-27T05:45:00+00:00" },
    highest: { value: "97", at: "2026-12-27T13:15:00+00:00" },
    ...extra,
  };
}
export function curveDoc(items: StorageCurveItem[] = [curveItem()], extra: Partial<StorageCurveDoc> = {}): StorageCurveDoc {
  return { date: "2026-12-27", zone: "Europe/Berlin", start: "2026-12-26T23:00:00+00:00", items, ...extra };
}

"""Persistence of devices and entities (the registry sink and its loader)."""

from __future__ import annotations

import json
import logging
import sqlite3

from confluxius.core.registry import DeviceRecord, EntityOverrides, EntityRecord
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType
from confluxius.storage.database import Database

log = logging.getLogger(__name__)

_UPSERT_DEVICE = """
INSERT INTO devices (
    uid, integration, device_key, name, manufacturer, model, firmware, instance, removed
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(uid) DO UPDATE SET
    integration = excluded.integration,
    device_key = excluded.device_key,
    name = excluded.name,
    manufacturer = excluded.manufacturer,
    model = excluded.model,
    firmware = excluded.firmware,
    instance = excluded.instance,
    removed = excluded.removed
"""

_UPSERT_ENTITY = """
INSERT INTO entities (
    uid, device_uid, point, entity_id, name, entity_type, measurement_class, unit,
    value_behavior, sign_convention, role, source_rank, orphaned, overrides, name_params
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(uid) DO UPDATE SET
    device_uid = excluded.device_uid,
    point = excluded.point,
    entity_id = excluded.entity_id,
    name = excluded.name,
    entity_type = excluded.entity_type,
    measurement_class = excluded.measurement_class,
    unit = excluded.unit,
    value_behavior = excluded.value_behavior,
    sign_convention = excluded.sign_convention,
    role = excluded.role,
    source_rank = excluded.source_rank,
    orphaned = excluded.orphaned,
    overrides = excluded.overrides,
    name_params = excluded.name_params
"""

_SELECT_DEVICES = (
    "SELECT uid, integration, device_key, name, manufacturer, model, firmware, instance, removed"
    " FROM devices ORDER BY uid"
)

_SELECT_ENTITIES = (
    "SELECT uid, device_uid, point, entity_id, name, entity_type, measurement_class, unit,"
    " value_behavior, sign_convention, role, source_rank, orphaned, overrides, name_params"
    " FROM entities ORDER BY uid"
)


def _read(conn: sqlite3.Connection) -> tuple[list[tuple], list[tuple]]:
    return (
        conn.execute(_SELECT_DEVICES).fetchall(),
        conn.execute(_SELECT_ENTITIES).fetchall(),
    )


class MetadataStore:
    """Implements RegistrySink: every change is queued as an upsert."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def device_saved(self, record: DeviceRecord) -> None:
        row = (
            record.uid,
            record.integration,
            record.device_key,
            record.name,
            record.manufacturer,
            record.model,
            record.firmware,
            record.instance,
            1 if record.removed else 0,
        )
        self._db.submit(lambda conn: conn.execute(_UPSERT_DEVICE, row))

    def entity_saved(self, record: EntityRecord) -> None:
        d = record.description
        overrides = json.dumps({"name": record.overrides.name, "enabled": record.overrides.enabled})
        row = (
            record.uid,
            record.device_uid,
            d.point,
            record.entity_id,
            d.name,
            d.entity_type.value,
            d.measurement_class,
            d.unit,
            d.value_behavior,
            d.sign_convention,
            d.role,
            d.source_rank,
            1 if record.orphaned else 0,
            overrides,
            json.dumps(d.name_params_map),
        )
        self._db.submit(lambda conn: conn.execute(_UPSERT_ENTITY, row))

    async def load(self) -> tuple[list[DeviceRecord], list[EntityRecord]]:
        device_rows, entity_rows = await self._db.call(_read)
        devices = [
            DeviceRecord(
                uid=uid,
                integration=integration,
                device_key=device_key,
                name=name,
                manufacturer=manufacturer,
                model=model,
                firmware=firmware,
                instance=instance,
                removed=bool(removed),
            )
            for (
                uid,
                integration,
                device_key,
                name,
                manufacturer,
                model,
                firmware,
                instance,
                removed,
            ) in device_rows
        ]
        entities: list[EntityRecord] = []
        for row in entity_rows:
            try:
                entities.append(_entity(row))
            except (ValueError, TypeError, KeyError):
                log.warning("skipping unreadable entity row %s", row[0])
        return devices, entities


def _entity(row: tuple) -> EntityRecord:
    (uid, device_uid, point, entity_id, name, entity_type, measurement_class, unit) = row[:8]
    (value_behavior, sign_convention, role, source_rank, orphaned, overrides, params) = row[8:]
    data = json.loads(overrides)
    return EntityRecord(
        uid=uid,
        device_uid=device_uid,
        entity_id=entity_id,
        description=EntityDescription(
            point=point,
            name=name,
            entity_type=EntityType(entity_type),
            measurement_class=measurement_class,
            unit=unit,
            value_behavior=value_behavior,
            sign_convention=sign_convention,
            role=role,
            source_rank=source_rank,
            name_params=json.loads(params),
        ),
        orphaned=bool(orphaned),
        overrides=EntityOverrides(name=data["name"], enabled=bool(data["enabled"])),
    )

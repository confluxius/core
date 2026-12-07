import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.registry import EntityOverrides, Registry, device_uid
from confluxius.core.state import State
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType, Flag, Quality
from confluxius.storage.database import Database
from confluxius.storage.metadata import MetadataStore
from confluxius.storage.states import StateStore, decode_value, encode_value

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)


def with_db(path, body):
    async def scenario():
        db = Database(path)
        await db.open(NOW)
        try:
            return await body(db)
        finally:
            await db.close()

    return asyncio.run(scenario())


@pytest.mark.parametrize("value", [Decimal("0.10"), Decimal("-1E+3"), True, False, "on", "", None])
def test_values_round_trip_exactly(value):
    decoded = decode_value(*encode_value(value))
    assert decoded == value and type(decoded) is type(value)
    if isinstance(value, Decimal):
        assert str(decoded) == str(value)


def test_registry_survives_a_restart(tmp_path):
    path = tmp_path / "c.db"

    async def write(db):
        registry = Registry(default_catalog(), MetadataStore(db))
        registry.add_device("sma", "1", name="Inverter", model="X")
        record = registry.add_entity(
            device_uid("sma", "1"),
            EntityDescription(
                point="p",
                name="P",
                entity_type=EntityType.SENSOR,
                measurement_class="power",
                unit="W",
                role="grid_power",
                sign_convention="positive_import",
                source_rank=2,
                name_params={"channel": "2"},
            ),
        )
        registry.set_overrides(record.uid, EntityOverrides(name="Mine", enabled=False))
        registry.sync_entities(device_uid("sma", "1"), [])
        return registry.devices(), registry.entities()

    async def read(db):
        return await MetadataStore(db).load()

    written = with_db(path, write)
    assert with_db(path, read) == written
    assert written[1][0].orphaned and written[1][0].overrides.name == "Mine"
    assert written[1][0].description.name_params_map == {"channel": "2"}


def test_states_survive_a_restart(tmp_path):
    path = tmp_path / "c.db"
    states = [
        State(
            entity_uid="a",
            value=Decimal("230.10"),
            measured_at=NOW,
            received_at=NOW,
            quality=Quality.VALID,
            flags=frozenset({Flag.TIME_UNCERTAIN, Flag.PENDING}),
        ),
        State(
            entity_uid="b",
            value=None,
            measured_at=NOW,
            received_at=NOW,
            quality=Quality.UNAVAILABLE,
        ),
    ]

    async def write(db):
        StateStore(db).save(states)
        StateStore(db).save(states[:1])  # upsert, no duplicate

    async def read(db):
        return await StateStore(db).load()

    with_db(path, write)
    assert with_db(path, read) == states


def test_unreadable_rows_are_skipped(tmp_path, caplog):
    path = tmp_path / "c.db"
    good = State(
        entity_uid="ok", value="x", measured_at=NOW, received_at=NOW, quality=Quality.VALID
    )

    async def write(db):
        StateStore(db).save([good])
        db.submit(
            lambda c: c.execute(
                "INSERT INTO last_states VALUES ('meter:SN4711:p', 'complex', '1+2j', ?, ?, 'valid', '')",
                (NOW.isoformat(), NOW.isoformat()),
            )
        )

    async def read(db):
        return await StateStore(db).load()

    with_db(path, write)
    assert with_db(path, read) == [good]
    assert "unreadable state row" in caplog.text
    assert "SN4711" not in caplog.text  # a uid may carry a meter number


def test_non_finite_decimals_are_skipped_on_load(tmp_path, caplog):
    path = tmp_path / "c.db"

    async def write(db):
        for uid, text in (("nan", "NaN"), ("inf", "Infinity")):
            db.submit(
                lambda c, uid=uid, text=text: c.execute(
                    "INSERT INTO last_states VALUES (?, 'decimal', ?, ?, ?, 'valid', '')",
                    (uid, text, NOW.isoformat(), NOW.isoformat()),
                )
            )

    async def read(db):
        return await StateStore(db).load()

    with_db(path, write)
    assert with_db(path, read) == []
    assert caplog.text.count("unreadable state row") == 2


def test_two_entities_cannot_share_an_entity_id(tmp_path):
    path = tmp_path / "c.db"

    async def write(db):
        store = MetadataStore(db)
        registry = Registry(default_catalog(), store)
        registry.add_device("sma", "1", name="Inverter")
        description = EntityDescription(
            point="p", name="P", entity_type=EntityType.SENSOR, measurement_class="power", unit="W"
        )
        first = registry.add_entity(device_uid("sma", "1"), description)
        second = registry.add_entity(
            device_uid("sma", "1"),
            EntityDescription(
                point="q",
                name="Q",
                entity_type=EntityType.SENSOR,
                measurement_class="power",
                unit="W",
            ),
        )
        # Force a clash: the second record is written again with the first one's entity id.
        from dataclasses import replace

        store.entity_saved(replace(second, entity_id=first.entity_id))
        await db.call(lambda c: None)  # wait until the queue is drained
        return db.failed_writes

    assert with_db(path, write) == 1

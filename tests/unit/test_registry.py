import pytest

from confluxius.core.catalog import CatalogError, default_catalog
from confluxius.core.registry import (
    EntityOverrides,
    Registry,
    RegistryError,
    device_uid,
    entity_uid,
)
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType


class Sink:
    def __init__(self):
        self.saved = []

    def device_saved(self, record):
        self.saved.append(("device", record.uid))

    def entity_saved(self, record):
        self.saved.append(("entity", record.uid))


def power(point="ac_power", **changes):
    values = {
        "point": point,
        "name": "AC power",
        "entity_type": EntityType.SENSOR,
        "measurement_class": "power",
        "unit": "W",
    }
    values.update(changes)
    return EntityDescription(**values)


@pytest.fixture
def registry():
    sink = Sink()
    registry = Registry(default_catalog(), sink)
    registry.add_device("sma", "SN 123", name="Inverter")
    registry.sink_log = sink.saved
    return registry


DEV = device_uid("sma", "SN 123")


def test_uids_encode_their_parts():
    assert device_uid("sma", "SN 123") == "sma:SN%20123"
    assert entity_uid("a:b", "c", "d") == "a%3Ab:c:d"
    assert entity_uid("a", "b:c", "d") != entity_uid("a:b", "c", "d")


def test_add_entity_assigns_uid_and_entity_id(registry):
    record = registry.add_entity(DEV, power())
    assert record.uid == entity_uid("sma", "SN 123", "ac_power")
    assert record.entity_id == "sensor.sn_123_ac_power"
    assert registry.sink_log[-1] == ("entity", record.uid)


def test_entity_id_collision_gets_a_suffix(registry):
    registry.add_device("sma", "sn-123", name="Twin")
    first = registry.add_entity(DEV, power())
    second = registry.add_entity(device_uid("sma", "sn-123"), power())
    assert (first.entity_id, second.entity_id) == (
        "sensor.sn_123_ac_power",
        "sensor.sn_123_ac_power_2",
    )


def test_rename_keeps_the_uid(registry):
    record = registry.add_entity(DEV, power())
    renamed = registry.rename(record.uid, "sensor.pv")
    assert renamed.uid == record.uid
    assert registry.entity_by_id("sensor.pv").uid == record.uid
    with pytest.raises(RegistryError):
        registry.entity_by_id("sensor.sn_123_ac_power")


@pytest.mark.parametrize(
    "bad", ["Sensor.pv", "sensor.", "switch.pv", "sensor.pv-1", "pv", "sensor.pv\n"]
)
def test_rename_rejects_invalid_ids(registry, bad):
    record = registry.add_entity(DEV, power())
    with pytest.raises(RegistryError) as caught:
        registry.rename(record.uid, bad)
    assert caught.value.code == "invalid_entity_id"


def test_duplicates_are_rejected(registry):
    record = registry.add_entity(DEV, power())
    other = registry.add_entity(DEV, power("dc_power"))
    with pytest.raises(RegistryError) as caught:
        registry.add_entity(DEV, power())
    assert caught.value.code == "duplicate_entity"
    with pytest.raises(RegistryError) as caught:
        registry.rename(other.uid, record.entity_id)
    assert caught.value.code == "duplicate_entity_id"
    with pytest.raises(RegistryError) as caught:
        registry.add_device("sma", "SN 123", name="again")
    assert caught.value.code == "duplicate_device"


def test_unknown_device_and_invalid_description_are_rejected(registry):
    with pytest.raises(RegistryError) as caught:
        registry.add_entity("nope:x", power())
    assert caught.value.code == "unknown_device"
    with pytest.raises(CatalogError):
        registry.add_entity(DEV, power(unit="kWh"))


def test_sync_adds_updates_orphans_and_restores(registry):
    a = registry.add_entity(DEV, power("a"))
    registry.add_entity(DEV, power("b"))
    registry.set_overrides(a.uid, EntityOverrides(name="Mine"))

    result = registry.sync_entities(DEV, [power("a", name="New"), power("c")])
    uid = lambda p: entity_uid("sma", "SN 123", p)
    assert result.added == (uid("c"),)
    assert result.updated == (uid("a"),)
    assert result.orphaned == (uid("b"),)
    assert registry.entity(uid("a")).display_name == "Mine"
    assert registry.entity(uid("a")).entity_id == a.entity_id
    assert registry.entity(uid("b")).orphaned and not registry.entity(uid("b")).active

    again = registry.sync_entities(DEV, [power("a", name="New"), power("b"), power("c")])
    assert again.restored == (uid("b"),)
    assert again.added == again.updated == again.orphaned == ()


def test_sync_is_all_or_nothing(registry):
    before = registry.entities()
    with pytest.raises(CatalogError):
        registry.sync_entities(DEV, [power("x"), power("y", unit="V")])
    with pytest.raises(RegistryError):
        registry.sync_entities(DEV, [power("x"), power("x")])
    assert registry.entities() == before


def test_load_restores_without_sink_and_rejects_duplicates(registry):
    record = registry.add_entity(DEV, power())
    sink = Sink()
    fresh = Registry(default_catalog(), sink)
    fresh.load(registry.devices(), registry.entities())
    assert fresh.entity(record.uid) == record
    assert sink.saved == []
    with pytest.raises(RegistryError):
        fresh.load(registry.devices(), [record, record])


def test_revision_rises_on_every_saved_entity_and_device_but_not_on_load():
    from confluxius.core.registry import DeviceRecord

    registry = Registry(default_catalog())
    calls = []
    registry.add_listener(lambda: calls.append(registry.revision))
    assert registry.revision == 0
    device = registry.add_device("example", "SN1", name="Inverter")
    assert registry.revision == 1
    registry.sync_entities(device.uid, (power("a"), power("b")))
    assert registry.revision == 3
    uid = entity_uid("example", "SN1", "a")
    registry.rename(uid, "sensor.renamed")
    assert registry.revision == 4
    registry.set_overrides(uid, EntityOverrides(name="Mine"))
    assert registry.revision == 5
    registry.update_device(device.uid, firmware="2.0")
    assert registry.revision == 6
    assert calls == [1, 2, 3, 4, 5, 6]
    registry.load([DeviceRecord(uid="x:y", integration="x", device_key="y", name="Y")], [])
    assert registry.revision == 6
    assert calls == [1, 2, 3, 4, 5, 6]


def test_registry_watch_returns_once_the_revision_passes_after():
    import asyncio

    from confluxius.core.registry import RegistryWatch

    async def scenario():
        registry = Registry(default_catalog())
        device = registry.add_device("example", "SN1", name="Inverter")
        registry.sync_entities(device.uid, (power("a"),))
        watch = RegistryWatch(registry)
        assert await watch.wait(0) == registry.revision  # already past
        waiting = asyncio.ensure_future(watch.wait(registry.revision))
        for _ in range(5):
            await asyncio.sleep(0)
        assert not waiting.done()
        registry.rename(entity_uid("example", "SN1", "a"), "sensor.renamed")
        assert await asyncio.wait_for(waiting, 1) == registry.revision

    asyncio.run(scenario())


def test_orphan_device_marks_all_its_entities_and_nothing_else(registry):
    a = registry.add_entity(DEV, power("a"))
    b = registry.add_entity(DEV, power("b"))
    other = registry.add_device("sma", "SN 999", name="Other")
    c = registry.add_entity(other.uid, power("c"))

    assert set(registry.orphan_device(DEV)) == {a.uid, b.uid}
    assert registry.entity(a.uid).orphaned and registry.entity(b.uid).orphaned
    assert not registry.entity(c.uid).orphaned
    assert registry.orphan_device(DEV) == ()  # already orphaned: nothing more

    again = registry.sync_entities(DEV, [power("a"), power("b")])  # the device comes back
    assert set(again.restored) == {a.uid, b.uid}
    assert not registry.entity(a.uid).orphaned


def test_a_device_without_values_can_be_removed_and_come_back(registry):
    uid = registry.add_device("sma", "SN 1", name="Silent", instance="one").uid
    assert not registry.device_removed(uid)
    registry.orphan_device(uid)
    assert registry.device_removed(uid)
    registry.update_device(uid, name="Renamed")  # a new name does not bring it back
    assert registry.device_removed(uid)
    registry.update_device(uid, instance="two")  # a setup registers it
    assert not registry.device_removed(uid) and registry.device(uid).instance == "two"


def test_a_device_whose_values_are_all_gone_counts_as_removed(registry):
    record = registry.add_entity(DEV, power("a"))
    assert not registry.device_removed(DEV)
    registry.sync_entities(DEV, [])
    assert registry.entity(record.uid).orphaned and registry.device_removed(DEV)


def test_set_name_keeps_the_rest_of_the_overrides(registry):
    record = registry.add_entity(DEV, power())
    registry.set_overrides(record.uid, EntityOverrides(enabled=False))
    named = registry.set_name(record.uid, "South roof")
    assert named.overrides == EntityOverrides(name="South roof", enabled=False)
    assert named.display_name == "South roof"
    assert registry.sink_log[-1] == ("entity", record.uid)
    cleared = registry.set_name(record.uid, None)
    assert cleared.overrides == EntityOverrides(enabled=False)
    assert cleared.display_name == "AC power"


def test_set_name_of_an_unknown_entity_is_an_error(registry):
    with pytest.raises(RegistryError) as caught:
        registry.set_name("sma:nope:x", "x")
    assert caught.value.code == "unknown_entity"


def test_a_name_survives_sync_orphaning_and_restoring(registry):
    record = registry.add_entity(DEV, power("a"))
    registry.set_name(record.uid, "Own name")
    registry.sync_entities(DEV, [power("a", name="Profile name")])
    assert registry.entity(record.uid).display_name == "Own name"
    registry.sync_entities(DEV, [power("b")])
    assert registry.entity(record.uid).orphaned
    registry.sync_entities(DEV, [power("a"), power("b")])
    restored = registry.entity(record.uid)
    assert (restored.orphaned, restored.display_name) == (False, "Own name")

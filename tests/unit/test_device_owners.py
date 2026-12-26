"""Which setup a device belongs to, also while the device is silent: that is what it takes to
change or remove it at any time."""

import asyncio
from types import SimpleNamespace

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import SystemClock
from confluxius.core.registry import Registry
from confluxius.device_owners import DeviceOwners
from confluxius.storage.database import Database
from confluxius.storage.metadata import MetadataStore


class Host:
    def __init__(self, setups, running=None):
        self.setups = setups  # id -> (plugin, title)
        self.running = running or {}  # id -> uids registered in this run

    def status(self):
        return [
            SimpleNamespace(instance_id=i, plugin_id=p, title=t)
            for i, (p, t) in self.setups.items()
        ]

    def devices_of(self, instance_id):
        return tuple(self.running.get(instance_id, ()))


@pytest.fixture
def registry():
    return Registry(default_catalog())


def owners(registry, setups, running=None):
    host = Host(setups, running)
    return DeviceOwners(lambda: registry, lambda: host)


def test_the_setup_that_registered_the_device_in_this_run_counts_first(registry):
    uid = registry.add_device("tasmota", "A", name="Dose", instance="alt").uid
    found = owners(registry, {"alt": ("tasmota", ""), "neu": ("tasmota", "")}, {"neu": [uid]})
    assert found.setup_of(uid) == "neu"
    assert (found.devices_of("neu"), found.devices_of("alt")) == ((uid,), ())


def test_a_silent_device_belongs_to_the_setup_that_registered_it_last(registry):
    uid = registry.add_device("tasmota", "A", name="Dose", instance="dose").uid
    found = owners(registry, {"dose": ("tasmota", ""), "andere": ("tasmota", "Dose")})
    assert found.setup_of(uid) == "dose" and found.devices_of("dose") == (uid,)


@pytest.mark.parametrize("setups", [{}, {"dose": ("shelly", "")}])
def test_a_setup_that_is_gone_or_another_plugin_now_owns_nothing(registry, setups):
    uid = registry.add_device("tasmota", "A", name="Dose", instance="dose").uid
    assert owners(registry, setups).setup_of(uid) is None


def test_a_device_from_before_the_setup_was_stored_is_found_by_its_name(registry):
    uid = registry.add_device("tasmota", "A", name="Dose").uid
    setups = {"a": ("tasmota", "Dose"), "b": ("tasmota", "Lampe"), "c": ("shelly", "Dose")}
    assert owners(registry, setups).setup_of(uid) == "a"


def test_a_name_that_fits_twice_or_never_is_no_proof(registry):
    uid = registry.add_device("tasmota", "A", name="Dose").uid
    assert owners(registry, {"a": ("tasmota", "")}).setup_of(uid) is None
    twice = {"a": ("tasmota", "Dose"), "b": ("tasmota", "Dose")}
    assert owners(registry, twice).setup_of(uid) is None
    twin = registry.add_device("tasmota", "B", name="Dose").uid
    found = owners(registry, {"a": ("tasmota", "Dose")})
    assert (found.setup_of(uid), found.setup_of(twin)) == (None, None)
    registry.orphan_device(twin)  # a device that was removed is no candidate any more
    assert (found.setup_of(uid), found.setup_of(twin)) == ("a", None)


def test_without_plugins_nobody_owns_a_device(registry):
    uid = registry.add_device("tasmota", "A", name="Dose", instance="dose").uid
    found = DeviceOwners(lambda: registry, lambda: None)
    assert found.setup_of(uid) is None and found.devices_of("dose") == ()


def test_the_setup_and_the_removal_survive_a_restart(tmp_path):
    async def scenario():
        database = Database(tmp_path / "x.db")
        await database.open(SystemClock().utc_now())
        store = MetadataStore(database)
        registry = Registry(default_catalog(), store)
        registry.add_device("tasmota", "A", name="Dose", instance="dose")
        gone = registry.add_device("tasmota", "B", name="Alt", instance="alt")
        registry.orphan_device(gone.uid)
        devices, _ = await store.load()
        await database.close()
        return [(d.device_key, d.instance, d.removed) for d in devices]

    assert asyncio.run(scenario()) == [("A", "dose", False), ("B", "alt", True)]

"""The effective display of a device in the device API: from the host and in the JSON."""

import asyncio
import logging
from types import MappingProxyType

from test_plugin_host import Meter, candidate, instance, make_host
from web_fakes import FakeProvider, request

from confluxius.core.display import EffectiveDisplay
from confluxius.core.registry import DeviceRecord
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.plugin_api import DeviceIntegration, Discovery
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType
from confluxius.web.api import create_app

SUM = "sum:power"
POINTS = ("power_0", "power_1", "power_2", "power_3")


class Quad(DeviceIntegration):
    """A device with four measuring channels, like a four-channel Shelly."""

    async def setup(self, context):
        pass

    async def discover(self):
        return Discovery(
            device_key="SN1",
            name="Quad",
            entities=tuple(
                EntityDescription(
                    point=point,
                    name=point,
                    entity_type=EntityType.SENSOR,
                    measurement_class="power",
                    unit="W",
                )
                for point in POINTS
            ),
        )

    def display_defaults(self, entities):
        return (*(e.point for e in entities), SUM)[:5]


class Broken(Quad):
    def display_defaults(self, entities):
        raise ValueError("password=hunter2")


def _translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


def _display_of(cls, chosen=None, *, name=None, orphan=(), calls=1):
    host, clock, _bus, registry = make_host(
        [candidate(cls)], [instance("q1", cls.__name__.lower())]
    )
    seen = {}

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        (device,) = registry.devices()
        if chosen is not None:
            host.set_display("q1", MappingProxyType({"SN1": chosen}))
        if orphan:
            kept = [
                r.description
                for r in registry.entities(device.uid)
                if r.description.point not in orphan
            ]
            registry.sync_entities(device.uid, kept)
        for _ in range(calls):
            seen["display"] = host.facts.display_of(device.uid)
        seen["unknown"] = host.facts.display_of("nobody:nothing")
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())
    return seen


def test_a_device_of_four_channels_shows_the_defaults_of_its_plugin():
    seen = _display_of(Quad)
    shown = ("power_0", "power_1", "power_2", "power_3", SUM)
    assert seen["display"] == EffectiveDisplay(shown, "plugin", (*POINTS, SUM), shown)


def test_the_stored_selection_wins_in_its_order():
    seen = _display_of(Quad, ("power_2", SUM, "power_0"))
    assert seen["display"].source == "config"
    assert seen["display"].tokens == ("power_2", SUM, "power_0")
    assert seen["display"].defaults == ("power_0", "power_1", "power_2", "power_3", SUM)


def test_an_entry_the_device_no_longer_has_is_skipped():
    seen = _display_of(Quad, ("power_9", "power_1"))
    assert seen["display"].tokens == ("power_1",)
    assert seen["display"].source == "config"


def test_a_device_without_a_running_instance_has_no_display():
    assert _display_of(Quad)["unknown"] is None


def test_a_plugin_without_defaults_falls_back_to_the_basic_rule():
    seen = _display_of(Meter)
    assert seen["display"].tokens == ("power",)
    assert seen["display"].source == "plugin"


def test_a_failing_plugin_does_not_break_the_display_and_is_logged(caplog):
    with caplog.at_level(logging.WARNING):
        seen = _display_of(Broken)
    assert seen["display"].tokens == ("power_0",)  # the basic rule: the first power
    assert seen["display"].source == "plugin"
    assert "display_defaults failed: ValueError" in caplog.text
    assert "hunter2" not in caplog.text


def test_an_orphaned_entity_is_not_offered_and_not_a_default():
    seen = _display_of(Quad, orphan=("power_3",))
    shown = ("power_0", "power_1", "power_2", SUM)
    assert seen["display"] == EffectiveDisplay(shown, "plugin", shown, shown)


def test_a_choice_of_an_orphaned_point_is_skipped():
    seen = _display_of(Quad, ("power_3", "power_0"), orphan=("power_3",))
    assert seen["display"].tokens == ("power_0",)


def test_a_failing_plugin_is_logged_once_per_instance_and_type(caplog):
    with caplog.at_level(logging.WARNING):
        _display_of(Broken, calls=3)
    assert caplog.text.count("display_defaults failed") == 1


def _record():
    return DeviceRecord(uid="demo:d", integration="demo", device_key="d", name="Inverter")


def _get(provider, path):
    app = create_app(provider, _translator())
    return asyncio.run(request(app, path))


def test_the_device_json_carries_the_display():
    provider = FakeProvider(
        device_records=[_record()],
        displays={
            "demo:d": EffectiveDisplay(("power", SUM), "config", ("power", "x", SUM), ("power",))
        },
    )
    expected = {
        "points": ["power", SUM],
        "source": "config",
        "available": ["power", "x", SUM],
        "default": ["power"],
    }
    assert _get(provider, "/api/v1/devices/demo%3Ad").json()["display"] == expected
    assert _get(provider, "/api/v1/devices").json()["items"][0]["display"] == expected


def test_a_device_without_a_display_says_null_and_keeps_its_other_fields():
    provider = FakeProvider(device_records=[_record()])
    body = _get(provider, "/api/v1/devices/demo%3Ad").json()
    assert body["display"] is None
    assert body == {
        "uid": "demo:d",
        "integration": "demo",
        "device_key": "d",
        "name": "Inverter",
        "manufacturer": "",
        "model": "",
        "firmware": "",
        "instance": None,
        "orphaned": False,
        "display": None,
    }

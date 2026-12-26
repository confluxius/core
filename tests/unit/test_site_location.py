"""The site location a plugin sees (plugin API 0.17.0)."""

import asyncio
import dataclasses

from test_plugin_context import make_context
from test_plugin_host import candidate, instance, make_host

from confluxius.app import _site_location
from confluxius.plugin_api import API_VERSION, ServiceIntegration, SiteLocation
from confluxius.plugins.instances import HostSettings


def test_api_version_is_0_17_0():
    assert API_VERSION == "0.33.2"


def test_site_location_is_a_frozen_pair():
    location = SiteLocation(52.5, 13.4)
    assert (location.latitude, location.longitude) == (52.5, 13.4)
    try:
        location.latitude = 1.0
    except dataclasses.FrozenInstanceError:
        pass
    else:
        raise AssertionError("SiteLocation must be frozen")


def test_context_carries_the_location():
    ctx = make_context(location=SiteLocation(52.5, 13.4))[0]
    assert ctx.location == SiteLocation(52.5, 13.4)


def test_context_without_location_has_none():
    assert make_context()[0].location is None


class LocationProbe(ServiceIntegration):
    seen = "unset"

    async def setup(self, context):
        LocationProbe.seen = context.location


def _run_probe(settings):
    LocationProbe.seen = "unset"
    host, clock, _bus, _registry = make_host(
        [candidate(LocationProbe)], [instance("p1", "locationprobe")], settings=settings
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())
    return LocationProbe.seen


def test_host_hands_the_location_to_the_instance_context():
    assert _run_probe(HostSettings(location=SiteLocation(52.5, 13.4))) == SiteLocation(52.5, 13.4)


def test_host_without_location_gives_none():
    assert HostSettings().location is None
    assert _run_probe(HostSettings()) is None


def test_site_location_from_the_configuration():
    assert _site_location({"latitude": 52.5, "longitude": 13.4}) == SiteLocation(52.5, 13.4)
    assert _site_location({"latitude": 0.0, "longitude": 0.0}) == SiteLocation(0.0, 0.0)


def test_integer_coordinates_become_floats():
    location = _site_location({"latitude": 52, "longitude": 13})

    assert isinstance(location.latitude, float)
    assert isinstance(location.longitude, float)


def test_site_location_is_none_when_incomplete():
    assert _site_location({}) is None
    assert _site_location({"latitude": None, "longitude": None}) is None
    assert _site_location({"latitude": 52.5, "longitude": None}) is None
    assert _site_location({"latitude": None, "longitude": 13.4}) is None

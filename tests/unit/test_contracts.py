import asyncio
from decimal import Decimal

import pytest

from confluxius.plugin_api import (
    Capability,
    DeviceIntegration,
    Discovery,
    EntityDescription,
    EntityType,
    ReadGroup,
    ServiceIntegration,
    WritePoint,
)
from confluxius.plugin_api.contracts import PluginKind


def test_read_group_rejects_empty_and_duplicate_points():
    with pytest.raises(ValueError):
        ReadGroup(name="g", points=())
    with pytest.raises(ValueError):
        ReadGroup(name="g", points=("a", "a"))
    with pytest.raises(ValueError):
        ReadGroup(name="g", points=("a",), interval_seconds=0)


def test_write_point_checks_limits():
    with pytest.raises(ValueError):
        WritePoint(point="p", minimum=Decimal(5), maximum=Decimal(1))
    with pytest.raises(ValueError):
        WritePoint(point="p", minimum=Decimal("NaN"), maximum=Decimal(1))


def test_discovery_rejects_unknown_write_and_capability_points():
    entity = EntityDescription(
        point="p",
        name="entity.p",
        entity_type=EntityType.NUMBER,
        measurement_class="power",
        unit="W",
    )
    with pytest.raises(ValueError):
        Discovery(
            device_key="d",
            name="D",
            entities=(entity,),
            write_points=(WritePoint(point="q", minimum=Decimal(0), maximum=Decimal(1)),),
        )
    with pytest.raises(ValueError):
        Discovery(
            device_key="d",
            name="D",
            entities=(entity,),
            capabilities=(Capability(key="k", point="q"),),
        )
    # helper points (no entity) may be part of a read group: value and scale are read together
    Discovery(
        device_key="d",
        name="D",
        entities=(entity,),
        read_groups=(ReadGroup(name="g", points=("p", "scale")),),
    )


def test_plugin_defaults():
    class Minimal(ServiceIntegration):
        async def setup(self, context): ...

    plugin = Minimal()

    async def scenario():
        task = asyncio.create_task(plugin.run())
        await asyncio.sleep(0.05)
        assert not task.done()  # run waits until cancelled
        task.cancel()
        await plugin.stop()
        assert await plugin.options("x", {}) == ()
        assert await plugin.check("x", {}) == ()

    asyncio.run(scenario())
    assert Minimal.kind is PluginKind.SERVICE


def test_device_integration_requires_discover():
    class NoDiscover(DeviceIntegration):
        async def setup(self, context): ...

    with pytest.raises(TypeError):
        NoDiscover()


def test_api_version_and_exports():
    import confluxius.plugin_api as api

    assert api.API_VERSION == "0.29.0"
    for name in (
        "Plugin",
        "DeviceIntegration",
        "Discovery",
        "ReadGroup",
        "WritePoint",
        "Capability",
        "PluginContext",
        "PluginKind",
        "PluginError",
        "StateView",
        "firmware_numbers",
        "compare_firmware",
        "firmware_in_range",
    ):
        assert name in api.__all__


@pytest.mark.parametrize(
    ("minimum", "maximum"), [(Decimal(5), Decimal(1)), (Decimal("NaN"), None), (1.5, None)]
)
def test_capability_limits_are_checked(minimum, maximum):
    with pytest.raises(ValueError):
        Capability(key="k", point="p", minimum=minimum, maximum=maximum)


def test_the_minimum_interval_of_a_write_point_is_limited_to_a_day():
    WritePoint(point="p", minimum=Decimal(0), maximum=Decimal(1), min_interval_seconds=86_400)
    for seconds in (86_400.5, 1e9):
        with pytest.raises(ValueError):
            WritePoint(
                point="p", minimum=Decimal(0), maximum=Decimal(1), min_interval_seconds=seconds
            )

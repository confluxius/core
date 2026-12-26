import asyncio
from types import SimpleNamespace

from test_readplan import ex_profile  # noqa: F401 - fixture

from confluxius.plugin_api import (
    MODBUS_TCP,
    RTU_OVER_TCP,
    Discovery,
    Field,
    ProfileDevice,
    TcpMode,
    discovery_from_profile,
    interval_field,
)


class Slow(ProfileDevice):
    settings_schema = Field(
        kind="object", fields={"interval_seconds": interval_field(minimum=15, default=30)}
    )


def set_up(plugin_class, profile=None, variant=None, **settings):
    plugin = plugin_class()
    context = SimpleNamespace(
        instance_id="roof", profile=profile, variant=variant, settings=settings
    )
    asyncio.run(plugin.setup(context))
    return plugin


def test_the_device_comes_from_the_profile_and_is_named_by_the_instance(
    ex_profile,  # noqa: F811
):
    variant = ex_profile.variants["modbus"]
    plugin = set_up(ProfileDevice, ex_profile, variant, interval_seconds=7)

    assert asyncio.run(plugin.discover()) == discovery_from_profile(
        ex_profile, variant, device_key="roof", interval_seconds=7.0
    )


def test_without_profile_or_variant_nothing_is_read(ex_profile):  # noqa: F811
    nothing = Discovery(device_key="roof", name="roof")

    assert asyncio.run(set_up(ProfileDevice).discover()) == nothing
    assert asyncio.run(set_up(ProfileDevice, ex_profile).discover()) == nothing


def test_the_interval_falls_back_to_the_default_of_the_own_schema():
    assert set_up(ProfileDevice).interval_seconds == 10.0
    assert set_up(Slow).interval_seconds == 30.0
    assert set_up(Slow, interval_seconds=20).interval_seconds == 20.0


def test_the_interval_field_keeps_its_limits_and_names_the_texts():
    field = interval_field(minimum=5, maximum=3600, default=15)

    assert (field.kind, field.minimum, field.maximum, field.default) == ("number", 5, 3600, 15)
    assert field.label_key == "settings.interval_seconds.label"
    assert field.help_key == "settings.interval_seconds.help"


def test_the_usual_modbus_modes_over_the_network():
    assert MODBUS_TCP == TcpMode("modbus_tcp", "modbus_tcp", False, "mode.modbus_tcp", 502)
    assert RTU_OVER_TCP == TcpMode("rtu_over_tcp", "modbus_rtu", True, "mode.rtu_over_tcp", 502)

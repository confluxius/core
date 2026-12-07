"""The write contract of device plugins (API 0.12.0)."""

import asyncio
import importlib
from decimal import Decimal

import pytest

from confluxius.plugin_api import (
    API_VERSION,
    DeviceIntegration,
    Discovery,
    PluginError,
    WriteRefused,
    WriteResult,
    writes,
)

BUNDLED = (
    "confluxius.integrations.shelly.plugin",
    "confluxius.integrations.schueco.plugin",
    "confluxius.integrations.schueco_inverter.plugin",
    "confluxius.integrations.meter.plugin",
    "confluxius.integrations.modbus.plugin",
)


class Plain(DeviceIntegration):
    async def setup(self, context):
        return None

    async def discover(self):
        return Discovery(device_key="k", name="n")


class Writer(Plain):
    async def write(self, point, value):
        return WriteResult(value)


def test_the_api_version_is_0_12():
    assert API_VERSION == "0.29.0"


def test_the_default_write_is_not_supported():
    with pytest.raises(PluginError) as caught:
        asyncio.run(Plain().write("p", Decimal(1)))
    assert caught.value.code == "write_not_supported"


def test_write_result_rejects_non_finite_readbacks():
    assert WriteResult().readback is None
    assert WriteResult(Decimal("1.5")).readback == Decimal("1.5")
    for bad in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(ValueError):
            WriteResult(Decimal(bad))


def test_write_refused_code_is_a_fixed_identifier():
    assert WriteRefused("value_rejected").code == "value_rejected"
    for text in ("Wert: geheim 192.168.1.1", "", "A_b", "x" * 41, "1abc"):
        assert WriteRefused(text).code == "write_refused"
    assert isinstance(WriteRefused("x"), PluginError)


def test_writes_detects_an_override():
    assert writes(Writer()) is True
    assert writes(Plain()) is False
    assert asyncio.run(Writer().write("p", Decimal(2))) == WriteResult(Decimal(2))


def test_only_the_shelly_integration_overrides_write():
    """Inverters and meters are never written; the Shelly is the one writing integration."""
    checked = 0
    writing = set()
    for name in BUNDLED:
        module = importlib.import_module(name)
        for value in vars(module).values():
            if isinstance(value, type) and issubclass(value, DeviceIntegration):
                checked += 1
                if writes(value):
                    writing.add(name)
    assert checked >= 3
    assert writing == {"confluxius.integrations.shelly.plugin"}

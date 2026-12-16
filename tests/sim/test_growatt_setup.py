"""The wizard sets up a Growatt inverter: the real service, the real probe and the real transport
against a simulated inverter, in both ways over the network. A DTC of another family is a warning."""

import asyncio
import functools

import pytest
from test_growatt_min_xh import inverter as min_xh
from test_growatt_mod_x import inverter as mod_x
from test_growatt_mod_xh import inverter as mod_xh
from test_growatt_reading import CountingSlave, inverter
from test_growatt_spa import inverter as spa_device
from test_growatt_spf import inverter as spf_device
from test_growatt_sph_mix import inverter as hybrid
from test_growatt_tl3_x import inverter as three_phase
from test_reading_end_to_end import free_port

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import SystemClock
from confluxius.core.netguard import check_target
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.platform import GenericPlatform
from confluxius.plugins.compat import Environment
from confluxius.plugins.discovery import BUILTIN_ROOT, check_plugins, find_plugins, load_plugins
from confluxius.setup_service import SetupService
from confluxius.simulator.tcp import serve_tcp


def service_of(tmp_path):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    candidates = find_plugins([BUILTIN_ROOT])
    check_plugins(candidates, Environment.current())
    load_plugins(candidates, translator, default_catalog(), allow_unverified=True)
    (tmp_path / "config").mkdir()

    async def ports():
        return []

    return SetupService(
        candidates=lambda: candidates,
        ports=ports,
        settings=lambda: {
            "language": "de",
            "location": {"timezone": "Europe/Berlin"},
            "plugins": {"search_paths": []},
        },
        clock=SystemClock(),
        platform=GenericPlatform(tmp_path / "config", tmp_path / "data"),
        translator=translator,
        netcheck=functools.partial(check_target, allow_loopback=True),
    )


def draft(port, mode, profile="mic_min_tl_x"):
    return {
        "plugin": "growatt",
        "resource": {"kind": "tcp", "host": "127.0.0.1", "port": port, "mode": mode},
        "settings": {},
        "profile": profile,
        "variant": "modbus",
        "address": 1,
    }


async def against(service, port, mode, *, rtu, dtc=5200, profile="mic_min_tl_x"):
    devices = {
        "tl3_x": three_phase,
        "sph_mix": hybrid,
        "min_tl_xh": min_xh,
        "mod_tl3_xh": mod_xh,
        "mod_tl3_x": mod_x,
        "spa": spa_device,
        "spf": spf_device,
    }
    inputs, holding = devices.get(profile, inverter)(dtc)
    server = await serve_tcp(
        [CountingSlave(1, inputs=inputs, holding=holding)], "127.0.0.1", port, rtu=rtu
    )
    try:
        return await service.test(draft(port, mode, profile))
    finally:
        server.close()
        await server.wait_closed()


def test_the_wizard_offers_both_ways_over_the_network(tmp_path):
    plugin = next(p for p in service_of(tmp_path).plugins("de") if p["id"] == "growatt")
    attachment = plugin["setup"]["attachment"]
    assert attachment["kinds"] == ["serial", "tcp"]
    assert [mode["key"] for mode in attachment["tcp_modes"]] == ["modbus_tcp", "rtu_over_tcp"]
    assert plugin["setup"]["steps"] == ["profile", "connection", "address", "test", "name"]
    assert [profile["key"] for profile in plugin["profiles"]] == [
        "legacy_v305",
        "mic_min_tl_x",
        "min_tl_xh",
        "mod_tl3_x",
        "mod_tl3_xh",
        "spa",
        "spf",
        "sph_mix",
        "tl3_x",
    ]
    verification = {profile["key"]: profile["verification"] for profile in plugin["profiles"]}
    assert verification.pop("mic_min_tl_x") == "field_tested"  # compared at a device
    assert verification.pop("legacy_v305") == "field_tested"  # compared at two devices
    assert set(verification.values()) == {"unverified"}


@pytest.mark.parametrize("mode,rtu", [("modbus_tcp", False), ("rtu_over_tcp", True)])
def test_the_wizard_reads_the_inverter_in_both_modes(tmp_path, mode, rtu):
    answer = asyncio.run(against(service_of(tmp_path), free_port(), mode, rtu=rtu))
    assert answer["ok"] is True
    values = {row["point"]: row["value"] for row in answer["entities"]}
    assert values["ac_power"] in ("3214", "3214.0")
    assert "profile_check" not in answer  # field-tested: the wizard asks no comparison
    assert answer["identity"]["model"] == "5200"


@pytest.mark.parametrize("dtc,warns", [(5200, False), (5201, False), (5400, True)])
def test_a_dtc_of_another_family_is_a_warning_not_a_refusal(tmp_path, dtc, warns):
    answer = asyncio.run(
        against(service_of(tmp_path), free_port(), "modbus_tcp", rtu=False, dtc=dtc)
    )
    assert answer["ok"] is True  # it still reads
    assert ("model_mismatch" in answer["identity"]["checks"]) is warns


@pytest.mark.parametrize(
    "profile,dtc",
    [
        ("tl3_x", 5200),
        ("tl3_x", 5400),
        ("mic_min_tl_x", 5001),
        ("sph_mix", 5001),
        ("min_tl_xh", 5200),
        ("min_tl_xh", 5400),
        ("spa", 3501),
        ("spf", 3501),
        ("sph_mix", 3401),
        ("sph_mix", 3701),
        ("mod_tl3_xh", 5100),
        ("mod_tl3_x", 5400),
        ("mod_tl3_xh", 5002),
        ("mic_min_tl_x", 5100),
        ("tl3_x", 3501),
    ],
)
def test_the_wrong_class_is_a_warning_and_still_reads(tmp_path, profile, dtc):
    answer = asyncio.run(
        against(
            service_of(tmp_path), free_port(), "modbus_tcp", rtu=False, dtc=dtc, profile=profile
        )
    )
    assert answer["ok"] is True
    assert "model_mismatch" in answer["identity"]["checks"]


def test_the_three_phase_class_reads_a_three_phase_inverter(tmp_path):
    answer = asyncio.run(
        against(
            service_of(tmp_path), free_port(), "modbus_tcp", rtu=False, dtc=5001, profile="tl3_x"
        )
    )
    assert answer["ok"] is True
    assert answer["identity"]["checks"] == []
    values = {row["point"]: row["value"] for row in answer["entities"]}
    assert values["ac_voltage_l2"] in ("230.1",)

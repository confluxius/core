"""The wizard sets up an Eastron meter: the real service, the real probe and the real transport
against a simulated meter, in both ways over the network."""

import asyncio
from decimal import Decimal

import pytest
from test_eastron_reading import EastronSlave, meter
from test_growatt_setup import service_of
from test_reading_end_to_end import free_port

from confluxius.simulator.tcp import serve_tcp


def test_the_wizard_offers_the_five_models(tmp_path):
    plugin = next(p for p in service_of(tmp_path).plugins("de") if p["id"] == "eastron")
    attachment = plugin["setup"]["attachment"]
    assert attachment["kinds"] == ["serial", "tcp"]
    assert [mode["key"] for mode in attachment["tcp_modes"]] == ["modbus_tcp", "rtu_over_tcp"]
    assert plugin["setup"]["steps"] == ["profile", "connection", "address", "test", "name"]
    profiles = plugin["profiles"]
    assert [p["key"] for p in profiles] == ["sdm120", "sdm220", "sdm230", "sdm320c", "sdm630"]
    assert [p["verification"] for p in profiles] == ["unverified"] * 4 + ["field_tested"]
    assert [p["group"] for p in profiles] == ["Einphasig"] * 4 + ["Dreiphasig"]
    assert all(p["hint"] for p in profiles)


async def against(service, mode="modbus_tcp", *, profile="sdm120", device=None, meter_code=32):
    """The wizard's test of `profile` against a meter of the model `device` (default: the same)."""
    port = free_port()
    inputs, holding = meter(device or profile, meter_code)
    server = await serve_tcp(
        [EastronSlave(1, inputs=inputs, holding=holding)],
        "127.0.0.1",
        port,
        rtu=mode == "rtu_over_tcp",
    )
    try:
        return await service.test(
            {
                "plugin": "eastron",
                "resource": {"kind": "tcp", "host": "127.0.0.1", "port": port, "mode": mode},
                "settings": {},
                "profile": profile,
                "variant": "modbus",
                "address": 1,
            }
        )
    finally:
        server.close()
        await server.wait_closed()


def values_of(answer):
    return {row["point"]: row["value"] for row in answer["entities"]}


@pytest.mark.parametrize("mode", ["modbus_tcp", "rtu_over_tcp"])
def test_the_wizard_reads_the_meter_in_both_modes(tmp_path, mode):
    answer = asyncio.run(against(service_of(tmp_path), mode))
    link = answer["link"]
    adapter = "modbus_tcp" if mode == "modbus_tcp" else "modbus_rtu"
    assert (link["adapter"], link["address"]) == (adapter, "1") and "host" not in link
    assert answer["ok"] is True
    assert answer["profile_check"]["required"] is True
    assert answer["identity"]["model"] == "32"
    assert answer["identity"]["checks"] == []
    assert Decimal(values_of(answer)["voltage"]) == Decimal("230.5")
    # no role is offered: only the person knows where the meter sits
    assert not any(row["role_default"] or row["role_suggested"] for row in answer["entities"])


def test_another_meter_code_is_a_warning(tmp_path):
    answer = asyncio.run(against(service_of(tmp_path), meter_code=0x70))
    assert answer["ok"] is True
    assert "model_mismatch" in answer["identity"]["checks"]


@pytest.mark.parametrize("profile", ["sdm220", "sdm230"])
def test_a_profile_without_identification_can_be_confirmed(tmp_path, profile):
    service = service_of(tmp_path)
    answer = asyncio.run(against(service, profile=profile))
    assert answer["ok"] is True
    assert answer["profile_check"]["problem"] is None
    # what the wizard sends when the test told no identity
    identity = answer["identity"] or {}
    record = service.confirm_profile(
        "eastron",
        profile,
        "modbus",
        ["voltage"],
        identity.get("model") or "",
        identity.get("firmware") or "",
    )
    assert record["profile"] == profile
    assert (record["model"], record["firmware"]) == ("", "")


def test_the_wrong_model_still_reads_what_is_there(tmp_path):
    """The SDM630 profile against a single-phase meter: the registers it lacks stay empty."""
    answer = asyncio.run(against(service_of(tmp_path), profile="sdm630", device="sdm120"))
    assert answer["ok"] is True
    values = values_of(answer)
    assert Decimal(values["voltage_l1"]) == Decimal("230.5")
    assert values.get("voltage_l1_l2") is None

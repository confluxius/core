"""The wizard's test step with the real plugin `sma_energy_meter` on a memory multicast link:
a typed serial with no packet, with packets, and with packets of another meter only."""

# ruff: noqa: F401, F811 - the imported fixture is meant to be named like that

import asyncio
import json
import sys
from pathlib import Path

import pytest
from probe_driver import drive
from test_setup_service import SETTINGS, loaded

import confluxius.app as app_module
from confluxius import platform_connections
from confluxius.core.clock import FakeClock
from confluxius.platform.generic import GenericPlatform
from confluxius.probe import probe_instance
from confluxius.setup_service import SetupService
from confluxius.transports.memory import MemoryDatagramTransport

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/confluxius/integrations"))
sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[2] / "src/confluxius/integrations/sma_energy_meter/tests"),
)
from packets import build_packet

MINE = 1900000001
OTHER = 1900000002
VALUES = {(1, 4): 32050, (2, 4): 0, (1, 8): 36_000_000 * 5, (14, 4): 50_010, (32, 4): 230_100}


def run_test_step(loaded, tmp_path, monkeypatch, serials):
    """The answer of `SetupService.test` for a typed MINE; `serials` are the meters whose
    packets arrive every second."""
    candidates, translator = loaded
    clock = FakeClock()
    link = MemoryDatagramTransport(clock, keys=frozenset({"multicast:239.12.255.254:9522:"}))
    monkeypatch.setattr(
        platform_connections, "create_transports", lambda entry, clock_, resolver: [link]
    )
    (tmp_path / "config").mkdir(exist_ok=True)

    async def ports():
        return []

    async def prober(platform, config_file, instance, *, clock, probe_seconds, **extra):
        return await probe_instance(
            platform, config_file, instance, clock=clock, probe_seconds=probe_seconds, **extra
        )

    service = SetupService(
        candidates=lambda: candidates,
        ports=ports,
        settings=lambda: SETTINGS,
        clock=clock,
        platform=GenericPlatform(tmp_path / "config", tmp_path / "data"),
        translator=translator,
        prober=prober,
    )
    draft = {
        "plugin": "sma_energy_meter",
        "resource": {"kind": "multicast"},
        "settings": {},
        "address": str(MINE),
    }

    async def scenario():
        task = asyncio.create_task(service.test(draft, "de"))

        async def send():
            for serial in serials:
                link.push(build_packet(serial, VALUES))

        return await drive(task, clock, step=1.0, each=send)

    return asyncio.run(scenario())


def test_no_packet_for_a_typed_serial_fails_without_a_profile_check(loaded, tmp_path, monkeypatch):
    answer = run_test_step(loaded, tmp_path, monkeypatch, [])
    assert answer["ok"] is False and answer["state"] == "failed"
    assert answer["problem"] and "hint_texts" not in answer
    assert answer["entities"] == [] and answer["items"] == []
    assert "profile_check" not in answer and "raw_values" not in answer


def test_packets_of_another_meter_only_fail_the_same_way(loaded, tmp_path, monkeypatch):
    answer = run_test_step(loaded, tmp_path, monkeypatch, [OTHER])
    assert answer["ok"] is False and answer["entities"] == []
    assert "profile_check" not in answer


def test_packets_of_the_serial_give_named_rows_with_roles(loaded, tmp_path, monkeypatch):
    answer = run_test_step(loaded, tmp_path, monkeypatch, [MINE, OTHER])
    assert answer["ok"] is True and answer["problem"] is None
    rows = {row["point"]: row for row in answer["entities"]}
    assert set(rows) == {"import_power", "export_power", "import_energy", "frequency", "l1_voltage"}
    assert rows["import_power"]["name_text"] == "Bezug Leistung"
    assert rows["import_power"]["role_suggested"] == "grid_import"
    assert "profile_check" not in answer
    assert str(MINE) not in str(answer["device"])
    (hint,) = answer["hint_texts"]
    assert hint.startswith("Liefert auch ein SMA-Wechselrichter") and "nur an einem" in hint


def test_the_profile_is_field_tested_and_the_hint_does_not_call_it_unverified(
    loaded, tmp_path, monkeypatch
):
    from confluxius.integrations.sma_energy_meter.catalog import build_profile
    from confluxius.plugin_api import Verification

    assert build_profile(["import_power"]).verification is Verification.FIELD_TESTED
    answer = run_test_step(loaded, tmp_path, monkeypatch, [MINE])
    assert not any("ungeprüft" in text for text in answer["hint_texts"])


def test_the_catalog_names_the_emeter_10(loaded):
    locales = Path(__file__).parents[2] / "src/confluxius/integrations/sma_energy_meter/locales"
    for language in ("de", "en"):
        assert (
            "EMETER-10"
            in json.loads((locales / f"{language}.json").read_text("utf-8"))["description"]
        )

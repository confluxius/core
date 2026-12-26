"""The probe of a meter instance waits for the first telegram and stores nothing (D23)."""

import asyncio
import dataclasses
from pathlib import Path

import pytest
from probe_driver import drive

import confluxius.app as app_module
from confluxius import platform_connections
from confluxius.core.clock import FakeClock
from confluxius.platform import GenericPlatform
from confluxius.probe import probe_instance
from confluxius.transports.memory import MemoryTransport

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "meter"
START = bytes.fromhex("1b1b1b1b01010101")


def first_frame(name):
    return START + (FIXTURES / name).read_bytes().split(START)[1]


CONFIG = (
    "resources:\n"
    "  - {id: ir, kind: serial_stream, device: COM9}\n"
    "integrations:\n"
    "  - {id: m1, plugin: meter, connection: {resource: ir}}\n"
)


def run_probe(tmp_path, monkeypatch, frame, *, seconds=10.0, break_open=False):
    """Probe `m1` on a memory link; the meter end repeats `frame` every second of fake time."""
    config = tmp_path / "confluxius.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    clock = FakeClock()
    ours, meter = MemoryTransport.pair(clock, keys=frozenset({"serial:COM9"}))
    if break_open:
        ours.break_link()
    monkeypatch.setattr(
        platform_connections, "create_transports", lambda entry, clock, resolver: [ours]
    )
    platform = GenericPlatform(tmp_path, tmp_path / "data")

    async def scenario():
        task = asyncio.create_task(
            probe_instance(platform, config, "m1", clock=clock, probe_seconds=seconds)
        )

        async def send():
            if frame:
                await meter.write(frame)

        return await drive(task, clock, each=send, pause=0)

    return asyncio.run(scenario()), ours


def test_probe_meter_reports_values_and_properties(tmp_path, monkeypatch):
    (code, body), ours = run_probe(tmp_path, monkeypatch, first_frame("sml_full.bin"))
    assert code == 0
    assert body["instance"] == "m1"
    (item,) = body["items"]
    assert item["error"] is None and item["points"]
    assert body["device"]["format"] == "sml"
    assert body["device"]["known"]
    assert ours.closed >= 1
    assert not (tmp_path / "data").exists() or list((tmp_path / "data").iterdir()) == []


def test_probe_meter_coarse_hint(tmp_path, monkeypatch):
    (code, body), _ = run_probe(tmp_path, monkeypatch, first_frame("sml_basic.bin"))
    assert code == 0
    assert body["device"]["coarse_counters"] is True
    assert body["device"]["hints"] == ["meter.hint.coarse_counters"]


def test_probe_meter_no_telegram_exit_2(tmp_path, monkeypatch):
    (code, body), _ = run_probe(tmp_path, monkeypatch, b"", seconds=3.0)
    assert code == 2
    assert body["items"] == []


def test_probe_meter_resource_unavailable_exit_2(tmp_path, monkeypatch):
    (code, body), _ = run_probe(tmp_path, monkeypatch, b"", break_open=True)
    assert code == 2
    assert body["items"] == []


def test_probe_meter_broken_resource_is_logged_as_resource_unavailable(
    tmp_path, monkeypatch, caplog
):
    caplog.set_level("ERROR")
    (code, _), _ = run_probe(tmp_path, monkeypatch, b"", break_open=True)
    assert code == 2
    logged = caplog.text
    assert "resource_unavailable" in logged
    assert "did not start" not in logged


def test_probe_meter_resource_fails_after_start(tmp_path, monkeypatch, caplog):
    """The resource is open when the plugin runs and fails before the probe looks at it."""
    caplog.set_level("ERROR")
    original = app_module.App.start_probe

    async def start_probe(self, result, series_dir=None):
        await original(self, result, series_dir)
        info = self.resources.info

        def failing():
            return [dataclasses.replace(i, status="failed") for i in info()]

        monkeypatch.setattr(self.resources, "info", failing)

    monkeypatch.setattr(app_module.App, "start_probe", start_probe)
    (code, body), _ = run_probe(tmp_path, monkeypatch, b"")
    assert code == 2 and body["items"] == []
    assert "resource_unavailable" in caplog.text


def test_stop_probe_cleans_up_when_stopping_plugins_fails(tmp_path, monkeypatch):
    config = tmp_path / "confluxius.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    clock = FakeClock()
    ours, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:COM9"}))
    monkeypatch.setattr(
        platform_connections, "create_transports", lambda entry, clock, resolver: [ours]
    )

    async def scenario():
        app = app_module.App(
            GenericPlatform(tmp_path, tmp_path / "data"), config_file=config, clock=clock
        )
        await app.start_probe(app.read_config())
        runner = app._probe_resources

        async def boom(deadline):
            raise RuntimeError

        monkeypatch.setattr(app, "_stop_plugins", boom)
        with pytest.raises(RuntimeError):
            await app.stop_probe()
        assert runner.done() and app._probe_resources is None
        assert ours.closed >= 1

    asyncio.run(scenario())


def test_probe_seconds_must_be_a_finite_positive_number(capsys):
    from confluxius.__main__ import main

    for bad in ("0", "-1", "nan", "inf", "x"):
        with pytest.raises(SystemExit) as raised:
            main(["--probe", "m1", "--probe-seconds", bad])
        assert raised.value.code == 2
    capsys.readouterr()

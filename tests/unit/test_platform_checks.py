"""The repeated checks and the metrics file, without a running platform."""

import asyncio
import json
import logging
import os
import threading
from types import SimpleNamespace

from confluxius import runtime_metrics
from confluxius.core.clock import FakeClock
from confluxius.platform_checks import SELECTION_CHECK_SECONDS, PlatformChecks


class Rounds:
    """A clock that ends the endless loop after some rounds."""

    def __init__(self, rounds, between=lambda: None):
        self.rounds, self.between, self.slept = rounds, between, []

    async def sleep(self, seconds):
        self.slept.append(seconds)
        if len(self.slept) > self.rounds:
            raise asyncio.CancelledError
        self.between()


def run(coroutine):
    async def body():
        await asyncio.gather(coroutine, return_exceptions=True)

    asyncio.run(body())


def test_a_mistyped_device_is_named_once_even_if_the_selection_changes(caplog):
    selection = {"new_devices": True, "devices": {"typo": "all", "here": "all"}}
    entries = {
        "out": {"plugin": "export", "export_selection": selection},
        "meter": {"plugin": "device", "export_selection": selection},
    }

    def change():
        selection["new_devices"] = not selection["new_devices"]

    clock = Rounds(3, change)
    registry = SimpleNamespace(devices=lambda: [SimpleNamespace(uid="here")])
    checks = PlatformChecks(
        clock,
        registry=lambda: registry,
        plugins=lambda: None,
        entries=lambda: entries,
        is_export=lambda plugin: plugin == "export",
    )
    run(checks.export_selections())

    (message,) = [r.getMessage() for r in caplog.records]
    assert "export_selection of out names typo" in message and "(not sent)" in message
    assert clock.slept == [SELECTION_CHECK_SECONDS] * 4


def test_the_metrics_file_recovers_and_says_so_once(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    target = tmp_path / "metrics.json"
    target.mkdir()  # nothing can replace a directory
    seen = []

    def between():
        seen.append(target.is_file())
        if len(seen) == 2:
            target.rmdir()

    run(runtime_metrics.write_metrics(Rounds(4, between), target, lambda: {"n": len(seen)}))

    assert seen == [False, False, True, True] and json.loads(target.read_text()) == {"n": 4}
    lines = [r.getMessage() for r in caplog.records if "metrics file" in r.getMessage()]
    assert [line.split()[0] for line in lines] == ["cannot", "metrics"]


def test_what_does_not_run_has_no_figures():
    assert runtime_metrics.runtime_metrics(None, None, None) == {}


def test_a_slow_disk_does_not_hold_up_the_event_loop(tmp_path, monkeypatch):
    """An SD card that is busy makes a small write wait, for seconds at times."""
    entered, released = threading.Event(), threading.Event()
    replace = os.replace

    def slow(source, target):
        entered.set()
        assert released.wait(10)
        replace(source, target)

    monkeypatch.setattr(runtime_metrics.os, "replace", slow)
    target = tmp_path / "metrics.json"

    async def scenario():
        writing = asyncio.ensure_future(
            runtime_metrics.write_metrics(FakeClock(), target, lambda: {"n": 1})
        )
        try:
            async with asyncio.timeout(5):
                while not entered.is_set():
                    await asyncio.sleep(0.01)
            # the write hangs, and yet this runs
            assert not target.exists()
        finally:
            released.set()
        async with asyncio.timeout(5):
            while not target.exists():
                await asyncio.sleep(0.01)
        writing.cancel()
        await asyncio.gather(writing, return_exceptions=True)

    asyncio.run(scenario())
    assert json.loads(target.read_text(encoding="utf-8")) == {"n": 1}


def test_the_figures_are_read_in_the_event_loop(tmp_path):
    """What they are read from belongs to the event loop; only the writing leaves it."""
    seen = []

    def read():
        seen.append(threading.current_thread())
        return {}

    run(runtime_metrics.write_metrics(Rounds(2), tmp_path / "metrics.json", read))
    assert set(seen) == {threading.main_thread()}

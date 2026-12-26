"""The repeated checks and the metrics file, without a running platform."""

import asyncio
import json
import logging
from types import SimpleNamespace

from confluxius import runtime_metrics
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

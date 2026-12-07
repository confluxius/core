import asyncio
import dataclasses
import logging

import pytest
from test_scheduler import EXAMPLE, FakeReader, make_job, serve, stop

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.scheduler import LastRun
from confluxius.plugin_api import CommunicationError
from confluxius.plugin_api.vocabulary import Quality
from confluxius.plugins.profiles import load_profile
from confluxius.web.provider import GroupDiagnostics
from confluxius.web.serialize import diagnostics_json


@pytest.fixture
def profile():
    loaded, problems = load_profile(EXAMPLE, default_catalog(), allow_unverified=False)
    assert problems == []
    return loaded


async def three_runs(profile, error, offline_expected, *, runs=3):
    clock = FakeClock()
    reader = FakeReader(clock, fail=CommunicationError(error) if error else None)
    published = []
    job = dataclasses.replace(
        make_job(profile, clock, reader, published), offline_expected=offline_expected
    )
    scheduler, task = serve(clock, job)
    await clock.advance(10 * (runs - 1) + 1)
    stats = scheduler.stats("dev")["main"]
    await stop(task)
    return scheduler, stats, published, reader


def test_timeout_in_window_is_not_an_error(profile, caplog):
    caplog.set_level(logging.WARNING)
    _, stats, published, _ = asyncio.run(three_runs(profile, "response_timeout", lambda: True))
    assert (stats.errors, stats.expected_offline_failures) == (0, 3)
    assert "failed" not in caplog.text
    assert [p[3] for p in published] == [Quality.UNAVAILABLE]


def test_device_blocked_in_window_is_not_an_error(profile, caplog):
    caplog.set_level(logging.WARNING)
    _, stats, published, _ = asyncio.run(three_runs(profile, "device_blocked", lambda: True))
    assert (stats.errors, stats.expected_offline_failures) == (0, 3)
    assert "failed" not in caplog.text
    assert [p[3] for p in published] == [Quality.UNAVAILABLE]


def test_frame_error_in_window_is_an_error(profile):
    _, stats, _, _ = asyncio.run(three_runs(profile, "frame_error", lambda: True))
    assert (stats.errors, stats.expected_offline_failures) == (3, 0)


def test_without_rule_timeouts_count(profile):
    _, stats, _, _ = asyncio.run(three_runs(profile, "response_timeout", None))
    assert (stats.errors, stats.expected_offline_failures) == (3, 0)


def test_rule_saying_no_counts_as_before(profile):
    _, stats, _, _ = asyncio.run(three_runs(profile, "response_timeout", lambda: False))
    assert (stats.errors, stats.expected_offline_failures) == (3, 0)


def test_raising_rule_does_not_stop_the_job(profile):
    def rule():
        raise ZeroDivisionError

    _, stats, _, reader = asyncio.run(three_runs(profile, "response_timeout", rule, runs=4))
    assert stats.errors == 4
    assert len(reader.starts) == 4


def test_diagnostics_show_counter(profile):
    _, stats, _, _ = asyncio.run(three_runs(profile, "response_timeout", lambda: True))
    run = LastRun("main", FakeClock().utc_now(), 0.1, "response_timeout", {})
    shown = diagnostics_json(GroupDiagnostics(run, stats))["stats"]
    assert shown["expected_offline_failures"] == 3
    assert shown["errors"] == 0

"""The daily update check: version comparison, what counts as a notice, and failures that
leave the status alone."""

import asyncio
import logging

import pytest

from confluxius.core.clock import FakeClock
from confluxius.update_check import (
    FIRST_DELAY_SECONDS,
    INTERVAL_SECONDS,
    UpdateChecker,
    is_newer,
    parse_version,
)

RELEASE = {
    "tag_name": "v0.2.0",
    "html_url": "https://github.com/confluxius/core/releases/tag/v0.2.0",
    "prerelease": False,
    "draft": False,
}


class Fetch:
    def __init__(self, answer=None, error=None):
        self.answer = RELEASE if answer is None else answer
        self.error = error
        self.calls = []

    async def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        if self.error:
            raise self.error
        return self.answer


def checker(fetch, enabled=True, current="0.1.0"):
    return UpdateChecker(FakeClock(), current, "confluxius/core", enabled, fetch)


def test_parse_version_reads_tags():
    assert parse_version("v0.10.0") == (0, 10, 0)
    assert parse_version("0.2") == (0, 2)
    assert parse_version("latest") is None
    assert parse_version("v1.2.3-rc1") is None


def test_is_newer_compares_numbers_not_text():
    assert is_newer("0.10.0", "0.9.0")
    assert not is_newer("v0.2.0", "0.2.0")
    assert not is_newer("0.2", "0.2.0")
    assert not is_newer("junk", "0.2.0")
    assert not is_newer("0.3.0", "junk")


def test_check_reports_a_newer_release():
    fetch = Fetch()
    update = checker(fetch)
    asyncio.run(update.check())
    status = update.status()
    assert status["newer"] is True and status["latest"] == "0.2.0"
    assert status["url"] == RELEASE["html_url"] and status["current"] == "0.1.0"
    assert status["enabled"] is True and status["checked_at"] is not None
    url, headers = fetch.calls[0]
    assert url == "https://api.github.com/repos/confluxius/core/releases/latest"
    assert headers == {"Accept": "application/vnd.github+json", "User-Agent": "confluxius/0.1.0"}


def test_same_release_is_no_notice():
    update = checker(Fetch(), current="0.2.0")
    asyncio.run(update.check())
    assert update.status()["newer"] is False and update.status()["latest"] == "0.2.0"


@pytest.mark.parametrize(
    "answer",
    [
        RELEASE | {"prerelease": True},
        RELEASE | {"draft": True},
        RELEASE | {"tag_name": "nightly"},
        RELEASE | {"tag_name": 7},
        RELEASE | {"tag_name": "v9.9.9-rc1"},
        ["not", "an", "object"],
    ],
)
def test_prerelease_draft_and_odd_tags_give_no_notice(answer, caplog):
    update = checker(Fetch(answer))
    with caplog.at_level(logging.INFO, logger="confluxius.update_check"):
        asyncio.run(update.check())
    assert "no usable release" in caplog.text
    status = update.status()
    assert status["newer"] is False and status["latest"] is None and status["url"] is None


def test_an_unsafe_url_is_dropped():
    update = checker(Fetch(RELEASE | {"html_url": "javascript:alert(1)"}))
    asyncio.run(update.check())
    assert update.status()["newer"] is True and update.status()["url"] is None


@pytest.mark.parametrize("error", [OSError("down"), TimeoutError(), ValueError("big")])
def test_network_error_keeps_the_old_status_and_does_not_raise(error):
    update = checker(Fetch(error=error))
    asyncio.run(update.check())
    status = update.status()
    assert status["newer"] is False and status["checked_at"] is None


def test_a_failed_check_keeps_the_last_good_answer():
    fetch = Fetch()
    update = checker(fetch)
    asyncio.run(update.check())
    fetch.error = OSError("down")
    asyncio.run(update.check())
    assert update.status()["newer"] is True


def test_disabled_checker_never_fetches():
    fetch = Fetch()
    update = checker(fetch, enabled=False)

    async def go():
        await update.check()
        await update.run()

    asyncio.run(go())
    assert fetch.calls == [] and update.status()["enabled"] is False


def test_run_waits_a_minute_then_asks_daily():
    async def go():
        clock = FakeClock()
        fetch = Fetch()
        update = UpdateChecker(clock, "0.1.0", "confluxius/core", True, fetch)
        task = asyncio.create_task(update.run())
        await clock.advance(FIRST_DELAY_SECONDS - 1)
        assert fetch.calls == []
        await clock.advance(1)
        assert len(fetch.calls) == 1
        await clock.advance(INTERVAL_SECONDS)
        assert len(fetch.calls) == 2
        task.cancel()

    asyncio.run(go())


@pytest.mark.parametrize("error", [OSError("down"), TimeoutError(), ValueError("big")])
def test_run_asks_again_an_hour_after_a_failure_then_daily(error):
    async def go():
        clock = FakeClock()
        fetch = Fetch(error=error)
        update = UpdateChecker(clock, "0.1.0", "confluxius/core", True, fetch)
        task = asyncio.create_task(update.run())
        await clock.advance(FIRST_DELAY_SECONDS)
        await clock.advance(3599)
        assert len(fetch.calls) == 1
        await clock.advance(1)
        assert len(fetch.calls) == 2  # still down: another hour, not a day
        fetch.error = None
        await clock.advance(3600)
        assert len(fetch.calls) == 3 and update.status()["latest"] == "0.2.0"
        await clock.advance(INTERVAL_SECONDS - 1)
        assert len(fetch.calls) == 3
        await clock.advance(1)
        assert len(fetch.calls) == 4
        task.cancel()

    asyncio.run(go())


def test_an_answer_without_a_usable_release_is_not_asked_for_again_before_a_day():
    async def go():
        clock = FakeClock()
        fetch = Fetch(RELEASE | {"draft": True})
        update = UpdateChecker(clock, "0.1.0", "confluxius/core", True, fetch)
        task = asyncio.create_task(update.run())
        await clock.advance(FIRST_DELAY_SECONDS)
        await clock.advance(3600)
        assert len(fetch.calls) == 1
        task.cancel()

    asyncio.run(go())


def _load(tmp_path, text):
    from confluxius.config import CORE_CROSS_CHECKS, load_config

    path = tmp_path / "confluxius.yaml"
    path.write_text(text, encoding="utf-8")
    return load_config(path, cross_checks=CORE_CROSS_CHECKS)


def test_updates_section_defaults_and_validates(tmp_path):
    result = _load(tmp_path, "")
    assert result.config["updates"] == {"check": True, "repository": "confluxius/core"}
    assert not result.issues
    ok = _load(tmp_path, "updates: {check: false, repository: someone/my-fork}\n")
    assert ok.config["updates"]["check"] is False and not ok.issues
    for bad in ("nowhere", "a/b/c", "a/../b?x"):
        assert _load(tmp_path, f"updates: {{repository: '{bad}'}}\n").issues

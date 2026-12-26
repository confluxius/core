"""The status API of the platform as one piece: where it listens, its login, start and stop."""

import asyncio
import logging

import pytest
from test_app import RecordingPlatform

from confluxius.config import default_settings
from confluxius.core.bus import EventBus
from confluxius.core.clock import SystemClock
from confluxius.platform_web import PlatformWeb, web_stop_budget


def build(tmp_path, *, wanted=True, **section):
    platform = RecordingPlatform(tmp_path)
    platform.data_dir.mkdir()
    settings = default_settings()
    settings["web"].update(section)
    return PlatformWeb(
        platform,
        SystemClock(),
        EventBus(),
        platform.config_dir / "anlage.yaml",
        lambda: settings,
        wanted=wanted,
    )


def never(_listening):
    raise AssertionError("not asked for")


def test_the_stop_budget_has_a_floor_a_cap_and_stays_below_half_the_window():
    assert [web_stop_budget(w) for w in (1, 5, 10, 30)] == [0.5, 0.5, 1.0, 2.0]


@pytest.mark.parametrize("off", [{"wanted": False}, {"enabled": False}])
def test_switched_off_it_opens_no_login_and_starts_nothing(tmp_path, off):
    async def scenario():
        web = build(tmp_path, **off)
        await web.open_auth(None, log_code=False)
        assert (web.start(never), web.auth, web.server) == (None, None, None)
        await web.stop()
        await web.close_auth(None)

    asyncio.run(scenario())


def test_the_application_is_built_for_the_place_it_will_listen_at(tmp_path):
    asked = []

    def make(listening):
        asked.append(listening)
        raise OSError("secret path")

    async def scenario():
        web = build(tmp_path, host="0.0.0.0", port=20999, setup_from_network=False)
        await web.open_auth(None, log_code=False)
        web.start(make)
        await web.close_auth(None)
        return web

    web = asyncio.run(scenario())
    (listening,) = asked
    assert (listening.host, listening.network, listening.setup_mode) == ("127.0.0.1", False, False)
    assert web.binding["binding_fallback"] is True


def test_an_application_that_cannot_be_built_only_costs_the_status_api(tmp_path, caplog):
    def make(_listening):
        raise OSError("secret path")

    web = build(tmp_path)
    with caplog.at_level(logging.ERROR):
        assert web.start(make) is None
    assert [r.getMessage() for r in caplog.records] == ["cannot set up the status API: OSError"]
    assert web.server is None


def test_a_server_that_does_not_stop_is_cancelled_after_its_budget(tmp_path, caplog, monkeypatch):
    class Hanging:
        def __init__(self, asgi, **options):
            self.asked = False

        async def run(self):
            await asyncio.Event().wait()

        def request_exit(self):
            self.asked = True

    monkeypatch.setattr("confluxius.web.server.WebServer", Hanging)
    monkeypatch.setattr("confluxius.platform_web.web_stop_budget", lambda window: 0.1)

    async def scenario():
        web = build(tmp_path)
        group = web.start(lambda listening: object())
        await asyncio.sleep(0)
        await web.stop()
        assert web.server.asked
        await asyncio.wait_for(group.wait(), 1)

    with caplog.at_level(logging.ERROR):
        asyncio.run(scenario())
    assert "web server did not stop within 0.1 s" in caplog.text

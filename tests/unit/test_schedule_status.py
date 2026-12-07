import asyncio
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

import pytest

from confluxius.core.clock import FakeClock
from confluxius.core.loadcheck import GroupLoad, LoadMonitor, ResourceInfo
from confluxius.core.schedule import (
    At,
    EntityIs,
    Every,
    Schedule,
    SunEvent,
    SunUp,
    Window,
    parse_schedules,
)
from confluxius.core.scheduler import LastRun, Scheduler
from confluxius.core.timewatch import TimeWatch
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.status import AppStatus
from confluxius.web.provider import GroupDiagnostics
from confluxius.web.serialize import diagnostics_json, health_json, schedule_json, time_json
from tests.unit.test_scheduler import FakeReader
from tests.unit.test_scheduler_night_mode import (
    NIGHT,
    night_job,
    profile,  # noqa: F401 - fixture
)
from tests.unit.test_scheduler_schedules import local, serve, sets, stop
from tests.unit.test_status import make_app


def core_translator():
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    return translator


SCHEDULES = [
    Schedule(Every(3600.0), (SunUp(True),)),
    Schedule(At((time(6, 0), time(18, 30)), catch_up=True)),
    Schedule(SunEvent("sunset", -30.0, time(17, 0))),
    Schedule(SunEvent("sunrise")),
    Schedule(Every(10.0), (SunUp(False, 15.0, -20.0), Window(time(8, 0), time(10, 0)))),
    Schedule(Every(60.0), (EntityIs("a:b:c", "is", "on"),)),
    Schedule(Every(60.0), (EntityIs("a:b:c", "is", True),)),
    Schedule(Every(60.0), (EntityIs("a:b:c", "above", Decimal("12.5")),)),
    Schedule(Every(60.0), (EntityIs("a:b:c", "below", Decimal(3)),)),
    Schedule(Every(60.0), (EntityIs("a:b:c", "in", (Decimal(1), "x")),)),
]


@pytest.mark.parametrize("schedule", SCHEDULES, ids=range(len(SCHEDULES)))
def test_schedule_json_round_trips(schedule):
    shown = schedule_json(schedule)
    parsed, issues = parse_schedules([shown], ())
    assert issues == []
    assert parsed == {schedule}


def test_schedule_json_is_the_configuration_form():
    assert schedule_json(SCHEDULES[0]) == {"every": 3600, "when": [{"sun": "up"}]}


def test_diagnostics_show_next_run_and_schedules(profile):  # noqa: F811
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 23, 0))
        reader = FakeReader(clock)
        scheduler, task = serve(clock, night_job(profile, reader, sets({"every": 10}), NIGHT))
        await clock.advance(1)
        stats = scheduler.stats("dev")["main"]
        run = scheduler.last_runs("dev")[0]
        await stop(task)
        return stats, diagnostics_json(GroupDiagnostics(run, stats))

    stats, body = asyncio.run(scenario())
    block = body["schedule"]
    assert block["next_run"] == time_json(stats.next_run)
    # asleep at night: the run used the night form of the schedule
    assert block["active_schedule"] == {"every": 300, "when": [{"sun": "down"}]}
    assert block["night"] == "awake"  # the reader answered at night
    assert block["schedules"] == [{"every": 10}]
    assert body["stats"]["condition_skipped"] == 0
    assert body["stats"]["rate_per_minute"] is None


def test_health_shows_time_state_and_load(tmp_path):
    app = make_app(tmp_path)
    clock = FakeClock(datetime(2026, 11, 20, 12, 0, tzinfo=UTC))
    app.time_watch = TimeWatch(clock, grace_seconds=300, synced=lambda: False)
    clock.set_utc(clock.utc_now() + timedelta(hours=1))
    app.time_watch.check()
    app.load_monitor = LoadMonitor(lambda resource: ResourceInfo("serial", 9600))
    app.load_monitor.update([GroupLoad("bus", f"d{n}", "main", 1.0, 0.5) for n in range(2)])
    translator = core_translator()
    body = health_json(AppStatus(app).health(), translator)
    assert body["time"] == {
        "state": "waiting",
        "last_jump": {"at": "2026-11-20T13:00:00Z", "seconds": 3600.0},
    }
    assert body["load"] == {
        "bus": {
            "utilization": 1.0,
            "findings": [{"code": "bus_overbooked", "group": None, "value": 1.0}],
        }
    }


def test_health_without_watch_and_monitor(tmp_path):
    body = health_json(AppStatus(make_app(tmp_path)).health(), core_translator())
    assert body["time"] is None
    assert body["load"] == {}


def test_push_rate_counts_last_ten_minutes():
    async def scenario():
        clock = FakeClock()
        scheduler = Scheduler(clock)

        def push():
            run = LastRun("telegram", clock.utc_now(), 0.0, None, {})
            scheduler.record_push("dev", "meter:m1", run)

        def rate():
            return scheduler.stats_for_device("meter:m1")["telegram"].rate_per_minute

        for _ in range(30):  # 30 telegrams in 5 minutes
            push()
            await clock.advance(10)
        assert rate() == pytest.approx(30 / 6)  # minutes 0 to 5 begun so far
        await clock.advance(250)  # in the tenth minute: the ring is full
        assert rate() == pytest.approx(3.0)
        await clock.advance(11 * 60)
        assert rate() == 0.0

    asyncio.run(scenario())

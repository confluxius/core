"""The aWATTar plugin: the fetch plan, the device and the values of "now"."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from test_awattar import HOUR, NOW, FakeContext, document, item, response

from confluxius.core.catalog import default_catalog
from confluxius.integrations.awattar.plugin import Awattar, next_fetch_wait
from confluxius.plugin_api import EntityType, PluginKind, check_setup

POINTS = ("price_now", "price_next", "price_min", "price_max")
BASE = int(datetime(2026, 11, 24, 13, 0, tzinfo=UTC).timestamp()) * 1000  # = the first hour


class PlanContext(FakeContext):
    """The fake context with a clock that moves, a device and states."""

    def __init__(self, settings=None, answers=(), now=NOW, sleeps=1):
        super().__init__(settings, answers, now=now)
        self.sleeps = sleeps
        self.slept = []
        self.devices = []
        self.states = []  # (point, value, measured_at)
        self.request_times = []

    def transaction(self, priority):
        self.request_times.append(self.now)
        return super().transaction(priority)

    async def sleep(self, seconds):
        self.slept.append(seconds)
        if len(self.slept) >= self.sleeps:
            raise asyncio.CancelledError  # the test has seen enough
        self.now += timedelta(seconds=seconds)
        self.mono += seconds

    def register_device(self, discovery):
        self.devices.append(discovery)
        return "uid"

    def publish(self, device_key, point, value, *, measured_at=None, quality=None):
        assert device_key == "prices"
        self.states.append((point, value, measured_at))
        return True


def run_loop(settings=None, answers=(), sleeps=1, now=NOW):
    context = PlanContext(settings, answers or [response(document())], now=now, sleeps=sleeps)
    plugin = Awattar()

    async def main():
        await plugin.setup(context)
        await plugin.run()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main())
    return context, plugin


def shown(context, point):
    return [(v, t) for p, v, t in context.states if p == point]


def prices(*values, first=0):
    """A list of one hour each from `BASE + first` hours, in Eur/MWh."""
    return {"data": [item(first + i, v) for i, v in enumerate(values)]}


# --- the pure plan --------------------------------------------------------------------------


def plan(now, *, interval=21600.0, failed=False, complete=False, tries=0, retry_after=None):
    return next_fetch_wait(
        now_utc=now,
        interval=interval,
        failed=failed,
        complete=complete,
        retries_today=tries,
        retry_after=retry_after,
    )


def at(month, day, hour, minute=0):
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def test_a_failure_waits_a_quarter_of_an_hour_at_least_five_minutes():
    assert plan(NOW, failed=True) == (900.0, False)
    assert plan(NOW, failed=True, interval=3600.0) == (900.0, False)


def test_rate_limited_waits_at_least_as_long_as_retry_after():
    assert plan(NOW, failed=True, retry_after=1200.0) == (1200.0, False)
    assert plan(NOW, failed=True, retry_after=120.0) == (900.0, False)


def test_outside_the_window_the_normal_interval_counts():
    assert plan(at(11, 24, 17, 0)) == (21600.0, False)  # 18:00 local in winter
    assert plan(at(11, 24, 17, 0), complete=True) == (21600.0, False)


def test_before_the_window_the_next_fetch_is_not_later_than_its_start():
    assert plan(at(11, 24, 8, 0)) == (14400.0, False)  # 09:00 local winter; window at 13:00
    assert plan(at(11, 24, 8, 0), interval=1800.0) == (1800.0, False)
    assert plan(at(7, 1, 8, 0)) == (10800.0, False)  # summer: 10:00 local, 13:00 is 11:00 UTC


@pytest.mark.parametrize(
    "now",
    [
        at(11, 24, 12, 30),  # winter, 13:30 local
        at(11, 24, 14, 59),  # 15:59 local
        at(7, 1, 11, 0),  # summer, 13:00 local
        at(7, 1, 13, 59),  # 15:59 local
        at(3, 29, 11, 30),  # the day of the change to summer time: 13:30 CEST
        at(10, 25, 12, 30),  # the day of the change to winter time: 13:30 CET
    ],
)
def test_in_the_window_an_incomplete_answer_is_asked_again_in_half_an_hour(now):
    assert plan(now) == (1800.0, True)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (at(11, 24, 15, 0), 21600.0),  # 16:00 local winter: the window is over
        (at(7, 1, 14, 0), 21600.0),  # 16:00 local summer
        (at(7, 1, 10, 59), 60.0),  # 12:59 local summer: one minute to the window
        (at(10, 25, 15, 0), 21600.0),  # 16:00 CET on the day of the change
    ],
)
def test_outside_the_window_in_both_zones_nothing_is_asked_early(now, expected):
    assert plan(now) == (expected, False)


def test_a_complete_answer_ends_the_extra_tries():
    assert plan(at(11, 24, 13, 30), complete=True) == (21600.0, False)


def test_six_tries_a_day_at_most():
    assert plan(at(11, 24, 13, 30), tries=5) == (1800.0, True)
    assert plan(at(11, 24, 13, 30), tries=6) == (21600.0, False)


def test_a_failure_in_the_window_is_no_extra_try():
    assert plan(at(11, 24, 13, 30), failed=True) == (900.0, False)


# --- the device -----------------------------------------------------------------------------


def test_setup_registers_the_device_with_four_sensors_and_publishes_nothing():
    context = PlanContext(answers=[response(document())])

    asyncio.run(Awattar().setup(context))

    (device,) = context.devices
    assert (device.device_key, device.name) == ("prices", "Strompreis")
    assert (device.manufacturer, device.model) == ("aWATTar", "Marketdata v1")
    assert device.push_interval_seconds == 3600 + 600
    assert [e.point for e in device.entities] == list(POINTS)
    assert {e.entity_type for e in device.entities} == {EntityType.SENSOR}
    assert [e.name for e in device.entities] == [f"awattar.point.{p}" for p in POINTS]
    assert {e.unit for e in device.entities} == {"ct/kWh"}
    assert context.states == []


def test_the_core_catalog_accepts_the_entities():
    context = PlanContext(answers=[response(document())])
    asyncio.run(Awattar().setup(context))

    for entity in context.devices[0].entities:
        default_catalog().check(entity)  # unit ct/kWh of the class "price"


def test_the_device_is_there_when_the_first_fetch_is_refused():
    context, plugin = run_loop(answers=[response({}, 500)])

    assert len(context.devices) == 1 and context.states == []
    assert plugin.counters()["errors"] == 1


def test_display_defaults_show_now_and_next():
    plugin = Awattar()
    context = PlanContext(answers=[response(document())])
    asyncio.run(plugin.setup(context))

    entities = context.devices[0].entities
    assert plugin.display_defaults(entities) == ("price_now", "price_next")
    assert plugin.display_defaults([e for e in entities if e.point == "price_now"]) == (
        "price_now",
    )
    assert plugin.display_defaults([]) == ()


def test_the_declaration_passes_the_testkit():
    assert check_setup(Awattar.wizard, Awattar.form, PluginKind.SERVICE) == []


# --- the values of now ----------------------------------------------------------------------


def test_after_a_fetch_the_values_are_now_next_lowest_and_highest():
    body = prices(100, 50, -20, 80)  # 13:00 100, 14:00 50, 15:00 -20, 16:00 80 Eur/MWh
    context, _plugin = run_loop({"surcharge_ct": -1}, [response(body)])

    assert {p: v for p, v, _t in context.states} == {
        "price_now": Decimal(9),  # 100 / 10 - 1
        "price_next": Decimal(4),
        "price_min": Decimal(-3),  # -20 / 10 - 1: the negative price stays negative
        "price_max": Decimal(9),
    }
    assert {t for _p, _v, t in context.states} == {NOW}
    assert all(isinstance(v, Decimal) for _p, v, _t in context.states)


def test_the_full_hour_moves_now_on_without_a_new_request():
    context, _plugin = run_loop({"horizon_hours": 3}, [response(prices(20, 50, 100))], sleeps=3)

    assert context.slept[:2] == [2400.0, 3600.0]  # 14:00, then 15:00; interval is 6 h
    assert [v for v, _t in shown(context, "price_now")] == [2, 5, 10]
    assert [v for v, _t in shown(context, "price_next")] == [5, 10]  # nothing after the last hour
    assert [v for v, _t in shown(context, "price_min")] == [2, 5, 10]  # only coming hours count
    assert [v for v, _t in shown(context, "price_max")] == [10, 10, 10]
    assert len(context.requests) == 1


def test_a_missing_running_hour_is_not_published_as_now():
    body = {"data": [item(1, 50), item(2, 20)]}  # 13:00 is missing
    context, _plugin = run_loop({}, [response(body)])

    points = {p for p, _v, _t in context.states}
    assert "price_now" not in points
    assert points == {"price_next", "price_min", "price_max"}


def test_the_stale_cut_off_is_exactly_two_intervals_after_the_last_good_fetch():
    context = PlanContext({"interval_hours": 1}, [response(document())])
    plugin = Awattar()

    async def main():
        await plugin.setup(context)
        assert not await plugin._round()
        context.now = NOW + timedelta(hours=2) - timedelta(seconds=1)
        context.mono += 7200 - 1
        plugin._publish_now()
        before = len(context.states)
        context.now = NOW + timedelta(hours=2)
        context.mono += 1
        plugin._publish_now()
        return before, len(context.states)

    before, after = asyncio.run(main())
    assert before == 4  # one second before it still publishes
    assert after == before  # at 2 x interval sharp it does not


def test_the_wall_clock_going_backwards_does_not_extend_the_validity():
    context = PlanContext({"interval_hours": 1}, [response(document())])
    plugin = Awattar()

    async def main():
        await plugin.setup(context)
        await plugin._round()
        context.now = NOW - timedelta(days=1)  # the clock of a Pi without RTC jumps back
        context.mono += 7300  # but 2 x interval have passed
        before = len(context.states)
        plugin._publish_now()
        return before, len(context.states)

    before, after = asyncio.run(main())
    assert after == before


def test_nothing_is_published_before_the_first_good_fetch():
    context = PlanContext(answers=[response(document())])
    plugin = Awattar()

    async def main():
        await plugin.setup(context)
        plugin._publish_now()

    asyncio.run(main())
    assert context.states == []


# --- the loop -------------------------------------------------------------------------------


def test_after_a_failure_the_next_try_comes_in_a_quarter_of_an_hour_or_at_the_full_hour():
    context, _plugin = run_loop(answers=[response({}, 500)])

    assert context.slept == [900.0]  # 13:20 -> the retry at 13:35

    context, _plugin = run_loop(answers=[response({}, 500)], now=at(11, 24, 13, 50))
    assert context.slept == [600.0]  # 14:00 is nearer than 14:05


def test_a_rate_limit_delays_the_next_request_by_retry_after():
    answers = [response({}, 429, [("retry-after", "2400")]), response(document())]
    context, plugin = run_loop(answers=answers, sleeps=2)

    assert len(context.requests) == 2
    gap = context.request_times[1] - context.request_times[0]
    assert gap == timedelta(seconds=2400)
    assert plugin.counters()["errors"] == 1


def test_the_extra_tries_in_the_window_stop_when_the_prices_are_complete():
    now = at(11, 24, 12, 0)  # 13:00 local
    stamp = int(now.timestamp()) * 1000
    # 24 hours from 12:00 UTC cover the end asked for (12:00 UTC + 24 h) and the next day
    full = {
        "data": [
            {
                "start_timestamp": stamp + i * HOUR,
                "end_timestamp": stamp + (i + 1) * HOUR,
                "marketprice": 100,
                "unit": "Eur/MWh",
            }
            for i in range(24)
        ]
    }
    context, _plugin = run_loop({}, [response(full)], sleeps=5, now=now)

    assert len(context.requests) == 1  # complete: no half-hour retries


def test_an_incomplete_answer_in_the_window_is_asked_again_every_half_hour_but_six_times():
    now = at(11, 24, 12, 0)
    context, _plugin = run_loop({}, [response(prices(100))], sleeps=40, now=now)

    asked = context.request_times
    assert asked[1] - asked[0] == timedelta(minutes=30)
    in_window = [t for t in asked if t < at(11, 24, 15, 1)]
    assert len(in_window) == 7  # the first one plus six tries


@pytest.mark.parametrize("start", [at(11, 24, 0, 5), at(7, 1, 0, 5), at(3, 28, 0, 5)])
def test_a_week_of_incomplete_answers_stays_within_twelve_requests_a_day(start):
    context, _plugin = run_loop({}, [response(prices(100))], sleeps=400, now=start)

    per_day: dict = {}
    for moment in context.request_times:
        day = moment.astimezone(__import__("zoneinfo").ZoneInfo("Europe/Berlin")).date()
        per_day[day] = per_day.get(day, 0) + 1
    complete_days = list(per_day.values())[1:-1]  # the first and last day are partial
    assert len(complete_days) >= 5
    assert max(complete_days) <= 12

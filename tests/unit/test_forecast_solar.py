"""The Forecast.Solar plugin against fakes of the context and the HTTP connection."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

import confluxius.integrations.forecast_solar as package
from confluxius.integrations.forecast_solar.plugin import (
    DEVICE_KEY,
    POINTS,
    ForecastSolar,
    Plane,
    estimate_path,
    failure_pause,
    next_round_wait,
    retry_at_pause,
)
from confluxius.plugin_api import (
    CommunicationError,
    PluginError,
    PluginKind,
    SeriesResult,
    SiteLocation,
    check_setup,
)
from confluxius.plugin_api.http import HttpResponse
from confluxius.plugin_api.schema import validate

NOW = datetime(2026, 12, 16, 8, 30, tzinfo=UTC)  # 09:30 in Berlin
SECRET = "k3y-that-must-not-leak"
SITE = SiteLocation(52.0, 12.0)
PLANE1 = {"plane1_declination": 37, "plane1_azimuth": 180, "plane1_kwp": 5.67}


def texts(lang):
    path = Path(package.__file__).parent / "locales" / f"{lang}.json"
    return json.loads(path.read_text("utf-8"))


def estimate_body(periods=None, days=None, place="Zerbst"):
    periods = periods or {"2026-12-16 09:00:00": 88, "2026-12-16 10:00:00": 314}
    if days is None:
        days = {}
        for key, value in periods.items():
            days[key[:10]] = days.get(key[:10], 0) + value
    return {
        "result": {"watt_hours_period": periods, "watt_hours_day": days},
        "message": {
            "code": 0,
            "type": "success",
            "info": {
                "place": place,
                "timezone": "Europe/Berlin",
                "time": "2026-12-16T09:30:00+01:00",
            },
            "ratelimit": {"period": 3600, "limit": 12, "remaining": 10},
        },
    }


def response(body=None, status=200, headers=()):
    body = estimate_body() if body is None else body
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return HttpResponse(status, "x", tuple(headers), raw)


class FakeHttp:
    def __init__(self, owner):
        self.owner = owner

    async def get(self, path, *, query=None, headers=()):
        self.owner.requests.append(path)
        answer = self.owner.answers.pop(0) if len(self.owner.answers) > 1 else self.owner.answers[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer


class FakeTransaction:
    def __init__(self, owner):
        self.owner = owner

    async def __aenter__(self):
        return FakeHttp(self.owner)

    async def __aexit__(self, *exc):
        return None


class FakeContext:
    def __init__(self, settings=None, answers=(), now=NOW, location=SITE, sleeps=1):
        raw = {**PLANE1, **(settings or {})}
        values, issues = validate(ForecastSolar.settings_schema, raw)
        assert issues == []
        self.settings = values
        self.answers = list(answers) or [response()]
        self.requests = []
        self.published = []
        self.slept = []
        self.now = now
        self.mono = 1000.0
        self.location = location
        self.log = logging.getLogger("test.forecast_solar")
        self.sleeps = sleeps  # the sleep that ends the run; earlier ones move the clock
        self.devices = []
        self.states = []  # (point, value, measured_at)

    def connection(self):
        return self

    def transaction(self, priority):
        return FakeTransaction(self)

    def utc_now(self):
        return self.now

    def monotonic(self):
        return self.mono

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
        assert device_key == DEVICE_KEY
        self.states.append((point, value, measured_at))
        return True

    async def publish_series(self, name, points, *, resolution, unit=""):
        self.published.append((name, list(points), resolution, unit))
        return SeriesResult(f"fs/{name}", 1, True)


def started(context):
    plugin = ForecastSolar()
    asyncio.run(plugin.setup(context))
    return plugin


# --- settings, planes, place -----------------------------------------------------------------


def test_one_plane_without_key():
    plugin = started(FakeContext())

    assert plugin.planes == (Plane(37, 0, Decimal("5.67")),)
    assert plugin.paths == ("/estimate/52/12/37/0/5.67",)


def test_estimate_path_without_and_with_key():
    plane = Plane(30, -90, Decimal(4))

    assert estimate_path(Decimal("52.5"), Decimal("13.4"), plane, "") == (
        "/estimate/52.5/13.4/30/-90/4"
    )
    assert estimate_path(Decimal("52.5"), Decimal("13.4"), plane, "K") == (
        "/K/estimate/52.5/13.4/30/-90/4"
    )


def test_coordinates_are_written_without_exponent():
    plane = Plane(0, 0, Decimal("0.50"))

    assert estimate_path(Decimal("0.00001"), Decimal("-0.00002"), plane, "") == (
        "/estimate/0.00001/-0.00002/0/0/0.5"
    )


def test_the_key_comes_from_the_secret_setting():
    plugin = started(FakeContext({"api_key": SECRET}))

    assert plugin.paths == (f"/{SECRET}/estimate/52/12/37/0/5.67",)


def test_four_planes_in_order():
    settings = {
        "plane2": True,
        "plane2_declination": 10,
        "plane2_azimuth": 90,
        "plane2_kwp": 2,
        "plane3": True,
        "plane3_declination": 20,
        "plane3_azimuth": 270,
        "plane3_kwp": 3,
        "plane4": True,
        "plane4_declination": 90,
        "plane4_azimuth": 0,
        "plane4_kwp": 1.5,
    }
    plugin = started(FakeContext(settings))

    assert plugin.planes == (
        Plane(37, 0, Decimal("5.67")),
        Plane(10, -90, Decimal(2)),
        Plane(20, 90, Decimal(3)),
        Plane(90, -180, Decimal("1.5")),
    )


def test_a_plane_behind_an_unticked_one_is_hidden():
    schema = ForecastSolar.settings_schema
    raw = {**PLANE1, "plane2": False, "plane3": True}

    _values, issues = validate(schema, raw)

    assert [i.path for i in issues] == [("plane3",)]  # not applicable while plane 2 is off


def test_a_ticked_plane_needs_its_power():
    _values, issues = validate(ForecastSolar.settings_schema, {**PLANE1, "plane2": True})

    assert ("plane2_kwp",) in [i.path for i in issues]


@pytest.mark.parametrize("kwp", [0, -1])
def test_a_plane_without_power_is_refused(kwp):
    _values, issues = validate(ForecastSolar.settings_schema, {**PLANE1, "plane1_kwp": kwp})

    assert [i.path for i in issues] == [("plane1_kwp",)]


@pytest.mark.parametrize(("name", "value"), [("plane1_declination", 91), ("plane1_azimuth", 360)])
def test_angles_out_of_range_are_refused(name, value):
    _values, issues = validate(ForecastSolar.settings_schema, {**PLANE1, name: value})

    assert [i.path for i in issues] == [(name,)]


def test_own_coordinates_beat_the_site():
    plugin = started(FakeContext({"latitude": 48.1, "longitude": 11.6}))

    assert plugin.paths == ("/estimate/48.1/11.6/37/0/5.67",)


@pytest.mark.parametrize(
    ("settings", "location"),
    [({"latitude": 48.1}, SITE), ({}, None)],
)
def test_without_a_whole_place_setup_fails(settings, location):
    with pytest.raises(PluginError) as caught:
        started(FakeContext(settings, location=location))

    assert caught.value.code == "location_required"


# --- device, wizard, texts -------------------------------------------------------------------


def test_the_device_has_the_four_points_and_shows_power_now():
    context = FakeContext()
    plugin = started(context)

    (device,) = context.devices
    assert device.device_key == DEVICE_KEY == "forecast"
    assert device.manufacturer == "Forecast.Solar"
    # a service has no model: the list showed "Forecast.Solar estimate"
    assert device.model == ""
    assert tuple(e.point for e in device.entities) == POINTS
    assert [e.unit for e in device.entities] == ["W", "kWh", "kWh", "kWh"]
    assert plugin.display_defaults(device.entities) == ("power_now",)
    assert plugin.display_defaults([]) == ()


def test_the_wizard_asks_no_connection_and_uses_https():
    wizard = ForecastSolar.wizard

    assert check_setup(wizard, ForecastSolar.form, PluginKind.SERVICE) == []
    (preset,) = wizard.attachment.presets
    assert (preset.host, preset.port, preset.tls) == ("api.forecast.solar", 443, True)
    assert wizard.steps == ("form:main", "test", "name")
    assert set(ForecastSolar.form.steps[0].fields) == set(ForecastSolar.settings_schema.fields)


def test_every_text_exists_in_both_languages():
    keys = {"name", "description", "form.main.title", "preset.forecast_solar"}
    for name, field in ForecastSolar.settings_schema.fields.items():
        keys |= {field.label_key, field.help_key} - {""}
        assert field.label_key, name
    keys |= {f"forecast_solar.point.{p}" for p in POINTS}
    for lang in ("de", "en"):
        missing = {k for k in keys if not texts(lang).get(k)}
        assert missing == set(), lang


def test_the_texts_name_forecast_solar_as_asked():
    for lang in ("de", "en"):
        text = texts(lang)["description"]
        assert "Forecast.Solar" in text and "https://forecast.solar/" in text
        assert "The restful API for solar production forecast data" in text


def test_the_azimuth_help_names_the_compass():
    assert all(d in texts("de")["settings.azimuth.help"] for d in ("Nord", "Ost", "Süd", "West"))


# --- one round (task 3) ----------------------------------------------------------------------

TWO_PLANES = {"plane2": True, "plane2_declination": 10, "plane2_azimuth": 90, "plane2_kwp": 2}


def run_round(settings=None, answers=(), rounds=1, **kwargs):
    context = FakeContext(settings, answers, **kwargs)
    plugin = ForecastSolar()

    async def main():
        await plugin.setup(context)
        return [await plugin._round() for _ in range(rounds)]

    failed = asyncio.run(main())
    return context, plugin, failed[-1]


def pause_of(plugin):
    return failure_pause(plugin._streak, plugin.interval, plugin._pause_floor)


def test_two_planes_are_asked_in_turn_and_summed():
    first = response(estimate_body({"2026-12-16 10:00:00": 300}))
    second = response(estimate_body({"2026-12-16 10:00:00": 100, "2026-12-16 11:00:00": 50}))

    context, plugin, failed = run_round(TWO_PLANES, [first, second])

    assert failed is False
    assert context.requests == ["/estimate/52/12/37/0/5.67", "/estimate/52/12/10/-90/2"]
    ((name, points, resolution, unit),) = context.published
    assert (name, resolution, unit) == ("power", timedelta(hours=1), "W")
    assert [(p.start.hour, p.value) for p in points] == [(8, Decimal(400)), (9, Decimal(50))]
    assert plugin.counters() == {"requests": 2, "published": 1, "unchanged": 0, "errors": 0}


def test_a_failing_second_plane_publishes_nothing_and_keeps_the_old_forecast():
    answers = [response(), response(), response(), response({}, 503)]

    context, plugin, failed = run_round(TWO_PLANES, answers, rounds=2)

    assert failed is True
    assert len(context.published) == 1  # only the first, whole round
    assert plugin._estimate is not None
    assert sum(plugin._estimate.hours.values()) == Decimal(2 * (88 + 314))
    assert plugin.describe()["last_error"] == "status_503"


def test_429_stops_the_round_and_waits_for_retry_at():
    retry_at = (NOW + timedelta(minutes=40)).astimezone(timezone(timedelta(hours=1)))
    limited = response({}, 429, [("x-ratelimit-retry-at", retry_at.isoformat())])

    context, plugin, failed = run_round(TWO_PLANES, [limited])

    assert failed is True
    assert len(context.requests) == 1  # plane 2 is not asked any more
    assert plugin.describe()["last_error"] == "rate_limited"
    assert pause_of(plugin) == 2400.0  # also in the first round after a start: not 300 s


def test_429_without_retry_at_reads_the_body():
    body = {"message": {"ratelimit": {"retry-at": (NOW + timedelta(minutes=20)).isoformat()}}}

    _context, plugin, _failed = run_round(answers=[response(body, 429)])

    assert pause_of(plugin) == 1200.0


@pytest.mark.parametrize(
    ("headers", "body", "seconds"),
    [
        ((), {}, 3600.0),  # nothing readable: an hour
        ((("x-ratelimit-retry-at", "bald"),), {}, 3600.0),
        ((("x-ratelimit-retry-at", (NOW - timedelta(hours=1)).isoformat()),), {}, 900.0),
        ((("x-ratelimit-retry-at", (NOW + timedelta(hours=5)).isoformat()),), {}, 7200.0),
        ((("x-ratelimit-retry-at", "2026-12-16T09:00:00"),), {}, 3600.0),  # no offset: unread
    ],
)
def test_retry_at_pause_is_bounded(headers, body, seconds):
    assert retry_at_pause(response(body, 429, headers), NOW) == seconds


@pytest.mark.parametrize(
    ("status", "code"),
    [(400, "location_invalid"), (401, "unauthorized"), (403, "unauthorized"), (500, "status_500")],
)
def test_status_codes_become_error_codes(status, code):
    _context, plugin, failed = run_round(answers=[response({}, status)])

    assert failed is True
    assert plugin.describe() == {"place": "", "last_error": code, "fetched": False}


@pytest.mark.parametrize("status", [400, 401, 403])
def test_what_waiting_does_not_mend_waits_the_full_interval(status):
    _context, plugin, _failed = run_round(answers=[response({}, status)])

    assert pause_of(plugin) == plugin.interval  # not five minutes


def test_other_failures_start_with_five_minutes_and_honour_retry_after():
    _context, plugin, _failed = run_round(answers=[response({}, 500)])
    assert pause_of(plugin) == 300.0

    _context, plugin, _failed = run_round(answers=[response({}, 503, [("retry-after", "1200")])])
    assert pause_of(plugin) == 1200.0


def test_failure_pause_doubles_up_to_the_interval():
    assert [failure_pause(n, 3600.0, None) for n in (1, 2, 3, 4)] == [300, 600, 1200, 2400]
    assert failure_pause(9, 3600.0, None) == 3600.0
    assert failure_pause(1, 3600.0, 5000.0) == 5000.0


@pytest.mark.parametrize(
    "answer",
    [response(b"not json"), response({"result": {}}), CommunicationError("response_timeout")],
)
def test_bad_answers_and_lost_connections_fail_the_round(answer):
    _context, plugin, failed = run_round(answers=[answer])

    assert failed is True
    assert plugin.describe()["last_error"] in ("invalid_response", "response_timeout")


def test_the_key_never_reaches_the_log(caplog):
    answers = [response({}, 401), response({}, 503), CommunicationError("response_timeout")]
    caplog.set_level(logging.DEBUG)

    _context, plugin, _failed = run_round({"api_key": SECRET}, answers, rounds=3)

    assert SECRET not in caplog.text
    assert SECRET not in json.dumps(plugin.describe())
    assert "forecast_solar failed: unauthorized" in caplog.text


def test_describe_reports_place_and_success():
    _context, plugin, failed = run_round()

    assert failed is False
    assert plugin.describe() == {"place": "Zerbst", "last_error": None, "fetched": True}


# --- schedule and the values of the hour (task 4) --------------------------------------------


def utc(*parts):
    return datetime(*parts, tzinfo=UTC)


def run_plugin(settings=None, answers=(), sleeps=3, jitter=0.0, **kwargs):
    context = FakeContext(settings, answers, sleeps=sleeps, **kwargs)
    plugin = ForecastSolar()

    async def main():
        await plugin.setup(context)
        plugin._jitter = lambda: jitter
        with pytest.raises(asyncio.CancelledError):
            await plugin.run()

    asyncio.run(main())
    return context, plugin


def states(context, point):
    return [(value, at) for name, value, at in context.states if name == point]


def test_next_round_never_lands_on_a_quarter_hour():
    assert next_round_wait(utc(2026, 12, 16, 9, 59, 30), 30.0, 0.0) == 90.0
    assert next_round_wait(utc(2026, 12, 16, 9, 0, 0), 3600.0, 420.0) == 4020.0
    assert next_round_wait(utc(2026, 12, 16, 9, 0, 0), 900.0, 0.0) == 960.0
    assert next_round_wait(utc(2026, 12, 16, 9, 0, 0), 3600.0, 2 * 60 + 59.0) == 3779.0


def test_the_default_jitter_stays_within_fifteen_minutes():
    plugin = started(FakeContext())

    assert all(0.0 <= plugin._jitter() <= 900.0 for _ in range(200))


def test_first_round_runs_at_once_then_interval_plus_jitter():
    context, _plugin = run_plugin(jitter=300.0)

    assert len(context.requests) == 2
    assert context.slept[:2] == [1800.0, 2100.0]  # to 09:00 (points), then to 09:35 (round)


def test_a_failed_round_uses_the_failure_pause_without_jitter():
    context, _plugin = run_plugin(answers=[response({}, 500)], sleeps=2, jitter=300.0)

    assert context.slept[0] == 300.0  # 08:35, before the next full hour


def test_points_follow_the_running_hour():
    context, _plugin = run_plugin(sleeps=1)

    assert states(context, "power_now") == [(Decimal(314), NOW)]
    assert states(context, "energy_today") == [(Decimal("0.402"), NOW)]
    assert states(context, "energy_today_remaining") == [(Decimal("0.157"), NOW)]
    assert states(context, "energy_tomorrow") == []  # the answer has no tomorrow


def test_points_are_republished_at_every_full_hour():
    context, _plugin = run_plugin(sleeps=2, jitter=300.0)

    assert [at for _value, at in states(context, "energy_today")] == [NOW, utc(2026, 12, 16, 9)]
    # 09:00-10:00 UTC has no value in the answer: a hour without sun of a covered day is 0 W
    assert states(context, "power_now") == [(Decimal(314), NOW), (Decimal(0), utc(2026, 12, 16, 9))]


def test_points_stop_after_two_intervals_without_success():
    answers = [response(), response({}, 500)]
    context, _plugin = run_plugin(answers=answers, sleeps=12)

    times = [at for _value, at in states(context, "energy_today")]
    assert times and max(times) < NOW + timedelta(hours=2)
    assert context.now >= NOW + timedelta(hours=3)  # the run went on long enough to see it


def test_after_midnight_today_is_the_new_day():
    body = estimate_body(
        {"2026-12-16 12:00:00": 402, "2026-12-17 12:00:00": 500},
    )
    context, _plugin = run_plugin(answers=[response(body)], sleeps=1, now=utc(2026, 12, 16, 23, 30))

    assert states(context, "energy_today") == [(Decimal("0.5"), utc(2026, 12, 16, 23, 30))]
    assert states(context, "energy_today_remaining") == [
        (Decimal("0.5"), utc(2026, 12, 16, 23, 30))
    ]
    assert states(context, "energy_tomorrow") == []  # no 18th: nothing, not 0


def test_429_with_only_retry_after_uses_it():
    limited = response({}, 429, [("retry-after", "1800")])

    assert retry_at_pause(limited, NOW) == 1800.0


def test_power_now_is_zero_before_sunrise():
    context, _plugin = run_plugin(sleeps=1, now=utc(2026, 12, 16, 6, 0))  # 07:00 in Berlin

    assert states(context, "power_now") == [(Decimal(0), utc(2026, 12, 16, 6, 0))]


# --- values per plane -------------------------------------------------------------------------

PLANE_POINTS = tuple(f"plane{n}_{p}" for n in (1, 2) for p in POINTS)


def test_one_plane_has_no_plane_values():
    context = FakeContext()
    started(context)

    assert tuple(e.point for e in context.devices[0].entities) == POINTS


def test_two_planes_add_four_values_each_with_a_plane_number():
    context = FakeContext(TWO_PLANES)
    plugin = started(context)

    entities = context.devices[0].entities
    assert tuple(e.point for e in entities) == POINTS + PLANE_POINTS
    first = entities[len(POINTS)]
    assert (first.name, first.name_params_map) == (
        "forecast_solar.point.plane_power_now",
        {"plane": "1"},
    )
    assert [e.unit for e in entities[len(POINTS) :]] == ["W", "kWh", "kWh", "kWh"] * 2
    assert plugin.display_defaults(entities) == ("power_now",)


def test_plane_values_are_published_beside_the_sum():
    first = response(estimate_body({"2026-12-16 10:00:00": 300}))
    second = response(estimate_body({"2026-12-16 10:00:00": 100}))

    context, _plugin = run_plugin(TWO_PLANES, [first, second], sleeps=1)

    assert states(context, "power_now") == [(Decimal(400), NOW)]
    assert states(context, "plane1_power_now") == [(Decimal(300), NOW)]
    assert states(context, "plane2_power_now") == [(Decimal(100), NOW)]
    assert states(context, "plane2_energy_today") == [(Decimal("0.1"), NOW)]
    assert states(context, "plane2_energy_tomorrow") == []


def test_plane_values_follow_the_same_rules():
    night = utc(2026, 12, 16, 6, 0)
    context, _plugin = run_plugin(TWO_PLANES, [response(), response()], sleeps=1, now=night)
    assert states(context, "plane1_power_now") == [(Decimal(0), night)]
    assert states(context, "plane2_power_now") == [(Decimal(0), night)]

    answers = [response(), response(), response({}, 500)]
    context, _plugin = run_plugin(TWO_PLANES, answers, sleeps=12)
    times = [at for _value, at in states(context, "plane2_energy_today")]
    assert times and max(times) < NOW + timedelta(hours=2)


def test_every_plane_text_exists_in_both_languages():
    for lang in ("de", "en"):
        for point in POINTS:
            text = texts(lang).get(f"forecast_solar.point.plane_{point}", "")
            assert "{plane}" in text, (lang, point)

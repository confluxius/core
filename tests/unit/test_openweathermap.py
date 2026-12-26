"""The OpenWeatherMap plugin against fakes of the context and the HTTP connection."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from confluxius.integrations.openweathermap.plugin import (
    PATH,
    BadResponse,
    OpenWeatherMap,
    failure_pause,
    parse_forecast,
)
from confluxius.plugin_api import (
    CommunicationError,
    EntityType,
    PluginError,
    SeriesResult,
    SiteLocation,
)
from confluxius.plugin_api.http import HttpResponse
from confluxius.plugin_api.schema import validate
from confluxius.plugins.instances import InstanceState

NOW = datetime(2026, 11, 23, 13, 20, tzinfo=UTC)
FIRST = int(datetime(2026, 11, 23, 12, 0, tzinfo=UTC).timestamp())  # the period running now
STEP = 10_800
SECRET = "k3y-that-must-not-leak"


def entry(index, *, temp=3.04, pop=0.25, humidity=62, clouds=11, speed=2.65, **missing):
    body = {
        "dt": FIRST + index * STEP,
        "main": {"temp": temp, "humidity": humidity},
        "clouds": {"all": clouds},
        "wind": {"speed": speed},
        "pop": pop,
    }
    for name in missing:
        body.pop(name, None)
    return body


def document(count=40, **kwargs):
    return {
        "cod": "200",
        "city": {"name": "Hochstetten-Dhaun"},
        "list": [entry(i, **kwargs) for i in range(count)],
    }


def response(body, status=200):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return HttpResponse(status, "x", (), raw)


# --- parse_forecast -------------------------------------------------------------------------


def test_points_cover_the_horizon_and_the_period_running_now():
    forecast = parse_forecast(document(), NOW, timedelta(hours=24))

    starts = [p.start for p in forecast.series["temperature"]]
    assert starts[0] == datetime(2026, 11, 23, 12, 0, tzinfo=UTC)  # 12:00-15:00 is still on
    assert starts[-1] == datetime(2026, 11, 24, 12, 0, tzinfo=UTC)  # < now + 24 h = 13:20
    assert len(starts) == 9
    assert forecast.place == "Hochstetten-Dhaun"


def test_periods_that_are_over_are_dropped():
    body = document()
    body["list"][0]["dt"] = FIRST - STEP  # 09:00-12:00, over at 13:20
    starts = [p.start for p in parse_forecast(body, NOW, timedelta(hours=6)).series["clouds"]]

    assert datetime(2026, 11, 23, 9, 0, tzinfo=UTC) not in starts


def test_values_units_and_the_conversion_of_the_probability():
    forecast = parse_forecast(document(temp=-2.5, pop=0.25, speed=6.17), NOW, timedelta(hours=3))

    first = {name: points[0].value for name, points in forecast.series.items()}
    assert first == {
        "temperature": Decimal("-2.5"),
        "humidity": Decimal(62),
        "clouds": Decimal(11),
        "wind_speed": Decimal("6.17"),
        "precipitation_probability": Decimal(25),  # 0.25 is 25 %
    }


def test_a_missing_value_only_leaves_that_series_short():
    body = document(count=3)
    del body["list"][1]["pop"]

    forecast = parse_forecast(body, NOW, timedelta(hours=24))

    assert len(forecast.series["precipitation_probability"]) == 2
    assert len(forecast.series["temperature"]) == 3


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        {"list": "x"},
        {"list": [{"dt": "soon"}]},
        {"list": [{"dt": True}]},
        {"list": [{"dt": FIRST + 1}]},  # not on the 3-hour grid
        {"list": [{"dt": 10**18}]},
        {"list": []},
        {"list": [{"dt": 0}]},  # long over: nothing usable
    ],
)
def test_documents_that_are_no_forecast_are_refused(body):
    with pytest.raises(BadResponse):
        parse_forecast(body, NOW, timedelta(hours=24))


def test_a_non_numeric_value_is_treated_as_missing():
    body = document(count=2)
    body["list"][0]["main"]["temp"] = "warm"
    body["list"][1]["main"]["temp"] = float("nan")

    forecast = parse_forecast(body, NOW, timedelta(hours=24))

    assert forecast.series["temperature"] == []
    assert len(forecast.series["clouds"]) == 2


# --- the plugin -----------------------------------------------------------------------------


class FakeHttp:
    def __init__(self, owner):
        self.owner = owner

    async def get(self, path, *, query=None, headers=()):
        self.owner.requests.append((path, dict(query or {})))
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
    def __init__(self, settings=None, answers=(), now=NOW, location=None, sleeps=1):
        raw = {"appid": SECRET, "location_id": "2950159", **(settings or {})}
        values, issues = validate(OpenWeatherMap.settings_schema, raw)
        assert issues == []
        self.settings = values
        self.answers = list(answers)
        self.requests = []
        self.published = []
        self.slept = []
        self.now = now
        self.mono = 1000.0
        self.location = location
        self.log = logging.getLogger("test.openweathermap")
        self.series_created = True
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
        assert device_key == "weather"
        self.states.append((point, value, measured_at))
        return True

    async def publish_series(self, name, points, *, resolution, unit=""):
        self.published.append((name, list(points), resolution, unit))
        return SeriesResult(f"owm/{name}", 1, self.series_created)


def run_round(settings=None, answers=(), **kwargs):
    context = FakeContext(settings, answers or [response(document())], **kwargs)
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        failed = await plugin._round()
        return plugin, failed

    plugin, failed = asyncio.run(main())
    return context, plugin, failed


def test_a_round_publishes_one_series_per_quantity_with_unit_and_resolution():
    context, plugin, failed = run_round()

    assert not failed
    assert [(n, r, u) for n, _p, r, u in context.published] == [
        ("temperature", timedelta(hours=3), "°C"),
        ("humidity", timedelta(hours=3), "%"),
        ("clouds", timedelta(hours=3), "%"),
        ("wind_speed", timedelta(hours=3), "m/s"),
        ("precipitation_probability", timedelta(hours=3), "%"),
    ]
    assert plugin.counters() == {"requests": 1, "published": 5, "unchanged": 0, "errors": 0}
    assert plugin.describe() == {
        "place": "Hochstetten-Dhaun",
        "last_error": None,
        "fetched": True,
    }


def test_the_request_uses_the_city_id_metric_units_and_the_key():
    context, _plugin, _failed = run_round()

    assert context.requests == [
        (PATH, {"units": "metric", "appid": SECRET, "id": "2950159"}),
    ]


def test_coordinates_are_used_when_there_is_no_location_id():
    context, _plugin, _failed = run_round({"location_id": "", "latitude": 49.8, "longitude": 7.5})

    assert context.requests[0][1] == {
        "units": "metric",
        "appid": SECRET,
        "lat": "49.8",
        "lon": "7.5",
    }


@pytest.mark.parametrize("settings", [{"location_id": ""}, {"location_id": "", "latitude": 1.0}])
def test_setup_without_a_location_fails_with_a_code(settings):
    context = FakeContext(settings, [response(document())])

    with pytest.raises(PluginError) as caught:
        asyncio.run(OpenWeatherMap().setup(context))

    assert caught.value.code == "location_required"


SITE = SiteLocation(52.5, 13.4)


def test_the_city_id_wins_over_the_site_location():
    context, _plugin, _failed = run_round(location=SITE)

    assert context.requests[0][1] == {"units": "metric", "appid": SECRET, "id": "2950159"}


def test_own_coordinates_win_over_the_site_location():
    context, _plugin, _failed = run_round(
        {"location_id": "", "latitude": 49.8, "longitude": 7.5}, location=SITE
    )

    assert context.requests[0][1]["lat"] == "49.8"
    assert context.requests[0][1]["lon"] == "7.5"


def test_the_site_location_is_the_last_fallback():
    context, _plugin, _failed = run_round({"location_id": ""}, location=SITE)

    assert context.requests[0][1] == {
        "units": "metric",
        "appid": SECRET,
        "lat": "52.5",
        "lon": "13.4",
    }


def test_the_site_location_is_sent_in_plain_decimal_notation():
    context, _plugin, _failed = run_round(
        {"location_id": ""}, location=SiteLocation(0.00001, -0.00002)
    )

    assert context.requests[0][1]["lat"] == "0.00001"
    assert context.requests[0][1]["lon"] == "-0.00002"


@pytest.mark.parametrize(
    "settings", [{"location_id": "", "latitude": 1.0}, {"location_id": "", "longitude": 1.0}]
)
def test_a_partial_own_place_does_not_fall_back_to_the_site(settings):
    context = FakeContext(settings, [response(document())], location=SITE)

    with pytest.raises(PluginError) as caught:
        asyncio.run(OpenWeatherMap().setup(context))

    assert caught.value.code == "location_required"


def test_nothing_set_and_no_site_location_is_location_required():
    context = FakeContext({"location_id": ""}, [response(document())], location=None)

    with pytest.raises(PluginError) as caught:
        asyncio.run(OpenWeatherMap().setup(context))

    assert caught.value.code == "location_required"


def test_republishing_the_same_forecast_counts_as_unchanged():
    context = FakeContext(answers=[response(document())])
    context.series_created = False
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        await plugin._round()

    asyncio.run(main())

    assert plugin.counters()["unchanged"] == 5 and plugin.counters()["published"] == 0


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (response({"cod": 401}, 401), "unauthorized"),
        (response({"cod": "404"}, 404), "location_not_found"),
        (response({}, 500), "status_500"),
        (response(b"<html>"), "invalid_response"),
        (response({"list": []}), "no_forecast_points"),
        (CommunicationError("connection_closed"), "connection_closed"),
    ],
)
def test_failures_are_counted_and_nothing_is_published(answer, code, caplog):
    with caplog.at_level(logging.WARNING, logger="test.openweathermap"):
        context, plugin, failed = run_round(answers=[answer])

    assert failed and context.published == []
    assert plugin.counters()["errors"] == 1
    assert [r.getMessage() for r in caplog.records] == [f"openweathermap failed: {code}"]


def test_the_key_never_reaches_a_log_message(caplog):
    with caplog.at_level(logging.DEBUG, logger="test.openweathermap"):
        run_round(answers=[response({}, 401)])

    assert all(SECRET not in r.getMessage() for r in caplog.records)


def test_a_failure_kind_is_logged_once_until_a_round_succeeds(caplog):
    context = FakeContext(
        answers=[response({}, 500), response({}, 500), response(document()), response({}, 500)]
    )
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        return [await plugin._round() for _ in range(4)]

    with caplog.at_level(logging.WARNING, logger="test.openweathermap"):
        results = asyncio.run(main())

    assert results == [True, True, False, True]
    assert sum("status_500" in r.getMessage() for r in caplog.records) == 2  # first and after ok


@pytest.mark.parametrize(
    ("answer", "expected"),
    [(response({}, 500), 300.0), (response(document()), 6000.0)],  # 6000 s to the 15:00 grid
)
def test_after_a_failure_the_next_try_comes_in_five_minutes_else_at_the_next_grid_boundary(
    answer, expected
):
    context = FakeContext(answers=[answer])
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        await plugin.run()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main())
    assert context.slept == [expected]


def test_failures_in_a_row_double_the_pause_up_to_the_interval():
    context = FakeContext({"interval_hours": 1}, [response({"cod": 401}, 401)], sleeps=5)
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        await plugin.run()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main())
    # the fifth pause ends early at the 3-hour grid boundary, where the value of now changes
    assert context.slept[:4] == [300.0, 600.0, 1200.0, 2400.0]
    assert failure_pause(5, 3600.0, None) == failure_pause(50, 3600.0, None) == 3600.0


def test_a_success_starts_the_pause_again_at_five_minutes():
    context = FakeContext(
        {"interval_hours": 3},
        [response({}, 500), response({}, 500), response(document()), response({}, 500)],
    )
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        streaks = []
        for _ in range(4):
            await plugin._round()
            streaks.append(plugin._streak)
        return streaks

    assert asyncio.run(main()) == [1, 2, 0, 1]
    assert failure_pause(1, 3 * 3600.0, None) == 300.0


@pytest.mark.parametrize(
    ("header", "expected"), [("1800", 1800.0), ("99999", 3600.0), ("x", 300.0)]
)
def test_a_rate_limit_waits_as_long_as_the_server_asks(header, expected):
    limited = HttpResponse(429, "x", (("retry-after", header),), b"{}")
    context = FakeContext({"interval_hours": 3}, [limited])
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        await plugin.run()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main())
    assert context.slept == [expected]
    assert plugin.describe()["last_error"] == "status_429"


def test_a_one_hour_interval_is_not_stretched_to_the_retry_pause():
    context = FakeContext({"interval_hours": 1}, [response({}, 500)])
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        await plugin.run()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main())
    assert context.slept == [300.0]  # the shorter of the two


@pytest.mark.parametrize(
    "settings",
    [
        {"appid": ""},
        {"interval_hours": 0},
        {"interval_hours": 25},
        {"horizon_hours": 2},
        {"horizon_hours": 121},
        {"location_id": "12ab"},
        {"latitude": 91, "location_id": ""},
    ],
)
def test_settings_outside_their_limits_are_refused_by_the_schema(settings):
    raw = {"appid": SECRET, "location_id": "1", **settings}
    _values, issues = validate(OpenWeatherMap.settings_schema, raw)

    assert issues or settings == {"appid": ""}  # an empty key passes the schema, setup refuses it


def test_an_empty_key_is_refused_by_setup():
    context = FakeContext({"appid": ""}, [response(document())])

    with pytest.raises(PluginError) as caught:
        asyncio.run(OpenWeatherMap().setup(context))

    assert caught.value.code == "appid_required"


# --- findings of the review -----------------------------------------------------------------


def test_setup_codes_are_configuration_problems_with_texts():
    from pathlib import Path

    import confluxius.i18n
    from confluxius.plugins.problems import CONFIGURATION_CODES, PROBLEM_CODES

    locales = Path(confluxius.i18n.__file__).parent / "locales"
    for code in ("location_required", "appid_required"):
        assert code in CONFIGURATION_CODES and code in PROBLEM_CODES
        for lang in ("en", "de"):
            texts = json.loads((locales / f"{lang}.json").read_text(encoding="utf-8"))
            assert texts[f"plugin.error.{code}"] and texts[f"plugin.hint.{code}"]


def test_a_missing_location_fails_the_instance_at_once_with_its_own_code():
    from test_plugin_host import candidate, instance, make_host, status_of

    host, clock, _bus, _registry = make_host(
        [candidate(OpenWeatherMap, "openweathermap")],
        [instance("w", "openweathermap", settings={"appid": SECRET})],
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        await clock.advance(1000)  # no retries
        status = status_of(host, "w")
        assert status.state is InstanceState.FAILED and status.attempts == 1
        assert status.problem.code == "location_required"
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def test_duplicate_or_unordered_times_are_refused():
    for stamps in ([FIRST, FIRST], [FIRST + STEP, FIRST]):
        body = {"list": [{**entry(0), "dt": s} for s in stamps]}
        with pytest.raises(BadResponse):
            parse_forecast(body, NOW, timedelta(hours=24))


@pytest.mark.parametrize("value", ["1e5000", " 1_0 ", "12", "1e999999999", float("inf")])
def test_strings_and_huge_numbers_are_not_values(value):
    body = document(count=1)
    body["list"][0]["main"]["temp"] = value
    body["list"][0]["wind"]["speed"] = 1e300  # finite, but no wind speed

    forecast = parse_forecast(body, NOW, timedelta(hours=24))

    assert forecast.series["temperature"] == [] and forecast.series["wind_speed"] == []


def test_deeply_nested_json_is_an_invalid_response_not_a_crash():
    context = FakeContext(answers=[response(b"[" * 100_000 + b"]" * 100_000)])
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        return await plugin._round()

    assert asyncio.run(main()) is True
    assert plugin.counters()["errors"] == 1


@pytest.mark.parametrize(
    ("lat", "lon", "expected"),
    [
        (1e-05, -0.00002, ("0.00001", "-0.00002")),
        (49.8, 7.5, ("49.8", "7.5")),
        (-3.0, 0.0, ("-3", "0")),
    ],
)
def test_coordinates_are_sent_in_plain_decimal_notation(lat, lon, expected):
    context, _plugin, _failed = run_round({"location_id": "", "latitude": lat, "longitude": lon})

    assert expected == (context.requests[0][1]["lat"], context.requests[0][1]["lon"])


def test_the_place_name_is_cut_and_cleaned():
    body = document()
    body["city"]["name"] = "Ort\0" + "x" * 500
    _context, plugin, _failed = run_round(answers=[response(body)])

    assert plugin.describe()["place"].isprintable() and len(plugin.describe()["place"]) <= 100


def test_the_probability_is_stored_without_needless_decimals():
    forecast = parse_forecast(document(pop=0.2), NOW, timedelta(hours=3))

    assert format(forecast.series["precipitation_probability"][0].value, "f") == "20"


def test_cancellation_passes_through_a_round():
    context = FakeContext(answers=[asyncio.CancelledError()])
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        await plugin._round()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main())


@pytest.mark.parametrize("failing", ["series_unavailable", "invalid_series"])
def test_a_series_failure_is_counted_and_the_rest_of_the_round_is_skipped(failing, caplog):
    context = FakeContext(answers=[response(document())])
    original = context.publish_series

    async def publish(name, points, **kwargs):
        if name == "humidity":
            raise PluginError(failing)
        return await original(name, points, **kwargs)

    context.publish_series = publish
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        return await plugin._round()

    with caplog.at_level(logging.WARNING, logger="test.openweathermap"):
        assert asyncio.run(main()) is True

    assert [n for n, *_ in context.published] == ["temperature"]
    assert plugin.counters()["errors"] == 1
    assert [r.getMessage() for r in caplog.records] == [f"openweathermap failed: {failing}"]


def test_the_key_stays_out_of_the_logs_in_every_failure_path(caplog):
    answers = [
        response({}, 500),
        response(b"nonsense"),
        response({"list": []}),
        CommunicationError("connection_closed"),
    ]
    context = FakeContext(answers=answers)
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        for _ in answers:
            await plugin._round()

    with caplog.at_level(logging.DEBUG, logger="test.openweathermap"):
        asyncio.run(main())

    assert caplog.records and all(SECRET not in r.getMessage() for r in caplog.records)


# --- the device "Wetter" --------------------------------------------------------------------

AT_15 = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)
NAMES = ("temperature", "humidity", "clouds", "wind_speed", "precipitation_probability")


def varied(count=40, **kwargs):
    """A forecast whose temperature is the index of the period (0 = 12:00-15:00)."""
    body = document(count, **kwargs)
    for index, item in enumerate(body["list"]):
        item["main"]["temp"] = index
    return body


def run_loop(settings=None, answers=(), sleeps=1, **kwargs):
    context = FakeContext(settings, answers or [response(varied())], sleeps=sleeps, **kwargs)
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        await plugin.run()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main())
    return context, plugin


def shown(context, point):
    return [(v, t) for p, v, t in context.states if p == point]


def test_setup_registers_the_device_with_five_sensors_and_publishes_nothing():
    context = FakeContext(answers=[response(document())])

    asyncio.run(OpenWeatherMap().setup(context))

    (device,) = context.devices
    assert (device.device_key, device.name) == ("weather", "Wetter")
    assert (device.manufacturer, device.model) == ("OpenWeatherMap", "Forecast 2.5")
    assert device.push_interval_seconds == 3 * 3600 + 600
    assert [e.point for e in device.entities] == list(NAMES)
    assert {e.entity_type for e in device.entities} == {EntityType.SENSOR}
    assert [e.name for e in device.entities] == [f"openweathermap.point.{n}" for n in NAMES]
    assert [e.unit for e in device.entities] == ["°C", "%", "%", "m/s", "%"]
    assert context.states == []


def test_the_device_is_there_when_the_first_fetch_is_refused():
    context, plugin = run_loop(answers=[response({}, 401)])

    assert len(context.devices) == 1 and context.states == []
    assert plugin.counters()["errors"] == 1


def test_after_a_fetch_the_values_are_those_of_the_period_running_now():
    context, _plugin = run_loop(answers=[response(varied(pop=0.25))])

    assert {p: v for p, v, _t in context.states} == {
        "temperature": Decimal(0),  # 12:00-15:00, not the period that starts at 15:00
        "humidity": Decimal(62),
        "clouds": Decimal(11),
        "wind_speed": Decimal("2.65"),
        "precipitation_probability": Decimal(25),
    }
    assert {t for _p, _v, t in context.states} == {NOW}
    assert all(isinstance(v, Decimal) for _p, v, _t in context.states)


def test_the_grid_boundary_publishes_the_next_period_without_a_new_request():
    context, _plugin = run_loop({"interval_hours": 6}, sleeps=3)

    assert context.slept == [6000.0, 10800.0, 4800.0]  # 15:00, 18:00, then the 19:20 fetch
    assert shown(context, "temperature") == [
        (Decimal(0), NOW),
        (Decimal(1), AT_15),
        (Decimal(2), AT_15 + timedelta(hours=3)),
    ]
    assert len(context.requests) == 1


def test_the_forecast_is_published_until_the_fetch_is_older_than_two_intervals():
    failing = [response(varied()), response({}, 500)]
    context, _plugin = run_loop({"interval_hours": 1}, failing, sleeps=80)

    times = [t for _v, t in shown(context, "temperature")]
    assert AT_15 in times  # a failed fetch does not stop the grid boundary
    assert max(times) < NOW + timedelta(hours=2)  # 13:20 + 2 x 1 h = 15:20 and later: silent
    assert len(context.requests) > 5  # it kept trying


def test_nothing_is_published_when_no_period_contains_now():
    short = varied(count=2)  # 12:00-15:00 and 15:00-18:00 only
    context, _plugin = run_loop({"interval_hours": 6}, [response(short)], sleeps=3)

    times = [t for _v, t in shown(context, "temperature")]
    assert times == [NOW, AT_15]  # at 18:00 not even a next slot is left


def test_a_missing_quantity_in_the_running_period_is_not_published():
    body = varied()
    del body["list"][0]["main"]["humidity"]
    context, _plugin = run_loop(answers=[response(body)])

    points = {p for p, _v, _t in context.states}
    assert points == set(NAMES) - {"humidity"}


def test_the_key_is_in_no_description_counter_value_or_log_line(caplog):
    with caplog.at_level(logging.DEBUG, logger="test.openweathermap"):
        context, plugin = run_loop({"interval_hours": 6}, sleeps=3)

    texts = [str(plugin.describe()), str(plugin.counters()), str(context.states)]
    texts += [str(context.devices)] + [r.getMessage() for r in caplog.records]
    assert all(SECRET not in text for text in texts)


def starting_at(first, count=40):
    """What the real API sends: the list begins at the next slot, never at the running one."""
    body = varied(count)
    stamp = int(first.timestamp())
    for index, item in enumerate(body["list"]):
        item["dt"] = stamp + index * STEP
    return body


def temperatures(now, first, sleeps=1, count=40):
    context, _plugin = run_loop(
        answers=[response(starting_at(first, count))], now=now, sleeps=sleeps
    )
    return [(v, t) for v, t in shown(context, "temperature")], context


def test_the_first_entry_is_the_next_slot_and_is_published_as_now():
    now = datetime(2026, 11, 23, 17, 18, tzinfo=UTC)
    found, context = temperatures(now, datetime(2026, 11, 23, 18, 0, tzinfo=UTC))

    assert found == [(Decimal(0), now)]
    assert {p for p, _v, _t in context.states} == set(NAMES)


def test_at_the_start_of_the_slot_the_entry_of_that_slot_is_published():
    now = datetime(2026, 11, 23, 18, 0, tzinfo=UTC)
    found, _context = temperatures(now, datetime(2026, 11, 23, 18, 0, tzinfo=UTC))

    assert found == [(Decimal(0), now)]


def test_a_first_entry_more_than_one_slot_ahead_publishes_nothing():
    now = datetime(2026, 11, 23, 17, 18, tzinfo=UTC)
    found, _context = temperatures(now, datetime(2026, 11, 23, 21, 0, tzinfo=UTC))

    assert found == []


def test_the_running_slot_wins_over_the_next_one_at_the_later_boundary():
    first = datetime(2026, 11, 23, 18, 0, tzinfo=UTC)
    found, _context = temperatures(datetime(2026, 11, 23, 17, 18, tzinfo=UTC), first, sleeps=3)

    # 17:18 -> next slot (18:00); 18:00 -> that slot; 21:00 -> the slot starting at 21:00
    assert found == [
        (Decimal(0), datetime(2026, 11, 23, 17, 18, tzinfo=UTC)),
        (Decimal(0), datetime(2026, 11, 23, 18, 0, tzinfo=UTC)),
        (Decimal(1), datetime(2026, 11, 23, 21, 0, tzinfo=UTC)),
    ]


def test_a_closed_context_ends_the_loop_with_its_error():
    class Closing(FakeContext):
        def publish(self, *args, **kwargs):
            raise PluginError("closed")

    context = Closing(answers=[response(varied())], sleeps=5)
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        await plugin.run()

    with pytest.raises(PluginError) as caught:
        asyncio.run(main())
    assert caught.value.code == "closed" and context.slept == []


def test_the_stale_cut_off_is_exactly_two_intervals_after_the_last_good_fetch():
    context = FakeContext({"interval_hours": 1}, [response(varied())])
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        assert not await plugin._round()  # the last good fetch: 13:20
        context.now = NOW + timedelta(hours=2) - timedelta(seconds=1)
        context.mono += 7200 - 1
        plugin._publish_now()
        before = len(context.states)
        context.now = NOW + timedelta(hours=2)
        context.mono += 1
        plugin._publish_now()
        return before, len(context.states)

    before, after = asyncio.run(main())
    assert before == 5  # one second before 15:20 it still publishes
    assert after == before  # at 15:20 sharp it does not


def test_display_defaults_show_the_temperature():
    plugin = OpenWeatherMap()
    context = FakeContext(answers=[response(document())])
    asyncio.run(plugin.setup(context))

    assert plugin.display_defaults(context.devices[0].entities) == ("temperature",)
    assert plugin.display_defaults([]) == ()


# --- the setup in the wizard (10e-2a, task 4) -------------------------------------------------


def test_the_declaration_passes_the_testkit_and_has_one_preset():
    from confluxius.plugin_api import PluginKind, check_setup

    wizard = OpenWeatherMap.wizard
    assert check_setup(wizard, OpenWeatherMap.form, PluginKind.SERVICE) == []
    (preset,) = wizard.attachment.presets
    assert (preset.host, preset.port, preset.tls) == ("api.openweathermap.org", 443, True)
    assert wizard.steps == ("form:main", "test", "name")  # one preset: no connection question
    fields = OpenWeatherMap.form.steps[0].fields
    assert set(fields) <= set(OpenWeatherMap.settings_schema.fields)
    assert "appid" in fields


def test_the_texts_of_the_wizard_exist_in_both_languages():
    from pathlib import Path

    import confluxius.integrations.openweathermap as package

    for lang in ("de", "en"):
        texts = json.loads(
            (Path(package.__file__).parent / "locales" / f"{lang}.json").read_text("utf-8")
        )
        for key in ("preset.openweathermap", "form.main.title"):
            assert texts.get(key), (lang, key)


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (response({}, 401), "unauthorized"),
        (response({}, 404), "location_not_found"),
        (response({}, 500), "status_500"),
    ],
)
def test_the_last_error_is_told_by_describe_without_the_key(answer, code):
    _context, plugin, failed = run_round(answers=[answer])
    assert failed is True
    assert plugin.describe()["last_error"] == code
    assert SECRET not in json.dumps(plugin.describe())


def test_a_good_round_clears_the_last_error():
    context = FakeContext(answers=[response({}, 401), response(document())])
    plugin = OpenWeatherMap()

    async def main():
        await plugin.setup(context)
        await plugin._round()
        assert plugin.describe()["last_error"] == "unauthorized"
        await plugin._round()

    asyncio.run(main())
    assert plugin.describe()["last_error"] is None
    assert plugin.describe()["place"]


def test_a_wall_clock_jump_back_neither_delays_the_fetch_nor_keeps_an_old_forecast_fresh():
    context = FakeContext(answers=[response(varied()), response(varied())], sleeps=4)
    plugin = OpenWeatherMap()
    jumped = []

    async def sleep(seconds):
        context.slept.append(seconds)
        if len(context.slept) >= context.sleeps:
            raise asyncio.CancelledError
        context.mono += seconds
        # a Pi without RTC: the wall clock falls back by a day while the interval runs out
        context.now += timedelta(seconds=seconds) - timedelta(days=1 if not jumped else 0)
        jumped.append(True)

    context.sleep = sleep

    async def main():
        await plugin.setup(context)
        await plugin.run()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main())
    assert context.requests and len(context.requests) == 2  # the second fetch came on time

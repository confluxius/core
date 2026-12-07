"""The aWATTar plugin against fakes of the context and the HTTP connection."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from confluxius.integrations.awattar.plugin import PATH, STEP, Awattar, BadResponse, parse_prices
from confluxius.plugin_api import CommunicationError, PluginError, SeriesResult
from confluxius.plugin_api.http import HttpResponse
from confluxius.plugin_api.schema import validate

NOW = datetime(2026, 11, 24, 13, 20, tzinfo=UTC)
HOUR = 3_600_000
FIRST = int(datetime(2026, 11, 24, 13, 0, tzinfo=UTC).timestamp()) * 1000


def item(index, price=100.0, **changes):
    body = {
        "start_timestamp": FIRST + index * HOUR,
        "end_timestamp": FIRST + (index + 1) * HOUR,
        "marketprice": price,
        "unit": "Eur/MWh",
    }
    body.update(changes)
    return body


def document(count=24, price=100.0):
    return {"object": "list", "data": [item(i, price) for i in range(count)], "url": "/de/v1/x"}


def response(body, status=200, headers=()):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return HttpResponse(status, "x", tuple(headers), raw)


# --- parse_prices ---------------------------------------------------------------------------


def test_the_price_becomes_cent_per_kwh_plus_the_surcharge():
    points = parse_prices({"data": [item(0, 295.76)]}, Decimal("1.5"))

    assert points[0].start == datetime(2026, 11, 24, 13, 0, tzinfo=UTC)
    assert points[0].value == Decimal("31.076")  # 295.76 / 10 + 1.5, no rounding error


@pytest.mark.parametrize(
    ("price", "surcharge", "expected"),
    [
        (-12.5, "-0.5", "-1.75"),  # a negative price with a negative surcharge
        (0, "2", "2"),
        (0.0, "0", "0"),
        (-0.01, "0", "-0.001"),  # never rounded to zero
        (100, "0", "10"),
    ],
)
def test_signs_and_zero(price, surcharge, expected):
    points = parse_prices({"data": [item(0, price)]}, Decimal(surcharge))

    assert points[0].value == Decimal(expected)


@pytest.mark.parametrize(
    ("price", "surcharge", "vat", "expected"),
    [
        (295.76, "1.5", "19", "36.98044"),  # the tax covers price and surcharge
        (100, "10", "20", "24"),
        (-125.0, "-0.5", "19", "-15.47"),  # a negative sum stays negative
        (100, "0", "7.7", "10.77"),
    ],
)
def test_vat_is_applied_to_price_plus_surcharge(price, surcharge, vat, expected):
    points = parse_prices({"data": [item(0, price)]}, Decimal(surcharge), Decimal(vat))

    assert points[0].value == Decimal(expected)


@pytest.mark.parametrize("vat", ["0", "0.0"])
def test_without_vat_the_value_reads_as_before(vat):
    points = parse_prices({"data": [item(0, 295.76)]}, Decimal("1.5"), Decimal(vat))

    assert str(points[0].value) == "31.076"


def test_points_rise_by_hours():
    points = parse_prices(document(3), Decimal(0))

    assert [p.start for p in points] == [
        datetime(2026, 11, 24, 13, 0, tzinfo=UTC) + i * STEP for i in range(3)
    ]


def test_a_gap_in_the_list_gives_no_value_for_the_missing_hour():
    body = {"data": [item(0), item(2)]}

    points = parse_prices(body, Decimal(0))

    assert [p.start.hour for p in points] == [13, 15]


def test_an_entry_without_a_usable_number_is_left_out():
    body = {"data": [item(0), item(1, "cheap"), item(2, True), item(3, float("nan")), item(4)]}

    points = parse_prices(body, Decimal(0))

    assert [p.start.hour for p in points] == [13, 17]


def test_a_missing_price_field_is_left_out():
    broken = item(1)
    del broken["marketprice"]

    points = parse_prices({"data": [item(0), broken]}, Decimal(0))

    assert len(points) == 1


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        "x",
        {},
        {"data": "x"},
        {"data": [None]},
        {"data": [item(0, start_timestamp=FIRST + 1, end_timestamp=FIRST + 1 + HOUR)]},
        {"data": [item(0, end_timestamp=FIRST + 2 * HOUR)]},  # two hours long
        {"data": [item(0, end_timestamp=FIRST)]},
        {"data": [item(0, unit="Eur/kWh")]},
        {"data": [item(0, unit=None)]},
        {"data": [item(0, start_timestamp="x")]},
        {"data": [item(0, start_timestamp=True)]},
        {"data": [item(0, start_timestamp=10**30, end_timestamp=10**30 + HOUR)]},
        {"data": [item(1), item(0)]},  # times must rise strictly
        {"data": [item(0), item(0)]},  # twice the same hour
        {"data": [item(i) for i in range(201)]},  # more than 200 entries
    ],
)
def test_documents_that_are_no_price_list_are_refused(body):
    with pytest.raises(BadResponse) as caught:
        parse_prices(body, Decimal(0))

    assert caught.value.args[0] == "invalid_response"


@pytest.mark.parametrize(
    "body",
    [
        {"data": []},
        {"data": [item(0, "x")]},  # nothing usable left
        {"data": [item(0, 10**7)]},  # not a believable price
    ],
)
def test_a_list_without_a_usable_price_is_no_prices(body):
    with pytest.raises(BadResponse) as caught:
        parse_prices(body, Decimal(0))

    assert caught.value.args[0] == "no_prices"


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
    def __init__(self, settings=None, answers=(), now=NOW):
        values, issues = validate(Awattar.settings_schema, dict(settings or {}))
        assert issues == []
        self.settings = values
        self.answers = list(answers)
        self.requests = []
        self.published = []
        self.now = now
        self.mono = 1000.0
        self.log = logging.getLogger("test.awattar")
        self.series_created = True

    def connection(self):
        return self

    def transaction(self, priority):
        return FakeTransaction(self)

    def register_device(self, discovery):
        return "uid"

    def utc_now(self):
        return self.now

    def monotonic(self):
        return self.mono

    async def sleep(self, seconds):
        raise asyncio.CancelledError

    async def publish_series(self, name, points, *, resolution, unit=""):
        self.published.append((name, list(points), resolution, unit))
        return SeriesResult(f"awattar/{name}", 1, self.series_created)


def run_round(settings=None, answers=(), **kwargs):
    context = FakeContext(settings, answers or [response(document())], **kwargs)
    plugin = Awattar()

    async def main():
        await plugin.setup(context)
        failed = await plugin._round()
        return plugin, failed

    plugin, failed = asyncio.run(main())
    return context, plugin, failed


def test_a_round_publishes_the_series_price_in_cent_per_kwh_by_the_hour():
    context, plugin, failed = run_round({"surcharge_ct": 2})

    assert not failed
    name, points, resolution, unit = context.published[0]
    assert (name, resolution, unit) == ("price", timedelta(hours=1), "ct/kWh")
    assert len(points) == 24
    assert points[0].value == Decimal(12)  # 100 Eur/MWh = 10 ct/kWh, plus 2
    assert plugin.counters() == {"requests": 1, "published": 1, "unchanged": 0, "errors": 0}
    assert plugin.describe() == {"fetched": True, "last_error": None, "prices": 24}


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({"surcharge_ct": 2}, "12"),  # an old configuration: unchanged
        ({"surcharge_ct": 2, "vat_percent": 19.0}, "14.28"),
    ],
)
def test_the_series_carries_the_vat_of_the_settings(settings, expected):
    context, _plugin, failed = run_round(settings)

    assert not failed
    assert context.published[0][1][0].value == Decimal(expected)


def test_an_unchanged_series_counts_as_unchanged():
    context = FakeContext(answers=[response(document())])
    context.series_created = False
    plugin = Awattar()

    async def main():
        await plugin.setup(context)
        await plugin._round()

    asyncio.run(main())

    assert plugin.counters()["unchanged"] == 1


def test_the_request_asks_from_the_full_hour_for_the_horizon_in_milliseconds():
    context, _plugin, _failed = run_round({"horizon_hours": 36})

    path, query = context.requests[0]
    start = int(datetime(2026, 11, 24, 13, 0, tzinfo=UTC).timestamp()) * 1000
    assert path == PATH == "/v1/marketdata"
    assert query == {"start": str(start), "end": str(start + 36 * HOUR)}


def test_a_rate_limit_answer_is_rate_limited_and_remembers_retry_after():
    context, plugin, failed = run_round(
        answers=[response({}, 429, [("retry-after", "120")])],
    )

    assert failed
    assert plugin.describe()["last_error"] == "rate_limited"
    assert plugin._retry_after == 120.0
    assert context.published == []


@pytest.mark.parametrize("value", ["0", "-5", "soon", "", "1e3", "12.5"])
def test_an_unusable_retry_after_is_ignored(value):
    _context, plugin, _failed = run_round(answers=[response({}, 429, [("retry-after", value)])])

    assert plugin._retry_after is None


def test_a_retry_after_over_an_hour_is_cut_to_an_hour():
    _context, plugin, _failed = run_round(answers=[response({}, 429, [("retry-after", "7200")])])

    assert plugin._retry_after == 3600.0


def test_a_successful_round_forgets_retry_after():
    context = FakeContext(
        answers=[response({}, 429, [("retry-after", "60")]), response(document())]
    )
    plugin = Awattar()

    async def main():
        await plugin.setup(context)
        await plugin._round()
        await plugin._round()

    asyncio.run(main())

    assert plugin._retry_after is None


def test_a_server_error_is_a_status_code():
    _context, plugin, failed = run_round(answers=[response({}, 500)])

    assert failed
    assert plugin.describe()["last_error"] == "status_500"


@pytest.mark.parametrize("answer", [b"not json", b"[" * 100_000])
def test_an_answer_that_is_no_json_is_invalid(answer):
    _context, plugin, failed = run_round(answers=[response(answer)])

    assert failed
    assert plugin.describe()["last_error"] == "invalid_response"


def test_an_empty_list_is_no_prices():
    _context, plugin, failed = run_round(answers=[response({"data": []})])

    assert failed
    assert plugin.describe() == {"fetched": False, "last_error": "no_prices", "prices": 0}


def test_a_communication_error_is_reported_with_its_code():
    _context, plugin, failed = run_round(answers=[CommunicationError("closed")])

    assert failed
    assert plugin.counters()["errors"] == 1
    assert plugin.describe()["fetched"] is False


def test_a_failure_is_logged_once_per_kind(caplog):
    context = FakeContext(answers=[response({}, 500)])
    plugin = Awattar()

    async def main():
        await plugin.setup(context)
        await plugin._round()
        await plugin._round()

    with caplog.at_level(logging.DEBUG, logger="test.awattar"):
        asyncio.run(main())

    assert [r.levelno for r in caplog.records] == [logging.WARNING, logging.DEBUG]


def test_a_publish_failure_is_an_error_of_the_round():
    context = FakeContext(answers=[response(document())])

    async def broken(*args, **kwargs):
        raise PluginError("series_unavailable")

    context.publish_series = broken
    plugin = Awattar()

    async def main():
        await plugin.setup(context)
        return await plugin._round()

    assert asyncio.run(main()) is True
    assert plugin.describe()["last_error"] == "series_unavailable"


# --- settings -------------------------------------------------------------------------------


def test_defaults():
    values, issues = validate(Awattar.settings_schema, {})

    assert issues == []
    assert values == {"surcharge_ct": 0, "vat_percent": 0, "interval_hours": 6, "horizon_hours": 24}


@pytest.mark.parametrize(
    "settings",
    [
        {"surcharge_ct": -100.01},
        {"surcharge_ct": 100.01},
        {"interval_hours": 0.5},
        {"interval_hours": 25},
        {"horizon_hours": 2},
        {"horizon_hours": 49},
    ],
)
def test_settings_outside_the_limits_are_refused(settings):
    _values, issues = validate(Awattar.settings_schema, settings)

    assert issues


@pytest.mark.parametrize("surcharge", [-100, -1.5, 0, 3.25, 100])
def test_the_surcharge_may_be_negative(surcharge):
    values, issues = validate(Awattar.settings_schema, {"surcharge_ct": surcharge})

    assert issues == []
    assert values["surcharge_ct"] == surcharge

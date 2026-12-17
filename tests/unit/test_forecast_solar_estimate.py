"""Reading a Forecast.Solar estimate: hours, days, time zone, the sum over planes."""

import json
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from confluxius.integrations.forecast_solar.estimate import (
    BadResponse,
    Estimate,
    combine,
    compass_to_api,
    day_energy,
    hour_value,
    parse_estimate,
    remaining_today,
    series_points,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "forecast_solar"
BERLIN = ZoneInfo("Europe/Berlin")


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def utc(*parts):
    return datetime(*parts, tzinfo=UTC)


def doc(periods, days=None, zone="Europe/Berlin", time="2026-12-16T09:30:00+01:00", place="Ort"):
    if days is None:
        days = {}
        for key, value in periods.items():
            days[key[:10]] = days.get(key[:10], 0) + value
    return {
        "result": {
            "watts": dict.fromkeys(periods, 0),
            "watt_hours_period": periods,
            "watt_hours": dict.fromkeys(periods, 0),
            "watt_hours_day": days,
        },
        "message": {
            "code": 0,
            "type": "success",
            "info": {"place": place, "timezone": zone, "time": time},
        },
    }


# --- compass ---------------------------------------------------------------------------------


def test_compass_directions_map_to_the_api():
    assert [compass_to_api(c) for c in (0, 90, 180, 270, 359)] == [-180, -90, 0, 90, 179]


# --- parse_estimate --------------------------------------------------------------------------


def test_recorded_answer_gives_hours_and_days():
    document = load("estimate_52_12.json")
    est = parse_estimate(document)

    assert est.zone == BERLIN
    days = document["result"]["watt_hours_day"]
    assert sum(est.hours.values()) == sum(Decimal(str(v)) for v in days.values())
    assert est.days == {date.fromisoformat(k): Decimal(str(v)) for k, v in days.items()}
    assert all(k.minute == 0 and k.second == 0 and k.tzinfo == UTC for k in est.hours)
    assert est.place.startswith("L 51")


def test_period_ending_on_the_hour_belongs_to_the_hour_before():
    est = parse_estimate(
        doc({"2026-12-16 08:14:22": 0, "2026-12-16 09:00:00": 88, "2026-12-16 10:00:00": 314})
    )

    assert est.hours == {utc(2026, 12, 16, 7): Decimal(88), utc(2026, 12, 16, 8): Decimal(314)}


def test_sunset_after_the_full_hour_opens_its_own_hour():
    est = parse_estimate(doc({"2026-12-16 16:00:00": 99, "2026-12-16 16:00:47": 0}))

    assert est.hours == {utc(2026, 12, 16, 14): Decimal(99), utc(2026, 12, 16, 15): Decimal(0)}


def test_summer_time_is_taken_from_the_zone():
    est = parse_estimate(doc({"2026-06-21 13:00:00": 700}, time="2026-06-21T09:00:00+02:00"))

    assert est.hours == {utc(2026, 6, 21, 10): Decimal(700)}


def test_daylight_saving_end_keeps_the_energy_of_the_day():
    periods = {
        "2026-10-25 02:00:00": 0,
        "2026-10-25 02:30:00": 0,
        "2026-10-25 03:00:00": 0,
        "2026-10-25 12:00:00": 500,
        "2026-10-25 13:00:00": 450,
    }
    est = parse_estimate(doc(periods, time="2026-10-25T09:00:00+01:00"))

    assert sum(est.hours.values()) == Decimal(950)
    assert est.hours[utc(2026, 10, 25, 10)] == Decimal(500)  # 12:00 CET is 11:00 UTC


def test_daylight_saving_start_loses_no_energy():
    periods = {"2026-03-29 02:30:00": 0, "2026-03-29 03:00:00": 0, "2026-03-29 12:00:00": 300}
    est = parse_estimate(doc(periods, time="2026-03-29T09:00:00+02:00"))

    assert sum(est.hours.values()) == Decimal(300)
    assert est.hours[utc(2026, 3, 29, 9)] == Decimal(300)  # 12:00 CEST is 10:00 UTC


def test_unknown_time_zone_falls_back_to_the_offset_of_info_time():
    est = parse_estimate(
        doc({"2026-12-16 12:00:00": 100}, zone="Mars/Olympus", time="2026-12-16T09:00:00+02:00")
    )

    assert est.zone == timezone(timedelta(hours=2))
    assert est.hours == {utc(2026, 12, 16, 9): Decimal(100)}


def test_place_keeps_only_printable_text_and_is_cut():
    est = parse_estimate(doc({"2026-12-16 12:00:00": 1}, place="A\x00B" + "x" * 300))

    assert est.place == "AB" + "x" * 98


def _bad_number():
    body = doc({"2026-12-16 12:00:00": 1})
    body["result"]["watt_hours_period"]["2026-12-16 12:00:00"] = "88"
    return body


def _bad_bool():
    body = doc({"2026-12-16 12:00:00": 1})
    body["result"]["watt_hours_period"]["2026-12-16 12:00:00"] = True
    return body


def _bad_key():
    body = doc({"2026-12-16 12:00:00": 1})
    body["result"]["watt_hours_period"] = {"gestern": 1}
    return body


def _negative():
    return doc({"2026-12-16 12:00:00": -5})


def _bad_day():
    body = doc({"2026-12-16 12:00:00": 1})
    body["result"]["watt_hours_day"] = {"2026-12-16": "viel"}
    return body


def _no_zone():
    body = doc({"2026-12-16 12:00:00": 1})
    body["message"]["info"] = {}
    return body


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        {"result": {}},
        _bad_number(),
        _bad_bool(),
        _bad_key(),
        _negative(),
        _bad_day(),
        _no_zone(),
    ],
)
def test_documents_that_are_no_estimate_are_refused(body):
    with pytest.raises(BadResponse) as caught:
        parse_estimate(body)

    assert caught.value.args[0] == "invalid_response"


def test_an_estimate_without_hours_is_refused():
    with pytest.raises(BadResponse) as caught:
        parse_estimate(doc({}, days={}))

    assert caught.value.args[0] == "no_forecast_points"


# --- combine and the values of now -----------------------------------------------------------

H7, H8, H9 = utc(2026, 12, 16, 7), utc(2026, 12, 16, 8), utc(2026, 12, 16, 9)
D16, D17 = date(2026, 12, 16), date(2026, 12, 17)


def estimate(hours, days):
    return Estimate(hours=hours, days=days, zone=BERLIN, place="X")


def test_combine_sums_planes_and_treats_a_missing_hour_as_zero():
    a = estimate({H7: Decimal(100), H8: Decimal(200)}, {D16: Decimal(300)})
    b = estimate({H8: Decimal(50), H9: Decimal(10)}, {D16: Decimal(60)})

    c = combine([a, b])

    assert c.hours == {H7: Decimal(100), H8: Decimal(250), H9: Decimal(10)}
    assert c.days == {D16: Decimal(360)}
    assert c.zone == BERLIN and c.place == "X"


def test_combine_of_nothing_is_a_programming_error():
    with pytest.raises(ValueError):
        combine([])


def test_series_points_are_the_hours_in_order():
    points = series_points(estimate({H8: Decimal(250), H7: Decimal(100)}, {}))

    assert [(p.start, p.value) for p in points] == [(H7, Decimal(100)), (H8, Decimal(250))]


def test_hour_value_is_the_running_hour():
    est = estimate({H8: Decimal(250)}, {})

    assert hour_value(est, utc(2026, 12, 16, 8, 59)) == Decimal(250)
    assert hour_value(est, utc(2026, 12, 16, 9, 0)) is None


def test_remaining_today_takes_the_running_hour_in_part():
    est = estimate(
        {H8: Decimal(200), H9: Decimal(100), utc(2026, 12, 17, 9): Decimal(500)},
        {D16: Decimal(300), D17: Decimal(500)},
    )

    assert remaining_today(est, utc(2026, 12, 16, 8, 30)) == Decimal(200)


def test_remaining_today_ends_at_local_midnight():
    # 23:00 UTC on the 16th is the 17th in Berlin: nothing of the 16th is left, the 17th is new
    est = estimate({utc(2026, 12, 17, 9): Decimal(500)}, {D17: Decimal(500)})

    assert remaining_today(est, utc(2026, 12, 16, 23, 30)) == Decimal(500)
    assert remaining_today(est, utc(2026, 12, 16, 22, 30)) == Decimal(0)


def test_day_energy_uses_the_local_date():
    est = estimate({}, {D16: Decimal(300), D17: Decimal(500)})

    assert day_energy(est, utc(2026, 12, 16, 23, 30), 0) == Decimal(500)
    assert day_energy(est, utc(2026, 12, 16, 12, 0), 1) == Decimal(500)
    assert day_energy(est, utc(2026, 12, 16, 23, 30), 1) is None


def test_half_hour_zones_split_a_period_over_two_utc_hours():
    # Asia/Kolkata is +05:30: 11:00-12:00 local is 05:30-06:30 UTC
    est = parse_estimate(
        doc(
            {"2026-12-16 11:00:00": 0, "2026-12-16 12:00:00": 100},
            zone="Asia/Kolkata",
            time="2026-12-16T09:00:00+05:30",
        )
    )

    assert est.hours == {utc(2026, 12, 16, 5): Decimal(50), utc(2026, 12, 16, 6): Decimal(50)}


def test_a_long_gap_is_not_spread_over_the_night():
    # the first value of a day follows the sunset of the day before: it stays in its own hour
    est = parse_estimate(doc({"2026-12-16 16:00:00": 99, "2026-12-17 09:00:00": 30}))

    assert est.hours == {utc(2026, 12, 16, 14): Decimal(99), utc(2026, 12, 17, 7): Decimal(30)}


def test_hour_value_is_zero_at_night_of_a_forecast_day():
    # Forecast.Solar lists no hours without sun: dark hours of a day it covers are 0 W
    est = estimate({H8: Decimal(250)}, {D16: Decimal(250)})

    assert hour_value(est, utc(2026, 12, 16, 5, 30)) == Decimal(0)  # 06:30 in Berlin
    assert hour_value(est, utc(2026, 12, 16, 22, 30)) == Decimal(0)  # 23:30 in Berlin
    assert hour_value(est, utc(2026, 12, 17, 5, 30)) is None  # the 17th is not in the forecast

"""The bounds of a day, month or year at the place of the plant."""

import asyncio
from datetime import UTC, date
from zoneinfo import ZoneInfo

import pytest
from test_battery_groups import translator
from test_web_access import VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.web.api import create_app
from confluxius.web.calendar_routes import calendar_json

BERLIN = ZoneInfo("Europe/Berlin")
TODAY = date(2026, 12, 29)


class Plant:
    def __init__(self, zone=BERLIN):
        self._zone = zone

    def zone(self):
        return self._zone

    def today(self):
        return TODAY


def test_a_day_has_its_hours_in_utc():
    doc = calendar_json("day", date(2026, 12, 28), TODAY, BERLIN)
    assert (doc["span"], doc["date"], doc["today"]) == ("day", "2026-12-28", "2026-12-29")
    assert doc["zone"] == "Europe/Berlin"
    assert (doc["start"], doc["end"]) == ("2026-12-27T23:00:00Z", "2026-12-28T23:00:00Z")
    assert len(doc["parts"]) == 24
    assert doc["parts"][0] == {"key": "2026-12-27T23:00:00Z", "start": "2026-12-27T23:00:00Z"}


@pytest.mark.parametrize(("day", "hours"), [(date(2026, 3, 29), 23), (date(2026, 10, 25), 25)])
def test_the_clock_change_keeps_real_hours(day, hours):
    starts = [p["start"] for p in calendar_json("day", day, TODAY, BERLIN)["parts"]]
    assert len(starts) == len(set(starts)) == hours


def test_a_zone_off_by_half_an_hour_has_the_full_hours_of_the_statistics():
    doc = calendar_json("day", date(2026, 12, 28), TODAY, ZoneInfo("Asia/Kolkata"))
    assert (doc["start"], doc["end"]) == ("2026-12-27T18:30:00Z", "2026-12-28T18:30:00Z")
    starts = [p["key"] for p in doc["parts"]]
    assert (len(starts), starts[0], starts[-1]) == (
        23,
        "2026-12-27T19:00:00Z",
        "2026-12-28T17:00:00Z",
    )


def test_month_and_year_begin_at_their_first_day():
    month = calendar_json("month", date(2026, 12, 28), TODAY, BERLIN)
    assert (month["date"], len(month["parts"])) == ("2026-12-01", 31)
    assert month["parts"][0] == {"key": "2026-12-01", "start": "2026-11-30T23:00:00Z"}
    assert month["end"] == "2026-12-31T23:00:00Z"
    year = calendar_json("year", date(2026, 12, 28), TODAY, BERLIN)
    assert year["date"] == "2026-01-01"
    assert [p["key"] for p in year["parts"]][::11] == ["2026-01", "2026-12"]
    assert year["parts"][6]["start"] == "2026-06-30T22:00:00Z"


def test_without_a_zone_it_is_utc():
    doc = calendar_json("day", TODAY, TODAY, UTC)
    assert (doc["zone"], doc["start"]) == ("UTC", "2026-12-29T00:00:00Z")


def ask(query="", token=VIEWER, **more):
    app = create_app(FakeProvider(), translator(), auth=FakeGate(), ui_dist=None, **more)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return asyncio.run(request(app, f"/api/v1/calendar{query}", headers=headers))


def test_the_route_answers_for_today():
    reply = ask(calendar=Plant())
    assert reply.status_code == 200
    assert (reply.json()["span"], reply.json()["date"]) == ("day", "2026-12-29")
    assert ask("?span=year&date=2025-05-05", calendar=Plant()).json()["date"] == "2025-01-01"


@pytest.mark.parametrize(
    "query", ["?date=1999-12-31", "?date=2026-12-30", "?date=2026-2-1", "?span=week"]
)
def test_what_does_not_exist_is_refused(query):
    reply = ask(query, calendar=Plant())
    assert (reply.status_code, reply.json()["error"]["code"]) == (422, "invalid_parameter")


def test_without_a_plant():
    assert ask().status_code == 503


def test_it_needs_a_login():
    assert ask(token=None, calendar=Plant()).status_code == 401

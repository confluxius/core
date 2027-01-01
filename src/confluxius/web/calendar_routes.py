"""The bounds of a day, month or year at the place of the plant, for a page that shows values
over time: the browser does not know the zone of the plant. Read-only, without the database."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from confluxius.core.closings import day_bounds

API_PREFIX = "/api/v1"
FIRST_DAY = date(2000, 1, 1)  # nothing was measured before
SPANS = ("day", "month", "year")
HOUR = 3600
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)


class CalendarApi(Protocol):
    def zone(self) -> tzinfo: ...

    def today(self) -> date: ...


def _time(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _first(span: str, day: date) -> date:
    if span == "year":
        return day.replace(month=1, day=1)
    return day.replace(day=1) if span == "month" else day


def _next(span: str, first: date) -> date:
    steps = {"day": 1, "month": 31, "year": 366}
    return _first(span, first + timedelta(days=steps[span]))


def _parts(span: str, first: date, zone: tzinfo) -> list[dict[str, str]]:
    """The hours of a day, the days of a month, the months of a year; `key` is the `start` of
    the same period in the statistics."""
    if span == "day":
        begin, end = day_bounds(first, zone)
        # the statistics know full UTC hours only: in a zone off by half an hour the first one
        # begins later, as in the balance
        full = -(-begin // HOUR) * HOUR
        starts = [_time(at) for at in range(full, end - HOUR + 1, HOUR)]
        return [{"key": start, "start": start} for start in starts]
    inner, letters = ("month", 7) if span == "year" else ("day", 10)
    parts = []
    day, end = first, _next(span, first)
    while day < end:
        parts.append({"key": day.isoformat()[:letters], "start": _time(day_bounds(day, zone)[0])})
        day = _next(inner, day)
    return parts


def calendar_json(span: str, day: date, today: date, zone: tzinfo) -> dict[str, object]:
    first = _first(span, day)
    return {
        "span": span,
        "date": first.isoformat(),
        "today": today.isoformat(),
        "zone": str(zone),
        "start": _time(day_bounds(first, zone)[0]),
        "end": _time(day_bounds(_next(span, first), zone)[0]),
        "parts": _parts(span, first, zone),
    }


def _day(raw: str | None, today: date) -> date | None:
    """The day that is asked for; None: there is none like that."""
    if raw is None:
        return today
    try:
        day = date.fromisoformat(raw) if _DAY.fullmatch(raw) else None
    except ValueError:
        return None
    return day if day is not None and FIRST_DAY <= day <= today else None


def build_calendar_routes(
    api: CalendarApi | None, error: Callable[..., JSONResponse]
) -> list[Route]:
    async def calendar(request: Request) -> Response:
        if api is None:
            return error("setup_unavailable", 503)
        span = request.query_params.get("span", "day")
        if span not in SPANS:
            return error("invalid_parameter", 422, name="span")
        today = api.today()
        day = _day(request.query_params.get("date"), today)
        if day is None:
            return error("invalid_parameter", 422, name="date")
        return JSONResponse(calendar_json(span, day, today, api.zone()))

    return [Route(f"{API_PREFIX}/calendar", calendar, methods=["GET"])]

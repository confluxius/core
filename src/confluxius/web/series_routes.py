"""The series routes of the status API (phase 9a): prices and forecasts, read only.

A series is stored under `<instance>/<name>`; every change is a new version and the older ones
stay readable. Plugins publish, the API only reads (any logged-in user, like every read)."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from confluxius.core.series import (
    INSTANCE_PATTERN,
    NAME_PATTERN,
    SeriesInfo,
    SeriesUnavailable,
)
from confluxius.plugin_api.series import Series

API_PREFIX = "/api/v1"
MAX_LIST = 500
DEFAULT_LIST = 50
MAX_DIGITS = 18  # of a version or a limit; more is out of range
TOO_LARGE = 10**MAX_DIGITS
_PLUS_AS_SPACE = re.compile(r"(T[\d:.]+) (\d\d(?::?\d\d)?)$")


class SeriesApi(Protocol):
    async def keys(self) -> list[SeriesInfo]: ...

    async def versions(self, key: str, limit: int) -> list[SeriesInfo]: ...

    async def read(
        self,
        key: str,
        *,
        version: int | None = None,
        as_of: datetime | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> Series | None: ...


class _Bad(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


class _Missing(Exception):
    """The key is not one that can exist."""


def _time(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def info_json(info: SeriesInfo, *, with_versions: bool) -> dict[str, object]:
    body: dict[str, object] = {
        "key": info.key,
        "version": info.version,
        "created_at": _time(info.created_at),
        "resolution_seconds": info.resolution_seconds,
        "unit": info.unit,
        "point_count": info.point_count,
        "first": _time(info.first),
        "last": _time(info.last),
    }
    if with_versions:
        body["versions"] = info.versions
    return body


def series_json(series: Series) -> dict[str, object]:
    return {
        "key": series.key,
        "version": series.version,
        "created_at": _time(series.created_at),
        "resolution_seconds": int(series.resolution.total_seconds()),
        "unit": series.unit,
        "points": [
            {"start": _time(point.start), "value": format(point.value, "f")}
            for point in series.points
        ],
    }


def _key(request: Request) -> str:
    instance = request.path_params["instance"]
    name = request.path_params["name"]
    if INSTANCE_PATTERN.fullmatch(instance) is None or NAME_PATTERN.fullmatch(name) is None:
        raise _Missing
    return f"{instance}/{name}"


def _moment(request: Request, name: str) -> datetime | None:
    text = request.query_params.get(name)
    if text is None:
        return None
    # a '+' in the query string arrives as a space: "…T14:30:00 02:00" means "+02:00"
    text = _PLUS_AS_SPACE.sub(lambda m: f"{m[1]}+{m[2]}", text)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise _Bad(name) from None
    if moment.utcoffset() is None:
        raise _Bad(name)  # a time without a zone is not a moment
    try:
        return moment.astimezone(UTC)
    except (OverflowError, ValueError):
        raise _Bad(name) from None  # beyond the year 1 or 9999 once in UTC


def _number(request: Request, name: str) -> int | None:
    text = request.query_params.get(name)
    if text is None:
        return None
    if not (text.isascii() and text.isdigit()):
        raise _Bad(name)
    return int(text) if len(text) <= MAX_DIGITS else TOO_LARGE


async def _listing(request: Request, series: SeriesApi) -> Response:
    found = await series.keys()
    return JSONResponse({"items": [info_json(i, with_versions=True) for i in found]})


async def _one(request: Request, series: SeriesApi) -> Response:
    key = _key(request)
    version = _number(request, "version")
    as_of = _moment(request, "as_of")
    start = _moment(request, "from")
    end = _moment(request, "to")
    if version is not None and as_of is not None:
        raise _Bad("as_of")
    if start is not None and end is not None and start > end:
        raise _Bad("from")
    if version is not None and version >= TOO_LARGE:
        raise _Missing  # too large to exist
    found = await series.read(key, version=version, as_of=as_of, start=start, end=end)
    if found is None:
        raise _Missing
    return JSONResponse(series_json(found))


async def _versions(request: Request, series: SeriesApi) -> Response:
    key = _key(request)
    wanted = _number(request, "limit")
    if wanted is not None and wanted < 1:
        raise _Bad("limit")
    limit = DEFAULT_LIST if wanted is None else min(wanted, MAX_LIST)
    found = await series.versions(key, limit)
    if not found:
        raise _Missing
    return JSONResponse({"items": [info_json(i, with_versions=False) for i in found]})


def build_series_routes(api: SeriesApi | None, error: Callable[..., JSONResponse]) -> list[Route]:
    def guarded(handler: Callable[[Request, SeriesApi], Any]):
        async def run(request: Request) -> Response:
            if api is None:
                return error("series_unavailable", 503)
            try:
                return await handler(request, api)
            except _Bad as bad:
                return error("invalid_parameter", 422, name=bad.name)
            except _Missing:
                return error("series_not_found", 404)
            except SeriesUnavailable:
                return error("series_unavailable", 503)

        return run

    base = f"{API_PREFIX}/series"
    return [
        Route(base, guarded(_listing), methods=["GET"]),
        Route(f"{base}/{{instance}}/{{name}}", guarded(_one), methods=["GET"]),
        Route(f"{base}/{{instance}}/{{name}}/versions", guarded(_versions), methods=["GET"]),
    ]

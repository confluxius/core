"""The routes of the storage on the energy page. Read-only, for everybody who is logged in."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

API_PREFIX = "/api/v1"
FIRST_DAY = date(2000, 1, 1)  # nothing was measured before
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)


class StoragesApi(Protocol):
    def now(self, language: str) -> dict[str, Any]: ...

    def today(self) -> date | None: ...

    async def curve(self, day: date, language: str) -> dict[str, Any]: ...


def _day(raw: str | None, today: date) -> date | None:
    """The day that is asked for; None: there is none like that."""
    if raw is None:
        return today
    try:
        day = date.fromisoformat(raw) if _DAY.fullmatch(raw) else None
    except ValueError:
        return None
    return day if day is not None and FIRST_DAY <= day <= today else None


def build_storage_routes(
    api: StoragesApi | None,
    error: Callable[..., JSONResponse],
    language: Callable[[], str],
) -> list[Route]:
    async def now(_request: Request) -> Response:
        if api is None:
            return error("setup_unavailable", 503)
        return JSONResponse(api.now(language()))

    async def curve(request: Request) -> Response:
        today = None if api is None else api.today()
        if api is None or today is None:
            return error("setup_unavailable", 503)
        day = _day(request.query_params.get("date"), today)
        if day is None:
            return error("invalid_parameter", 422, name="date")
        return JSONResponse(await api.curve(day, language()))

    return [
        Route(f"{API_PREFIX}/storages", now, methods=["GET"]),
        Route(f"{API_PREFIX}/storages/curve", curve, methods=["GET"]),
    ]

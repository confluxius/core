"""The routes of battery groups: what can be chosen, and what the page of a group shows. A
group is saved like every other device (`setup_routes`)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

API_PREFIX = "/api/v1"


class BatteryGroupsApi(Protocol):
    def candidates(self, language: str) -> dict[str, Any]: ...

    def view(self, instance: str, language: str) -> dict[str, Any] | None: ...


def build_battery_group_routes(
    api: BatteryGroupsApi | None,
    error: Callable[..., JSONResponse],
    language: Callable[[], str],
) -> list[Route]:
    async def candidates(request: Request) -> Response:
        if api is None:
            return error("setup_unavailable", 503)
        return JSONResponse(api.candidates(language()))

    async def view(request: Request) -> Response:
        if api is None:
            return error("setup_unavailable", 503)
        found = api.view(request.path_params["instance"], language())
        return error("not_found", 404) if found is None else JSONResponse(found)

    return [
        Route(f"{API_PREFIX}/battery-candidates", candidates, methods=["GET"]),
        Route(f"{API_PREFIX}/battery-groups/{{instance}}", view, methods=["GET"]),
    ]

"""The system routes of the status API (phase 8c-2): list the serial ports and listen passively
on one. Operator only; the work is in `system_tools`."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from confluxius.core.tool_errors import ToolError

API_PREFIX = "/api/v1"
MAX_DEVICE_TEXT = 300
STATUS = {
    "port_configured": 409,
    "listen_busy": 409,
    "unknown_port": 422,
    "port_denied": 422,
    "invalid_parameter": 422,
    "resource_unavailable": 503,
    "timeout": 504,
    "geocode_unreachable": 503,
    "geocode_no_results": 404,
    "geocode_rate_limited": 429,
}


class SystemTools(Protocol):
    async def ports(self) -> list[dict[str, Any]]: ...

    async def listen(self, device: str, seconds: float | None) -> dict[str, Any]: ...


class GeocodeApi(Protocol):
    async def search(self, query: str, language: str) -> list[dict[str, Any]]: ...


class MetricsApi(Protocol):
    async def read(self) -> dict[str, Any]: ...


class UpdateApi(Protocol):
    def status(self) -> dict[str, Any]: ...


async def _ports(request: Request, service: SystemTools) -> Response:
    return JSONResponse({"ports": await service.ports()})


async def _listen(request: Request, service: SystemTools) -> Response:
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise ToolError("invalid_parameter")
    device, seconds = body.get("device"), body.get("seconds")
    if not isinstance(device, str) or not device or len(device) > MAX_DEVICE_TEXT:
        raise ToolError("invalid_parameter")
    if seconds is not None and (isinstance(seconds, bool) or not isinstance(seconds, int | float)):
        raise ToolError("invalid_parameter")
    return JSONResponse(await service.listen(device, seconds))


def _geocode_route(geocoder: GeocodeApi | None, error: Callable[..., JSONResponse]):
    async def geocode(request: Request) -> Response:
        if getattr(request.state, "principal", None) is None:
            return error("unauthorized", 401)
        if geocoder is None:
            return error("tools_unavailable", 503)
        try:
            body = await request.json()
        except (ValueError, RecursionError):
            body = None
        query = body.get("query") if isinstance(body, dict) else None
        language = body.get("language") if isinstance(body, dict) else None
        if not isinstance(query, str) or not isinstance(language, str):
            return error("invalid_parameter", 422)
        try:
            return JSONResponse({"items": await geocoder.search(query, language)})
        except ToolError as refused:
            return error(refused.code, STATUS.get(refused.code, 400))

    return geocode


def _restart_route(
    restart: Callable[[], None] | None,
    restart_available: Callable[[], bool],
    error: Callable[..., JSONResponse],
):
    async def restart_platform(request: Request) -> Response:
        if getattr(request.state, "principal", None) is None:
            return error("unauthorized", 401)
        if restart is None or not restart_available():
            return error("restart_not_supported", 409)

        # the answer goes out first; the platform stops after it was sent. A coroutine, so that
        # the stop is asked for in the event loop thread (a plain function would run in a worker
        # thread, and asyncio.Event.set is not thread safe)
        async def stop() -> None:
            restart()

        return JSONResponse({"restarting": True}, status_code=202, background=BackgroundTask(stop))

    return restart_platform


def _guarded(
    tools: SystemTools | None,
    handler: Callable[[Request, SystemTools], Any],
    error: Callable[..., JSONResponse],
):
    async def run(request: Request) -> Response:
        if getattr(request.state, "principal", None) is None:
            return error("unauthorized", 401)
        if tools is None:
            return error("tools_unavailable", 503)
        try:
            return await handler(request, tools)
        except ToolError as refused:
            return error(refused.code, STATUS.get(refused.code, 400))

    return run


def build_system_routes(
    tools: SystemTools | None,
    error: Callable[..., JSONResponse],
    restart: Callable[[], None] | None = None,
    restart_available: Callable[[], bool] = lambda: False,
    metrics: MetricsApi | None = None,
    geocoder: GeocodeApi | None = None,
    updates: UpdateApi | None = None,
) -> list[Route]:
    async def update_status(request: Request) -> Response:
        if getattr(request.state, "principal", None) is None:
            return error("unauthorized", 401)
        if updates is None:
            return error("tools_unavailable", 503)
        return JSONResponse(updates.status())

    async def reading(request: Request) -> Response:
        if getattr(request.state, "principal", None) is None:
            return error("unauthorized", 401)
        if metrics is None:
            return error("tools_unavailable", 503)
        return JSONResponse(await metrics.read())

    base = f"{API_PREFIX}/system"
    return [
        Route(base, reading, methods=["GET"]),
        Route(f"{base}/update", update_status, methods=["GET"]),
        Route(f"{base}/ports", _guarded(tools, _ports, error), methods=["GET"]),
        Route(f"{base}/listen", _guarded(tools, _listen, error), methods=["POST"]),
        Route(f"{base}/geocode", _geocode_route(geocoder, error), methods=["POST"]),
        Route(
            f"{base}/restart",
            _restart_route(restart, restart_available, error),
            methods=["POST"],
        ),
    ]

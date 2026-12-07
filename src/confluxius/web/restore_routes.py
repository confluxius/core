"""The routes of the restore in the first setup (`/api/v1/restore`).

Like the creation of the first user they answer only to the device itself, and only with the
one-time setup code, which travels in the header `X-Setup-Code` and never in the address. Both
are looked at before a byte of an upload is read. Once a user exists they all refuse.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol

from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from confluxius.core.credentials import AuthError
from confluxius.core.tool_errors import ToolError
from confluxius.web.auth_routes import STATUS as AUTH_STATUS
from confluxius.web.ui_routes import client_may_setup

API_PREFIX = "/api/v1"
CODE_HEADER = "x-setup-code"
MAX_PASSWORD = 1024
STATUS = {
    "restore_busy": 409,
    "restore_nothing": 409,
    "restore_failed": 500,
    "restore_unfinished": 409,
    "too_large": 413,
    "no_space": 507,
    "upload_interrupted": 400,
}


class RestoreApi(Protocol):
    def status(self) -> dict[str, object]: ...

    def reserve_upload(self, length: int | None) -> None: ...

    async def upload(self, chunks: AsyncIterator[bytes]) -> None: ...

    def start_check(self, password: str) -> None: ...

    async def confirm(self) -> None: ...

    async def discard(self) -> None: ...

    def setup_summary(self) -> dict[str, object]: ...


class SetupCodes(Protocol):
    @property
    def available(self) -> bool: ...

    async def require_setup_code(self, code: str) -> None: ...


def _length(request: Request) -> int | None:
    raw = request.headers.get("content-length")
    if raw is None:
        return None
    return int(raw) if raw.isdigit() else None


def _guarded(
    api: RestoreApi | None,
    auth: SetupCodes | None,
    error: Callable[..., JSONResponse],
    handler: Callable[[Request, RestoreApi], Any],
):
    """Only from the device itself and only with the setup code, both before anything else."""

    async def run(request: Request) -> Response:
        if api is None or auth is None or not auth.available:
            return error("restore_unavailable", 503)
        if not client_may_setup(request):
            return error("setup_not_local", AUTH_STATUS["setup_not_local"])
        try:
            await auth.require_setup_code(request.headers.get(CODE_HEADER, ""))
            return await handler(request, api)
        except AuthError as refused:
            return error(refused.code, AUTH_STATUS.get(refused.code, 400))
        except ToolError as refused:
            return error(refused.code, STATUS.get(refused.code, 400))

    return run


async def _password_of(request: Request) -> str | None:
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        return None
    password = body.get("password") if isinstance(body, dict) else None
    if not isinstance(password, str) or not 0 < len(password) <= MAX_PASSWORD:
        return None
    return password


def build_restore_routes(
    api: RestoreApi | None,
    auth: SetupCodes | None,
    error: Callable[..., JSONResponse],
    restart: Callable[[], None] | None = None,
    restart_available: Callable[[], bool] = lambda: False,
) -> list[Route]:
    def can_restart() -> bool:
        return restart is not None and restart_available()

    def answer(service: RestoreApi, status: int = 200) -> JSONResponse:
        body = {**service.status(), "restart_available": can_restart()}
        return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})

    async def read(request: Request, service: RestoreApi) -> Response:
        return answer(service)

    async def upload(request: Request, service: RestoreApi) -> Response:
        service.reserve_upload(_length(request))
        await service.upload(request.stream())
        return answer(service, 201)

    async def check(request: Request, service: RestoreApi) -> Response:
        password = await _password_of(request)
        if password is None:
            return error("invalid_parameter", 422, name="password")
        service.start_check(password)
        return answer(service, 202)

    async def confirm(request: Request, service: RestoreApi) -> Response:
        await service.confirm()
        if not can_restart():
            return JSONResponse({"restarting": False}, status_code=202)

        # the answer goes out first; a coroutine, so that the stop is asked for in the loop
        async def stop() -> None:
            restart()

        return JSONResponse({"restarting": True}, status_code=202, background=BackgroundTask(stop))

    async def discard(request: Request, service: RestoreApi) -> Response:
        await service.discard()
        return Response(status_code=204)

    base = f"{API_PREFIX}/restore"
    return [
        Route(path, _guarded(api, auth, error, handler), methods=[method])
        for method, path, handler in (
            ("GET", base, read),
            ("DELETE", base, discard),
            ("PUT", f"{base}/file", upload),
            ("POST", f"{base}/check", check),
            ("POST", f"{base}/confirm", confirm),
        )
    ]

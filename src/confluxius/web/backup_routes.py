"""The backup routes of the status API: the state and the list for every logged-in user;
run now, download and settings for the operator (see `POLICY`). The work is in
`backup_admin`."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from confluxius.core.credentials import Role
from confluxius.web.config_routes import write_response

API_PREFIX = "/api/v1"
MAX_TARGET = 1024
_KEYS = {"enabled", "time", "keep", "target"}


class BackupApi(Protocol):
    async def read(self, operator: bool) -> dict[str, object]: ...

    def start(self) -> str | None: ...

    def file(self, name: str) -> Path | None: ...

    async def write(self, base_revision: int | None, values: Mapping[str, object]) -> Any: ...


class _Bad(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def parse_settings(body: object) -> tuple[int | None, dict[str, object]]:
    """The base revision and the values of a PUT body in exactly the documented shape; the
    meaning of the values is checked by the configuration."""
    if not isinstance(body, dict) or set(body) - {"base_revision", "values"}:
        raise _Bad("body")
    base = body.get("base_revision")
    if base is not None and (isinstance(base, bool) or not isinstance(base, int) or base < 0):
        raise _Bad("base_revision")
    values = body.get("values")
    if not isinstance(values, dict) or not values or set(values) - _KEYS:
        raise _Bad("values")
    target = values.get("target", "")
    if not isinstance(target, str) or len(target) > MAX_TARGET or "\x00" in target:
        raise _Bad("values.target")
    return base, dict(values)


def _is_operator(request: Request) -> bool:
    """Without any user nothing is enforced, and the socket listens on loopback only."""
    principal = getattr(request.state, "principal", None)
    return principal is None or principal.role.allows(Role.OPERATOR)


def build_backup_routes(api: BackupApi | None, error: Callable[..., JSONResponse]) -> list[Route]:
    def guarded(handler: Callable[[Request, BackupApi], Any]):
        async def run(request: Request) -> Response:
            if api is None:
                return error("backup_unavailable", 503)
            try:
                return await handler(request, api)
            except _Bad as bad:
                return error("invalid_parameter", 422, name=bad.name)

        return run

    async def read(request: Request, service: BackupApi) -> Response:
        return JSONResponse(await service.read(_is_operator(request)))

    async def start(request: Request, service: BackupApi) -> Response:
        refused = service.start()
        if refused is not None:
            return error(refused, 409)
        return JSONResponse({"ok": True}, status_code=202)

    async def write(request: Request, service: BackupApi) -> Response:
        try:
            body = await request.json()
        except (ValueError, RecursionError):
            raise _Bad("body") from None
        base, values = parse_settings(body)
        return write_response(await service.write(base, values), error)

    async def download(request: Request, service: BackupApi) -> Response:
        path = service.file(request.path_params["name"])
        if path is None:
            return error("unknown_backup", 404)
        if not os.access(path, os.R_OK):  # such as a file made by a run as another account
            return error("backup_unreadable", 409)
        return FileResponse(path, filename=path.name, media_type="application/octet-stream")

    base = f"{API_PREFIX}/backups"
    return [
        Route(base, guarded(read), methods=["GET"]),
        Route(base, guarded(start), methods=["POST"]),
        Route(f"{base}/settings", guarded(write), methods=["PUT"]),
        Route(f"{base}/{{name}}", guarded(download), methods=["GET"]),
    ]

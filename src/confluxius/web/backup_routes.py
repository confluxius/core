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
_KEYS = {"enabled", "time", "keep", "target", "remote"}
# the copy to another server: name, type, longest text
_REMOTE = {
    "enabled": (bool, 0),
    "host": (str, 253),
    "port": (int, 0),
    "user": (str, 64),
    "folder": (str, 512),
    "host_key": (str, 4096),
    "auth": (str, 8),
    "password": (str, 1024),  # its own limit is told in words
}
_LOGINS = ("key", "password")


class BackupApi(Protocol):
    async def read(self, operator: bool) -> dict[str, object]: ...

    def start(self) -> str | None: ...

    def file(self, name: str) -> Path | None: ...

    def copy_now(self) -> str | None: ...

    async def scan(self, host: str, port: int) -> tuple[dict[str, str] | None, str | None]: ...

    async def test(self, values: Mapping[str, object]) -> str | None: ...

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
    if "remote" in values:
        values = {**values, "remote": parse_remote(values["remote"], "values.remote", set())}
    return base, dict(values)


def parse_remote(body: object, where: str, needed: set[str]) -> dict[str, object]:
    """The settings of the copy in their documented types; `needed` must all be there."""
    if not isinstance(body, dict) or set(body) - set(_REMOTE) or needed - set(body):
        raise _Bad(where)
    for name, value in body.items():
        if not _fits(name, value):
            raise _Bad(f"{where}.{name}")
    return dict(body)


def _fits(name: str, value: object) -> bool:
    kind, longest = _REMOTE[name]
    if kind is int:
        return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535
    if kind is bool:
        return isinstance(value, bool)
    if name == "auth":
        return value in _LOGINS
    return isinstance(value, str) and len(value) <= longest


def _is_operator(request: Request) -> bool:
    """Without any user nothing is enforced, and the socket listens on loopback only."""
    principal = getattr(request.state, "principal", None)
    return principal is None or principal.role.allows(Role.OPERATOR)


async def _body_of(request: Request) -> object:
    try:
        return await request.json()
    except (ValueError, RecursionError):
        raise _Bad("body") from None


Error = Callable[..., JSONResponse]


def _status(problem: str) -> int:
    return 409 if problem == "backup_copy_busy" else 422


async def _scan(request: Request, service: BackupApi, error: Error) -> Response:
    found = parse_remote(await _body_of(request), "body", {"host", "port"})
    if set(found) - {"host", "port"}:
        raise _Bad("body")
    shown, problem = await service.scan(str(found["host"]).strip(), int(found["port"]))
    if shown is None:
        problem = problem or "copy_failed"
        return error(problem, _status(problem))
    return JSONResponse(shown)


async def _test(request: Request, service: BackupApi, error: Error) -> Response:
    found = parse_remote(await _body_of(request), "body", {"host", "port", "user", "host_key"})
    problem = await service.test(found)
    if problem is not None:
        return error(problem, _status(problem))
    return JSONResponse({"ok": True})


async def _copy_now(request: Request, service: BackupApi, error: Error) -> Response:
    refused = service.copy_now()
    if refused is not None:
        return error(refused, 409)
    return JSONResponse({"ok": True}, status_code=202)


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

    def with_error(handler):
        return lambda request, service: handler(request, service, error)

    base = f"{API_PREFIX}/backups"
    return [
        Route(base, guarded(read), methods=["GET"]),
        Route(base, guarded(start), methods=["POST"]),
        Route(f"{base}/settings", guarded(write), methods=["PUT"]),
        Route(f"{base}/remote/scan", guarded(with_error(_scan)), methods=["POST"]),
        Route(f"{base}/remote/test", guarded(with_error(_test)), methods=["POST"]),
        Route(f"{base}/remote/copy", guarded(with_error(_copy_now)), methods=["POST"]),
        Route(f"{base}/{{name}}", guarded(download), methods=["GET"]),
    ]

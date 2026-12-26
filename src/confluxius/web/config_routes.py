"""The configuration routes of the status API (phase 10a): the master data (name, language,
location, order of the device list) and the list of time zone names. Reading is for every logged-in user, writing for the
operator (see `POLICY`). The work is in `config_service`."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

API_PREFIX = "/api/v1"
MAX_NAME = 80
MAX_KINDS = 256
_KIND = re.compile(r"[a-z][a-z0-9_]{0,63}")
LANGUAGES = ("de", "en")
SECTIONS = frozenset({"name", "language", "location", "device_order"})
LOCATION_DEFAULTS: dict[str, object] = {
    "latitude": None,
    "longitude": None,
    "elevation": 0,
    "timezone": None,
}
STATUS = {
    "stale_revision": 409,
    "section_owned_by_yaml": 409,
    "invalid": 422,
    "content_not_json": 422,
    "load_not_feasible": 422,
    "backup_target_inside_data": 422,
    "backup_target_missing": 422,
    "backup_remote_host_invalid": 422,
    "backup_remote_user_invalid": 422,
    "backup_remote_folder_invalid": 422,
    "backup_remote_host_key_invalid": 422,
    "backup_remote_port_invalid": 422,
    "backup_remote_incomplete": 422,
    "backup_remote_password_invalid": 422,
    "backup_remote_password_needed": 422,
    "config_unavailable": 503,
    "secret_store_unavailable": 503,
}


class ConfigApi(Protocol):
    async def read(self) -> Any: ...

    async def write(self, base_revision: int | None, values: Mapping[str, object]) -> Any: ...

    def timezones(self) -> list[str]: ...


class _Bad(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _name(raw: object) -> str:
    if not isinstance(raw, str) or len(raw) > MAX_NAME:
        raise _Bad("values.name")
    return raw


def _language(raw: object) -> object:
    if raw not in LANGUAGES:
        raise _Bad("values.language")
    return raw


def _location(raw: object) -> dict[str, object]:
    if not isinstance(raw, dict) or not set(raw) <= set(LOCATION_DEFAULTS):
        raise _Bad("values.location")
    merged = {**LOCATION_DEFAULTS, **raw}
    for key in ("latitude", "longitude"):
        if merged[key] is not None and not _is_number(merged[key]):
            raise _Bad(f"values.location.{key}")
    if not _is_number(merged["elevation"]):
        raise _Bad("values.location.elevation")
    if merged["timezone"] is not None and not isinstance(merged["timezone"], str):
        raise _Bad("values.location.timezone")
    return merged


def _device_order(raw: object) -> list[str]:
    """Names of plugins, each once; whether there is a device of a plugin does not matter."""
    if (
        not isinstance(raw, list)
        or len(raw) > MAX_KINDS
        or not all(isinstance(kind, str) and _KIND.fullmatch(kind) for kind in raw)
        or len(set(raw)) != len(raw)
    ):
        raise _Bad("values.device_order")
    return list(raw)


def parse_write(body: object) -> tuple[int | None, dict[str, object]]:
    """The base revision and the values of a PUT body; anything that is not exactly the
    documented shape is `_Bad` (the meaning of the values is checked by the configuration)."""
    if not isinstance(body, dict) or set(body) - {"base_revision", "values"}:
        raise _Bad("body")
    base = body.get("base_revision")
    if base is not None and (isinstance(base, bool) or not isinstance(base, int) or base < 0):
        raise _Bad("base_revision")
    raw = body.get("values")
    if not isinstance(raw, dict) or not raw or set(raw) - SECTIONS:
        raise _Bad("values")
    values: dict[str, object] = {}
    if "name" in raw:
        values["name"] = _name(raw["name"])
    if "language" in raw:
        values["language"] = _language(raw["language"])
    if "location" in raw:
        values["location"] = _location(raw["location"])
    if "device_order" in raw:
        values["device_order"] = _device_order(raw["device_order"])
    return base, values


def write_response(result: Any, error: Callable[..., JSONResponse]) -> Response:
    """The answer to a change of the configuration: the new revision, or the error with the
    findings of the check."""
    if result.ok:
        return JSONResponse(
            {
                "ok": True,
                "revision": result.revision,
                "restart_required": result.restart_required,
            }
        )
    params = {} if result.active is None else {"active": result.active}
    status = STATUS.get(result.code or "", 400)
    failed = error(result.code or "invalid", status, **params)
    payload = json.loads(failed.body)
    payload["issues"] = [
        {
            "path": list(i.path),
            "code": i.code,
            "params": dict(i.params),
            "message": i.message,
            "hint": i.hint,
        }
        for i in result.issues
    ]
    return JSONResponse(payload, status_code=failed.status_code)


def build_config_routes(api: ConfigApi | None, error: Callable[..., JSONResponse]) -> list[Route]:
    def guarded(handler: Callable[[Request, ConfigApi], Any]):
        async def run(request: Request) -> Response:
            if api is None:
                return error("config_unavailable", 503)
            try:
                return await handler(request, api)
            except _Bad as bad:
                return error("invalid_parameter", 422, name=bad.name)

        return run

    async def read(request: Request, service: ConfigApi) -> Response:
        data = await service.read()
        return JSONResponse(
            {
                "revision": data.revision,
                "restart_required": data.restart_required,
                "sections": {
                    name: {"value": s.value, "source": s.source, "editable": s.editable}
                    for name, s in data.sections.items()
                },
            }
        )

    async def write(request: Request, service: ConfigApi) -> Response:
        try:
            body = await request.json()
        except (ValueError, RecursionError):
            raise _Bad("body") from None
        base, values = parse_write(body)
        return write_response(await service.write(base, values), error)

    async def timezones(request: Request, service: ConfigApi) -> Response:
        return JSONResponse({"items": service.timezones()})

    base = f"{API_PREFIX}/config"
    return [
        Route(f"{base}/master", guarded(read), methods=["GET"]),
        Route(f"{base}/master", guarded(write), methods=["PUT"]),
        Route(f"{base}/timezones", guarded(timezones), methods=["GET"]),
    ]

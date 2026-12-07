"""The routes of the automations over HTTP: read the rules with their status, create or
replace, delete, switch on and off. Changing needs an operator, as for control."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from confluxius.web.setup_routes import outcome, release_refusal

API_PREFIX = "/api/v1/automations"


class AutomationsApi(Protocol):
    async def listing(self) -> dict[str, Any]: ...

    async def put(self, rule: Mapping[str, object], base_revision: int | None) -> Any: ...

    async def delete(self, rule_id: str, base_revision: int | None) -> Any: ...

    async def set_enabled(self, rule_id: str, enabled: bool, base_revision: int | None) -> Any: ...


async def _body(request: Request, keys: set[str]) -> dict | None:
    """The JSON body with exactly these keys and a usable `base_revision`, else None."""
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        return None
    if not isinstance(body, dict) or set(body) != keys:
        return None
    base = body["base_revision"]
    if base is not None and (isinstance(base, bool) or not isinstance(base, int) or base < 0):
        return None
    return body


class _Handlers:
    def __init__(self, api: AutomationsApi | None, error: Callable[..., JSONResponse]) -> None:
        self._api = api
        self._error = error

    async def read_all(self, request: Request) -> Response:
        if self._api is None:
            return self._error("config_unavailable", 503)
        return JSONResponse(await self._api.listing())

    async def read_one(self, request: Request) -> Response:
        if self._api is None:
            return self._error("config_unavailable", 503)
        listing = await self._api.listing()
        rule_id = request.path_params["rule_id"]
        found = next((i for i in listing["items"] if i["rule"].get("id") == rule_id), None)
        if found is None:
            return self._error("not_found", 404)
        extra = {"revision": listing["revision"], "from_yaml": listing["from_yaml"]}
        return JSONResponse({**found, **extra})

    async def replace(self, request: Request) -> Response:
        if refused := release_refusal(request, self._error):
            return refused
        if self._api is None:
            return self._error("config_unavailable", 503)
        body = await _body(request, {"base_revision", "rule"})
        rule = None if body is None else body["rule"]
        if body is None or not isinstance(rule, dict):
            return self._error("invalid_parameter", 422, name="body")
        if rule.get("id") != request.path_params["rule_id"]:
            return self._error("invalid_parameter", 422, name="id")
        return outcome(await self._api.put(rule, body["base_revision"]), self._error)

    async def remove(self, request: Request) -> Response:
        if refused := release_refusal(request, self._error):
            return refused
        if self._api is None:
            return self._error("config_unavailable", 503)
        body = await _body(request, {"base_revision"})
        if body is None:
            return self._error("invalid_parameter", 422, name="body")
        result = await self._api.delete(request.path_params["rule_id"], body["base_revision"])
        return outcome(result, self._error)

    async def switch(self, request: Request) -> Response:
        if refused := release_refusal(request, self._error):
            return refused
        if self._api is None:
            return self._error("config_unavailable", 503)
        body = await _body(request, {"base_revision", "enabled"})
        if body is None or not isinstance(body["enabled"], bool):
            return self._error("invalid_parameter", 422, name="body")
        result = await self._api.set_enabled(
            request.path_params["rule_id"], body["enabled"], body["base_revision"]
        )
        return outcome(result, self._error)


def build_automation_routes(
    api: AutomationsApi | None, error: Callable[..., JSONResponse]
) -> list[Route]:
    handlers = _Handlers(api, error)
    return [
        Route(API_PREFIX, handlers.read_all, methods=["GET"]),
        Route(f"{API_PREFIX}/{{rule_id}}", handlers.read_one, methods=["GET"]),
        Route(f"{API_PREFIX}/{{rule_id}}", handlers.replace, methods=["PUT"]),
        Route(f"{API_PREFIX}/{{rule_id}}", handlers.remove, methods=["DELETE"]),
        Route(f"{API_PREFIX}/{{rule_id}}", handlers.switch, methods=["PATCH"]),
    ]

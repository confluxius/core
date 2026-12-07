"""The export targets over HTTP: what there is, and what each of them gets."""

from __future__ import annotations

from collections.abc import Callable

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from confluxius.web.setup_routes import (
    API_PREFIX,
    IntegrationApi,
    _Bad,
    _required_base,
    parse_targets,
    refusal,
)


def build_export_routes(
    api: IntegrationApi | None, error: Callable[..., JSONResponse]
) -> list[Route]:
    async def targets(request: Request) -> Response:
        if api is None:
            return error("config_unavailable", 503)
        revision, items = await api.exports()
        return JSONResponse({"revision": revision, "items": items})

    async def save(request: Request) -> Response:
        if api is None:
            return error("config_unavailable", 503)
        try:
            try:
                body = await request.json()
            except (ValueError, RecursionError):
                raise _Bad("body") from None
            if not isinstance(body, dict) or set(body) != {"base_revision", "targets"}:
                raise _Bad("body")
            base = _required_base(body)
            wanted = parse_targets(body["targets"], "targets")
        except _Bad as bad:
            return error("invalid_parameter", 422, name=bad.name)
        result = await api.set_exports(base, wanted)
        if not result.ok:
            return refusal(result, error)
        return JSONResponse(
            {"ok": True, "revision": result.revision, "restart_required": result.restart_required}
        )

    return [
        Route(f"{API_PREFIX}/exports", targets, methods=["GET"]),
        Route(f"{API_PREFIX}/exports/selection", save, methods=["PUT"]),
    ]

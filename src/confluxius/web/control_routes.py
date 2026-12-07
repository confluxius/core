"""The routes of control over HTTP: the outputs of the devices and the master switch. The
releases of the outputs are changed by `PATCH /api/v1/integrations/{id}`
(`setup_routes`)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from confluxius.web.setup_routes import outcome, release_refusal

API_PREFIX = "/api/v1"

log = logging.getLogger(__name__)


class OutputsApi(Protocol):
    async def list(self, device_uid: str | None = None) -> dict[str, Any]: ...


class SwitchApi(Protocol):
    async def control_info(self) -> dict[str, Any]: ...

    async def set_control_active(self, base_revision: int | None, active: bool) -> Any: ...


class SwitchState(Protocol):
    """What the switch needs while there is no service: off must work even then."""

    @property
    def yaml_owns_switch(self) -> bool: ...

    def block_off(self) -> None: ...


def _unsaved(response: JSONResponse) -> JSONResponse:
    """The failing answer to an off that has taken effect: control is off now, but that is
    not saved, so a restart would switch it on again."""
    payload = {**json.loads(response.body), "control_off_unsaved": True}
    return JSONResponse(payload, status_code=response.status_code)


async def _switch_wish(request: Request) -> tuple[int | None, bool] | str:
    """Base revision and wished state of a PUT body, or the name of what is wrong with it.
    The base must be named; null is the base while there is no version yet."""
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        return "body"
    if not isinstance(body, dict) or set(body) != {"base_revision", "active"}:
        return "body"
    base, active = body["base_revision"], body["active"]
    if base is not None and (isinstance(base, bool) or not isinstance(base, int) or base < 0):
        return "base_revision"
    if not isinstance(active, bool):
        return "active"
    return base, active


def _without_service(
    error: Callable[..., JSONResponse], state: SwitchState | None, active: bool
) -> Response:
    if state is not None and state.yaml_owns_switch:
        return error("section_owned_by_yaml", 409)
    if state is None or active:
        return error("config_unavailable", 503)
    state.block_off()
    return _unsaved(error("config_unavailable", 503))


async def _save_switch(
    control: SwitchApi, error: Callable[..., JSONResponse], base: int | None, active: bool
) -> Response:
    try:
        result = await control.set_control_active(base, active)
    except Exception as failure:
        if active:
            raise
        log.error("saving control as off failed: %s", type(failure).__name__)
        return _unsaved(error("internal_error", 500))
    return outcome(result, error)


def build_control_routes(
    outputs: OutputsApi | None,
    control: SwitchApi | None,
    error: Callable[..., JSONResponse],
    state: SwitchState | None = None,
) -> list[Route]:
    """`control`: the master switch. Without a service its routes answer 503, and an off
    still takes effect through `state`."""

    async def read_switch(request: Request) -> Response:
        if control is None:
            return error("config_unavailable", 503)
        return JSONResponse(await control.control_info())

    async def set_switch(request: Request) -> Response:
        if refused := release_refusal(request, error):
            return refused
        wish = await _switch_wish(request)
        if isinstance(wish, str):
            return error("invalid_parameter", 422, name=wish)
        base, active = wish
        if control is None:
            return _without_service(error, state, active)
        return await _save_switch(control, error, base, active)

    async def listing(request: Request) -> Response:
        if outputs is None:
            return error("config_unavailable", 503)
        return JSONResponse(await outputs.list(request.query_params.get("device")))

    return [
        Route(f"{API_PREFIX}/outputs", listing, methods=["GET"]),
        Route(f"{API_PREFIX}/control", read_switch, methods=["GET"]),
        Route(f"{API_PREFIX}/control", set_switch, methods=["PUT"]),
    ]

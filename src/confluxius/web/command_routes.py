"""The command routes of the status API (phase 8c-2).

A command is a setpoint for a writable entity. Who may send one is decided in two places: the
access guard (`POLICY`) lets only an `operator` through, and the command core checks the role
again as its fourth protection layer. Reading commands needs a login like any other read."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from confluxius.core.commands import (
    Caller,
    CommandEventRecord,
    CommandRecord,
    CommandState,
    CommandsUnavailable,
    Origin,
    Submission,
)
from confluxius.core.credentials import Principal
from confluxius.i18n import Translator
from confluxius.web.serialize import error_body

API_PREFIX = "/api/v1"
MAX_WAIT_SECONDS = 30.0
MAX_LIST = 500
DEFAULT_LIST = 50
MAX_NUMBER_TEXT = 40  # characters of a setpoint
MAX_KEY_TEXT = 128
MAX_ENTITY_TEXT = 200
MAX_DIGITS = 18  # of an id or a limit; more is out of range for the log
MAX_EXPONENT = 30  # a setpoint beyond 1e30 is not a setpoint


class CommandApi(Protocol):
    @property
    def available(self) -> bool: ...

    async def submit(
        self,
        *,
        entity_id: str,
        setpoint: Decimal,
        origin: Origin,
        key: str | None = None,
        caller: Caller | None = None,
    ) -> Submission: ...

    async def get(self, command_id: int) -> CommandRecord: ...

    async def wait(self, command_id: int, timeout: float) -> CommandRecord: ...

    async def list_commands(
        self, *, limit: int, state: CommandState | None = None, entity_id: str | None = None
    ) -> list[CommandRecord]: ...

    async def events(self, command_id: int) -> list[CommandEventRecord]: ...


class _Bad(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def _number(text: str) -> Decimal:
    if len(text) > MAX_NUMBER_TEXT:
        raise ValueError("number too long")
    return Decimal(text)


def _refuse_constant(text: str) -> Any:
    raise ValueError(f"not a number: {text}")


def _plain(value: Decimal) -> str:
    return format(value, "f")


def _setpoint(body: dict) -> Decimal:
    raw = body.get("setpoint")
    try:
        if isinstance(raw, Decimal):
            value = raw
        elif isinstance(raw, str):
            value = _number(raw.strip())
        else:
            raise _Bad("setpoint")
    except (InvalidOperation, ValueError):
        raise _Bad("setpoint") from None
    if not value.is_finite() or abs(value.adjusted()) > MAX_EXPONENT:
        raise _Bad("setpoint")
    return value


def _text(body: dict, name: str, limit: int, *, required: bool) -> str | None:
    value = body.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value or len(value) > limit:
        raise _Bad(name)
    return value


def _command_id(request: Request) -> int:
    text = request.path_params["id"]
    if not (text.isascii() and text.isdigit()):
        raise _Bad("id")
    return int(text) if len(text) <= MAX_DIGITS else 0  # too large to exist: 0 is never an id


def _wait_seconds(request: Request) -> float | None:
    text = request.query_params.get("wait")
    if text is None:
        return None
    try:
        seconds = float(text)
    except ValueError:
        raise _Bad("wait") from None
    if not math.isfinite(seconds) or not 0 < seconds <= MAX_WAIT_SECONDS:
        raise _Bad("wait")
    return seconds


def command_json(record: CommandRecord) -> dict[str, object]:
    return {
        "id": record.id,
        "key": record.key,
        "entity_id": record.entity_id,
        "setpoint": _plain(record.setpoint),
        "origin": record.origin.value,
        "actor": record.actor,
        "state": record.state.value,
        "reason": record.reason,
        "readback": None if record.readback is None else _plain(record.readback),
        "duplicates": record.duplicates,
        "created_at": record.created_at,
    }


def _submission_json(
    submission: Submission, state: CommandState | None = None, reason: str | None = None
) -> dict[str, object]:
    return {
        "id": submission.id,
        "state": (state or submission.state).value,
        "duplicate_of": submission.duplicate_of,
        "reason": reason if state is not None else submission.reason,
        "retry_after": submission.retry_after,
    }


async def _read_body(request: Request) -> dict:
    try:
        body = json.loads(
            await request.body(),
            parse_float=_number,
            parse_int=_number,
            parse_constant=_refuse_constant,
        )
    except (ValueError, RecursionError, InvalidOperation):
        raise _Bad("body") from None
    if not isinstance(body, dict):
        raise _Bad("body")
    return body


def _rejected(submission: Submission, entity_id: str, translator: Translator) -> Response:
    """The answer to a refused command: 503 if the log cannot take it, else 422."""
    reason = submission.reason or "commands_unavailable"
    status = 503 if reason == "commands_unavailable" else 422
    payload = error_body(reason, translator, entity_id=entity_id)
    payload["command"] = _submission_json(submission)
    headers = {}
    if submission.retry_after is not None:
        headers["Retry-After"] = str(math.ceil(submission.retry_after))
    return JSONResponse(payload, status_code=status, headers=headers)


async def _waited(commands: CommandApi, submission: Submission, wait: float) -> Response:
    """The state of an accepted command after waiting up to `wait` seconds. Whatever goes
    wrong now, the answer is 202, so that no client sends it a second time."""
    try:
        record = await commands.wait(submission.id, wait)
    except TimeoutError:
        try:
            record = await commands.get(submission.id)  # still under way: 202 as it stands
        except (KeyError, CommandsUnavailable):
            return JSONResponse(_submission_json(submission), status_code=202)
    except (KeyError, CommandsUnavailable):
        return JSONResponse(_submission_json(submission), status_code=202)
    return JSONResponse(_submission_json(submission, record.state, record.reason), status_code=202)


def _limit(params: Mapping[str, str]) -> int:
    if "limit" not in params:
        return DEFAULT_LIST
    text = params["limit"]
    if not (text.isascii() and text.isdigit()):
        raise _Bad("limit")
    wanted = int(text) if len(text) <= MAX_DIGITS else MAX_LIST
    if wanted < 1:
        raise _Bad("limit")
    return min(wanted, MAX_LIST)


def _state(params: Mapping[str, str]) -> CommandState | None:
    if "state" not in params:
        return None
    try:
        return CommandState(params["state"])
    except ValueError:
        raise _Bad("state") from None


class _Handlers:
    """The handlers of the command routes; `guarded` has checked that commands are there."""

    def __init__(self, error: Callable[..., JSONResponse], translator: Translator) -> None:
        self._error = error
        self._translator = translator

    async def post(self, request: Request, commands: CommandApi) -> Response:
        principal: Principal | None = getattr(request.state, "principal", None)
        if principal is None:
            return self._error("unauthorized", 401)
        body = await _read_body(request)
        entity_id = _text(body, "entity_id", MAX_ENTITY_TEXT, required=True)
        setpoint = _setpoint(body)
        key = _text(body, "key", MAX_KEY_TEXT, required=False)
        wait = _wait_seconds(request)
        assert entity_id is not None
        submission = await commands.submit(
            entity_id=entity_id,
            setpoint=setpoint,
            origin=Origin.USER,
            key=key,
            caller=Caller(principal.token_id, principal.role),
        )
        if submission.state is CommandState.REJECTED:
            return _rejected(submission, entity_id, self._translator)
        if wait is None or submission.id == 0:
            return JSONResponse(_submission_json(submission), status_code=202)
        return await _waited(commands, submission, wait)

    async def listing(self, request: Request, commands: CommandApi) -> Response:
        params = request.query_params
        limit = _limit(params)
        state = _state(params)
        entity_id = params.get("entity_id")
        if entity_id is not None and len(entity_id) > MAX_ENTITY_TEXT:
            raise _Bad("entity_id")
        records = await commands.list_commands(limit=limit, state=state, entity_id=entity_id)
        return JSONResponse({"items": [command_json(r) for r in records]})

    async def one(self, request: Request, commands: CommandApi) -> Response:
        try:
            record = await commands.get(_command_id(request))
        except KeyError:
            return self._error("not_found", 404)
        return JSONResponse(command_json(record))

    async def trail(self, request: Request, commands: CommandApi) -> Response:
        try:
            steps = await commands.events(_command_id(request))
        except KeyError:
            return self._error("not_found", 404)
        return JSONResponse(
            {"items": [{"at": s.at, "state": s.state.value, "reason": s.reason} for s in steps]}
        )


def build_command_routes(
    api: CommandApi | None,
    error: Callable[..., JSONResponse],
    translator: Translator,
) -> list[Route]:
    handlers = _Handlers(error, translator)

    def unavailable() -> JSONResponse | None:
        if api is None or not api.available:
            return error("commands_unavailable", 503)
        return None

    def guarded(handler: Callable[[Request, CommandApi], Any]):
        async def run(request: Request) -> Response:
            if (refusal := unavailable()) is not None:
                return refusal
            assert api is not None
            try:
                return await handler(request, api)
            except _Bad as bad:
                return error("invalid_parameter", 422, name=bad.name)
            except CommandsUnavailable:
                # the log failed at run time: not a server error of the route
                return error("commands_unavailable", 503)

        return run

    base = f"{API_PREFIX}/commands"
    return [
        Route(base, guarded(handlers.post), methods=["POST"]),
        Route(base, guarded(handlers.listing), methods=["GET"]),
        Route(f"{base}/{{id}}", guarded(handlers.one), methods=["GET"]),
        Route(f"{base}/{{id}}/events", guarded(handlers.trail), methods=["GET"]),
    ]

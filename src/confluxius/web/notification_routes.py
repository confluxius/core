"""The routes of the notifications: read, change, send a trial message, find Telegram chats."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from confluxius.core.credentials import Role
from confluxius.web.setup_routes import outcome, refusal

API_PREFIX = "/api/v1/notifications"
_TRIAL_STATUS = {
    "notifications_test_limited": 429,
    "notifications_address_not_allowed": 422,
    "notifications_token_invalid": 422,
    "notifications_telegram_incomplete": 422,
    "notifications_chat_missing": 422,
    "notifications_chat_blocked": 422,
    "notifications_chat_moved": 422,
    "notifications_bot_in_use": 409,
}
_WAYS = {"channel", "ntfy", "telegram"}


class NotificationsApi(Protocol):
    async def read(self, operator: bool) -> dict[str, Any]: ...

    async def write(self, base_revision: int | None, values: Mapping[str, Any]) -> Any: ...

    async def test(self, wanted: Mapping[str, Any]) -> Any: ...

    async def chats(self, token: str | None) -> Any: ...


def _is_operator(request: Request) -> bool:
    """Without any user nothing is enforced, and the socket listens on loopback only."""
    principal = getattr(request.state, "principal", None)
    return principal is None or principal.role.allows(Role.OPERATOR)


async def _body(request: Request, keys: set[str], group: str) -> dict[str, Any] | None:
    """The JSON body with exactly these keys, `group` being an object; else None."""
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        return None
    if not isinstance(body, dict) or set(body) != keys or not isinstance(body[group], dict):
        return None
    base = body.get("base_revision")
    if base is not None and (isinstance(base, bool) or not isinstance(base, int) or base < 0):
        return None
    return body


async def _json(request: Request) -> object:
    try:
        return await request.json()
    except (ValueError, RecursionError):
        return None


def _trial_body(body: object) -> bool:
    """`{ntfy}` (the earlier form) or `{channel, ntfy?, telegram?}`, each way an object."""
    if not isinstance(body, dict) or not body or set(body) - _WAYS:
        return False
    if "channel" not in body and set(body) != {"ntfy"}:
        return False
    return all(isinstance(body[way], dict) for way in ("ntfy", "telegram") if way in body)


Error = Callable[..., JSONResponse]


def _failed(refused: Any, error: Error) -> Response:
    if refused.code == "invalid_parameter":
        return refusal(refused, error)
    return error(refused.code, _TRIAL_STATUS.get(refused.code, 502))


def _chats_body(body: object) -> bool:
    """`{}` or `{token}`, the token a string or null."""
    if not isinstance(body, dict) or set(body) - {"token"}:
        return False
    return isinstance(body.get("token"), str | None)


async def _read(request: Request, service: NotificationsApi, error: Error) -> Response:
    return JSONResponse(await service.read(_is_operator(request)))


async def _write(request: Request, service: NotificationsApi, error: Error) -> Response:
    body = await _body(request, {"base_revision", "settings"}, "settings")
    if body is None:
        return error("invalid_parameter", 422, name="body")
    return outcome(await service.write(body["base_revision"], body["settings"]), error)


async def _trial(request: Request, service: NotificationsApi, error: Error) -> Response:
    body = await _json(request)
    if not _trial_body(body):
        return error("invalid_parameter", 422, name="body")
    refused = await service.test(body if "channel" in body else body["ntfy"])
    return JSONResponse({"ok": True}) if refused is None else _failed(refused, error)


async def _chats(request: Request, service: NotificationsApi, error: Error) -> Response:
    body = await _json(request)
    if not _chats_body(body):
        return error("invalid_parameter", 422, name="body")
    found = await service.chats(body.get("token"))
    return JSONResponse(found) if isinstance(found, dict) else _failed(found, error)


def build_notification_routes(api: NotificationsApi | None, error: Error) -> list[Route]:
    Handler = Callable[[Request, NotificationsApi, Error], Awaitable[Response]]

    def guarded(handler: Handler) -> Callable[[Request], Awaitable[Response]]:
        async def run(request: Request) -> Response:
            if api is None:
                return error("config_unavailable", 503)
            return await handler(request, api, error)

        return run

    return [
        Route(API_PREFIX, guarded(_read), methods=["GET"]),
        Route(API_PREFIX, guarded(_write), methods=["PUT"]),
        Route(f"{API_PREFIX}/test", guarded(_trial), methods=["POST"]),
        Route(f"{API_PREFIX}/telegram/chats", guarded(_chats), methods=["POST"]),
    ]

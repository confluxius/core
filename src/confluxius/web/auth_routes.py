"""The routes under /api/v1/auth: login, logout, one-time setup, users and machine tokens.

The access guard (`access.py`) has already checked the role of a route listed in `POLICY`; the
handlers still require a principal for everything that is not login or setup, because with no
user yet the guard lets every request through and a missing login must never create a user.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from confluxius.core.credentials import AuthError, Principal, Role
from confluxius.web.ui_routes import client_may_setup

API_PREFIX = "/api/v1"

STATUS = {
    "login_invalid": 401,
    "unauthorized": 401,
    "setup_code_invalid": 401,
    "role_forbidden": 403,
    "password_wrong": 403,
    "setup_not_local": 403,
    "unknown_user": 404,
    "unknown_token": 404,
    "user_exists": 409,
    "last_operator": 409,
    "already_set_up": 409,
    "restore_pending": 409,
    "password_too_short": 422,
    "password_unchanged": 422,
    "busy": 503,
    "auth_unavailable": 503,
}


class AuthManager(Protocol):
    @property
    def available(self) -> bool: ...

    async def login(self, name: str, password: str) -> tuple[str, Principal, Any]: ...

    async def logout(self, principal: Principal) -> None: ...

    async def setup(self, code: str, name: str, password: str) -> Principal: ...

    async def create_user(self, name: str, password: str, role: Role) -> None: ...

    async def change_own_password(self, principal: Principal, current: str, new: str) -> None: ...

    async def list_users(self) -> list[Any]: ...

    async def update_user(
        self,
        name: str,
        *,
        role: Role | None = None,
        password: str | None = None,
        disabled: bool | None = None,
    ) -> None: ...

    async def delete_user(self, name: str) -> None: ...

    async def create_token(
        self, role: Role, label: str, expires_in_days: float | None = None, user: str | None = None
    ) -> tuple[str, Any]: ...

    async def list_tokens(self) -> list[Any]: ...

    async def revoke_token(self, token_id: int) -> None: ...


class _BadBody(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def _text(body: dict, name: str, *, required: bool = True) -> str | None:
    value = body.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise _BadBody(name)
    return value


def _role(body: dict, name: str = "role", *, required: bool = True) -> Role | None:
    value = _text(body, name, required=required)
    if value is None:
        return None
    try:
        return Role(value)
    except ValueError:
        raise _BadBody(name) from None


def _user_json(user: Any) -> dict[str, object]:
    return {
        "name": user.name,
        "role": user.role,
        "disabled": user.disabled,
        "created_at": user.created_at,
    }


def _token_json(row: Any, owner: str | None) -> dict[str, object]:
    return {
        "id": row.id,
        "user": owner,
        "role": row.role,
        "label": row.label,
        "created_at": row.created_at,
        "expires_at": row.expires_at,
        "last_used_at": row.last_used_at,
    }


class _Refused(Exception):
    """A handler's refusal with one of the codes of `STATUS`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def _read_body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        raise _BadBody("body") from None
    if not isinstance(body, dict):
        raise _BadBody("body")
    return body


def _principal_of(request: Request) -> Principal | None:
    return getattr(request.state, "principal", None)


def _logged_in(request: Request) -> Principal:
    principal = _principal_of(request)
    if principal is None:
        raise _Refused("unauthorized")
    return principal


def _operator_only(request: Request) -> None:
    if _logged_in(request).role is not Role.OPERATOR:
        raise _Refused("role_forbidden")


async def _login(request: Request, auth: AuthManager, body: dict) -> Response:
    name, password = _text(body, "name"), _text(body, "password")
    token, principal, expires = await auth.login(name or "", password or "")
    return JSONResponse(
        {
            "token": token,
            "role": principal.role.value,
            "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    )


async def _logout(request: Request, auth: AuthManager, body: dict) -> Response:
    await auth.logout(_logged_in(request))
    return Response(status_code=204)


async def _me(request: Request, auth: AuthManager, body: dict) -> Response:
    principal = _logged_in(request)
    return JSONResponse(
        {"name": principal.user, "role": principal.role.value, "token_id": principal.token_id}
    )


async def _password(request: Request, auth: AuthManager, body: dict) -> Response:
    current, new = _text(body, "current"), _text(body, "new")
    await auth.change_own_password(_logged_in(request), current or "", new or "")
    return Response(status_code=204)


async def _setup(request: Request, auth: AuthManager, body: dict) -> Response:
    if not client_may_setup(request):
        raise _Refused("setup_not_local")
    principal = await auth.setup(
        _text(body, "code") or "", _text(body, "name") or "", _text(body, "password") or ""
    )
    return JSONResponse({"role": principal.role.value}, status_code=201)


async def _users_list(request: Request, auth: AuthManager, body: dict) -> Response:
    _operator_only(request)
    return JSONResponse({"items": [_user_json(u) for u in await auth.list_users()]})


async def _users_create(request: Request, auth: AuthManager, body: dict) -> Response:
    _operator_only(request)
    name, password, role = _text(body, "name"), _text(body, "password"), _role(body)
    await auth.create_user(name or "", password or "", role or Role.VIEWER)
    return JSONResponse({"name": name, "role": role.value if role else None}, status_code=201)


async def _users_update(request: Request, auth: AuthManager, body: dict) -> Response:
    _operator_only(request)
    disabled = body.get("disabled")
    if disabled is not None and not isinstance(disabled, bool):
        raise _BadBody("disabled")
    await auth.update_user(
        request.path_params["name"],
        role=_role(body, required=False),
        password=_text(body, "password", required=False),
        disabled=disabled,
    )
    return Response(status_code=204)


async def _users_delete(request: Request, auth: AuthManager, body: dict) -> Response:
    _operator_only(request)
    await auth.delete_user(request.path_params["name"])
    return Response(status_code=204)


async def _tokens_list(request: Request, auth: AuthManager, body: dict) -> Response:
    _operator_only(request)
    names = {u.id: u.name for u in await auth.list_users()}
    rows = await auth.list_tokens()
    return JSONResponse({"items": [_token_json(r, names.get(r.user_id)) for r in rows]})


async def _tokens_create(request: Request, auth: AuthManager, body: dict) -> Response:
    _operator_only(request)
    role, label = _role(body), _text(body, "label", required=False) or ""
    days = body.get("expires_in_days")
    if days is not None and (isinstance(days, bool) or not isinstance(days, int | float)):
        raise _BadBody("expires_in_days")
    if days is not None and not 0 < days <= 3650:
        raise _BadBody("expires_in_days")
    token, row = await auth.create_token(role or Role.VIEWER, label, days)
    reply = _token_json(row, None)
    reply["token"] = token  # shown once; only its hash is stored
    return JSONResponse(reply, status_code=201)


async def _tokens_delete(request: Request, auth: AuthManager, body: dict) -> Response:
    _operator_only(request)
    try:
        token_id = int(request.path_params["id"])
    except ValueError:
        raise _Refused("unknown_token") from None
    await auth.revoke_token(token_id)
    return Response(status_code=204)


def build_auth_routes(
    auth: AuthManager | None,
    error: Callable[..., JSONResponse],
) -> list[Route]:
    def fail(code: str) -> JSONResponse:
        return error(code, STATUS.get(code, 400))

    def guarded(handler: Callable[[Request, AuthManager, dict], Any], *, with_body: bool):
        async def run(request: Request) -> Response:
            if auth is None or not auth.available:
                return fail("auth_unavailable")
            try:
                body = await _read_body(request) if with_body else {}
                return await handler(request, auth, body)
            except _BadBody as bad:
                return error("invalid_parameter", 422, name=bad.name)
            except (AuthError, _Refused) as refused:
                return fail(refused.code)

        return run

    p = f"{API_PREFIX}/auth"
    return [
        Route(f"{p}/login", guarded(_login, with_body=True), methods=["POST"]),
        Route(f"{p}/logout", guarded(_logout, with_body=False), methods=["POST"]),
        Route(f"{p}/me", guarded(_me, with_body=False), methods=["GET"]),
        Route(f"{p}/password", guarded(_password, with_body=True), methods=["POST"]),
        Route(f"{p}/setup", guarded(_setup, with_body=True), methods=["POST"]),
        Route(f"{p}/users", guarded(_users_list, with_body=False), methods=["GET"]),
        Route(f"{p}/users", guarded(_users_create, with_body=True), methods=["POST"]),
        Route(f"{p}/users/{{name}}", guarded(_users_update, with_body=True), methods=["PATCH"]),
        Route(f"{p}/users/{{name}}", guarded(_users_delete, with_body=False), methods=["DELETE"]),
        Route(f"{p}/tokens", guarded(_tokens_list, with_body=False), methods=["GET"]),
        Route(f"{p}/tokens", guarded(_tokens_create, with_body=True), methods=["POST"]),
        Route(f"{p}/tokens/{{id}}", guarded(_tokens_delete, with_body=False), methods=["DELETE"]),
    ]

"""Access control of the status API: the route policy table, the guard that enforces it, and
the decision where the socket may listen.

A route that has no entry in `POLICY` is locked (403 `role_forbidden`) as soon as a login is
required, so a new route cannot be left open by forgetting it. Without a user nothing is
enforced, exactly as before phase 8c.
"""

from __future__ import annotations

import errno
import ipaddress
import socket
from collections.abc import Callable
from typing import Literal, Protocol

from starlette.responses import JSONResponse
from starlette.routing import Match, Route
from starlette.types import ASGIApp, Receive, Scope, Send

from confluxius.core.credentials import Principal, Role
from confluxius.core.diagnostics import is_local_host, is_private_host
from confluxius.i18n import Translator
from confluxius.web.serialize import error_body

API_PREFIX = "/api/v1"
Access = Literal["public", "viewer", "operator", "setup"]

_READ_ROUTES = (
    "/devices",
    "/devices/{uid}",
    "/devices/{uid}/diagnostics",
    "/devices/{uid}/raw-values",
    "/entities",
    "/entities/{entity_id}",
    "/states",
    "/states/{entity_id}",
    "/history/{entity_id}",
    "/statistics/{entity_id}",
    "/balance",
    "/balance/now",
    "/balance/view",
    "/balance/assignment",
    "/balance/closings",
    "/balance/closings/{day}",
    "/battery-candidates",
    "/battery-groups/{instance}",
    "/storages",
    "/storages/curve",
    "/calendar",
    "/plugins",
    "/integrations",
    "/outputs",
    "/control",
    "/automations",
    "/automations/{rule_id}",
    "/logs",
    "/events",
    "/series",
    "/series/{instance}/{name}",
    "/series/{instance}/{name}/versions",
)

POLICY: dict[tuple[str, str], Access] = {
    ("GET", f"{API_PREFIX}/health"): "public",
    ("GET", f"{API_PREFIX}/ui/start"): "public",
    ("POST", f"{API_PREFIX}/auth/login"): "public",
    ("POST", f"{API_PREFIX}/auth/setup"): "setup",
    ("GET", f"{API_PREFIX}/restore"): "setup",
    ("DELETE", f"{API_PREFIX}/restore"): "setup",
    ("PUT", f"{API_PREFIX}/restore/file"): "setup",
    ("POST", f"{API_PREFIX}/restore/check"): "setup",
    ("POST", f"{API_PREFIX}/restore/confirm"): "setup",
    ("GET", f"{API_PREFIX}/config/master"): "viewer",
    ("PUT", f"{API_PREFIX}/config/master"): "operator",
    ("GET", f"{API_PREFIX}/config/timezones"): "viewer",
    ("GET", f"{API_PREFIX}/backups"): "viewer",
    ("POST", f"{API_PREFIX}/backups"): "operator",
    ("PUT", f"{API_PREFIX}/backups/settings"): "operator",
    ("POST", f"{API_PREFIX}/backups/remote/scan"): "operator",
    ("POST", f"{API_PREFIX}/backups/remote/test"): "operator",
    ("POST", f"{API_PREFIX}/backups/remote/copy"): "operator",
    ("GET", f"{API_PREFIX}/backups/{{name}}"): "operator",
    ("GET", f"{API_PREFIX}/system"): "viewer",
    ("GET", f"{API_PREFIX}/system/update"): "viewer",
    ("GET", f"{API_PREFIX}/system/ports"): "operator",
    ("POST", f"{API_PREFIX}/system/listen"): "operator",
    ("POST", f"{API_PREFIX}/system/geocode"): "operator",
    ("POST", f"{API_PREFIX}/system/restart"): "operator",
    ("DELETE", f"{API_PREFIX}/devices/{{uid}}"): "operator",
    ("POST", f"{API_PREFIX}/integrations"): "operator",
    ("GET", f"{API_PREFIX}/integrations/{{id}}"): "viewer",
    ("DELETE", f"{API_PREFIX}/integrations/{{id}}"): "operator",
    ("PATCH", f"{API_PREFIX}/integrations/{{id}}"): "operator",
    ("GET", f"{API_PREFIX}/exports"): "viewer",
    ("PUT", f"{API_PREFIX}/control"): "operator",
    ("PUT", f"{API_PREFIX}/automations/{{rule_id}}"): "operator",
    ("DELETE", f"{API_PREFIX}/automations/{{rule_id}}"): "operator",
    ("PATCH", f"{API_PREFIX}/automations/{{rule_id}}"): "operator",
    ("PUT", f"{API_PREFIX}/exports/selection"): "operator",
    ("PUT", f"{API_PREFIX}/entities/{{entity_id}}/name"): "operator",
    ("GET", f"{API_PREFIX}/notifications"): "viewer",
    ("PUT", f"{API_PREFIX}/notifications"): "operator",
    ("POST", f"{API_PREFIX}/notifications/test"): "operator",
    ("POST", f"{API_PREFIX}/notifications/telegram/chats"): "operator",
    ("GET", f"{API_PREFIX}/setup/plugins"): "viewer",
    ("POST", f"{API_PREFIX}/setup/test"): "operator",
    ("POST", f"{API_PREFIX}/setup/broker/test"): "operator",
    ("POST", f"{API_PREFIX}/setup/broker/listen"): "operator",
    ("POST", f"{API_PREFIX}/setup/multicast/listen"): "operator",
    ("POST", f"{API_PREFIX}/setup/bluetooth/search"): "operator",
    ("POST", f"{API_PREFIX}/setup/submission/capture"): "operator",
    ("POST", f"{API_PREFIX}/setup/submission/check"): "operator",
    ("POST", f"{API_PREFIX}/setup/submission/preview"): "operator",
    ("DELETE", f"{API_PREFIX}/setup/submission/{{draft}}"): "operator",
    ("GET", f"{API_PREFIX}/setup/resources"): "operator",
    ("POST", f"{API_PREFIX}/setup/profile-check"): "operator",
    ("GET", f"{API_PREFIX}/setup/catalog"): "viewer",
    ("POST", f"{API_PREFIX}/setup/check"): "operator",
    ("POST", f"{API_PREFIX}/commands"): "operator",
    ("GET", f"{API_PREFIX}/commands"): "viewer",
    ("GET", f"{API_PREFIX}/commands/{{id}}"): "viewer",
    ("GET", f"{API_PREFIX}/commands/{{id}}/events"): "viewer",
    ("POST", f"{API_PREFIX}/auth/logout"): "viewer",
    ("GET", f"{API_PREFIX}/auth/me"): "viewer",
    ("POST", f"{API_PREFIX}/auth/password"): "viewer",
    ("GET", f"{API_PREFIX}/auth/users"): "operator",
    ("POST", f"{API_PREFIX}/auth/users"): "operator",
    ("PATCH", f"{API_PREFIX}/auth/users/{{name}}"): "operator",
    ("DELETE", f"{API_PREFIX}/auth/users/{{name}}"): "operator",
    ("GET", f"{API_PREFIX}/auth/tokens"): "operator",
    ("POST", f"{API_PREFIX}/auth/tokens"): "operator",
    ("DELETE", f"{API_PREFIX}/auth/tokens/{{id}}"): "operator",
    **{("GET", f"{API_PREFIX}{path}"): "viewer" for path in _READ_ROUTES},
}


class AuthGate(Protocol):
    @property
    def enforcing(self) -> bool: ...

    @property
    def available(self) -> bool: ...

    def authenticate(self, token: str) -> Principal | None: ...

    def is_live(self, token_id: int) -> bool: ...


def _can_bind(host: str) -> bool:
    """Whether this machine has the address: binding to it with a free port works. Only a missing
    address says no; any other failure is left to the real start, which reports it."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.bind((host, 0))
    except OSError as error:
        return error.errno != errno.EADDRNOTAVAIL
    return True


def present_host(host: str, *, can_bind: Callable[[str], bool] = _can_bind) -> str:
    """The host to listen on: a literal address this machine does not have, such as one a backup
    of another device brought along or one whose network is not up yet, would leave the interface
    unreachable; then all addresses, as a new installation listens. Names, loopback and the
    unspecified addresses stay."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if address.is_unspecified or address.is_loopback or can_bind(host):
        return host
    return "::" if address.version == 6 else "0.0.0.0"


def effective_bind(
    configured_host: str, *, has_users: bool, setup_from_network: bool = False
) -> tuple[str, bool]:
    """(the host the socket listens on, whether that is a network binding). A host that is not
    a loopback address needs a user; without one the socket listens on 127.0.0.1 only, unless the
    setup from the network was asked for (then only the setup is served, see
    `SetupOnlyMiddleware`)."""
    if is_local_host(configured_host):
        return configured_host, False
    if has_users or setup_from_network:
        return configured_host, True
    return "127.0.0.1", False


def bearer_token(headers: dict[bytes, bytes]) -> str | None:
    value = headers.get(b"authorization", b"").decode("latin-1").strip()
    scheme, _, token = value.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def _route_of(scope: Scope) -> str | None:
    """The path pattern of the route that answers this request (None: no route, or a method
    the route does not take; the router answers 404/405 itself)."""
    app = scope.get("app")
    for route in getattr(app, "routes", ()):
        if isinstance(route, Route):
            match, _ = route.matches(scope)
            if match is Match.FULL:
                return route.path
    return None


_FORWARD = (b"x-forwarded-for", b"forwarded", b"x-real-ip")
#: What a platform without a user serves to the network while the first setup is open.
SETUP_ROUTES = frozenset(
    {("GET", f"{API_PREFIX}/ui/start")}
    | {key for key, access in POLICY.items() if access == "setup"}
)


class SetupOnlyMiddleware:
    """Pure ASGI. While no user exists, the network sees the setup and nothing else: the page
    itself, `ui/start`, the first user and the restore, and only from a home network address
    without forwarding headers. Sits in front of `AccessMiddleware` and ends by itself with the
    first user (the gate then enforces the login)."""

    def __init__(self, app: ASGIApp, gate: AuthGate, translator: Translator) -> None:
        self.app = app
        self.gate = gate
        self.translator = translator

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or self.gate.enforcing:
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        peer = client[0] if client else ""
        headers = dict(scope.get("headers", []))
        if any(name in headers for name in _FORWARD) or not is_private_host(peer):
            await self._refuse(scope, receive, send, "setup_not_local")
            return
        path, method = scope["path"], "GET" if scope["method"] == "HEAD" else scope["method"]
        if path.startswith(f"{API_PREFIX}/") and (method, path) not in SETUP_ROUTES:
            await self._refuse(scope, receive, send, "setup_only")
            return
        scope.setdefault("state", {})["setup_network_ok"] = True
        await self.app(scope, receive, send)

    async def _refuse(self, scope: Scope, receive: Receive, send: Send, code: str) -> None:
        response = JSONResponse(error_body(code, self.translator), status_code=403)
        try:
            await response(scope, receive, send)
        except Exception:  # noqa: BLE001, S110 - the client may be gone
            pass


class AccessMiddleware:
    """Pure ASGI. Sits inside `GuardMiddleware` (Host check, last-resort 500)."""

    def __init__(self, app: ASGIApp, gate: AuthGate, translator: Translator) -> None:
        self.app = app
        self.gate = gate
        self.translator = translator

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        pattern = _route_of(scope)
        if pattern is None or not self.gate.enforcing:
            await self.app(scope, receive, send)
            return
        method = "GET" if scope["method"] == "HEAD" else scope["method"]
        access = POLICY.get((method, pattern))
        headers = dict(scope.get("headers", []))
        token = bearer_token(headers)
        principal = None if token is None else self.gate.authenticate(token)
        if principal is not None:
            scope.setdefault("state", {})["principal"] = principal
        if access == "public" or access == "setup":
            await self.app(scope, receive, send)
            return
        if access is None:
            await self._refuse(scope, receive, send, 403, "role_forbidden")
            return
        if principal is None:
            await self._refuse(scope, receive, send, 401, "unauthorized", bearer=True)
            return
        if not principal.role.allows(Role(access)):
            await self._refuse(scope, receive, send, 403, "role_forbidden")
            return
        await self.app(scope, receive, send)

    async def _refuse(
        self, scope: Scope, receive: Receive, send: Send, status: int, code: str, *, bearer=False
    ) -> None:
        response = JSONResponse(
            error_body(code, self.translator),
            status_code=status,
            headers={"WWW-Authenticate": "Bearer"} if bearer else None,
        )
        try:
            await response(scope, receive, send)
        except Exception:  # noqa: BLE001, S110 - the client may be gone
            pass

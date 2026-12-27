"""Two limits in front of the routes (security audit of 21.12.2026, M-1, L-1, L-2).

`BodyLimitMiddleware` refuses a request body over `MAX_BODY` with 413 before the route reads
it, whether its length is declared or not: the routes read a body whole into memory. The upload
of a restore has its own limit and is left out.

`AttemptMiddleware` counts the attempts at a password or a setup code per client (`client_key`). A
right one gives its attempt back, so only wrong ones use up the bucket; a full bucket answers
429 before the password is checked. That keeps the one password derivation of the platform
free for others, and makes guessing slow.
"""

from __future__ import annotations

import ipaddress
import math
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from confluxius.i18n import Translator
from confluxius.web.serialize import error_body

API_PREFIX = "/api/v1"
MAX_BODY = 1024 * 1024
#: Routes that take more than MAX_BODY and keep their own limit.
BODY_EXEMPT = frozenset({("PUT", f"{API_PREFIX}/restore/file")})

ATTEMPTS_BURST = 10
ATTEMPTS_REFILL_SECONDS = 30.0
MAX_CLIENTS = 4096
#: Routes that check a password or a setup code.
ATTEMPT_ROUTES = frozenset(
    {
        ("POST", f"{API_PREFIX}/auth/login"),
        ("POST", f"{API_PREFIX}/auth/setup"),
        ("POST", f"{API_PREFIX}/auth/password"),
        ("GET", f"{API_PREFIX}/restore"),
        ("DELETE", f"{API_PREFIX}/restore"),
        ("PUT", f"{API_PREFIX}/restore/file"),
        ("POST", f"{API_PREFIX}/restore/check"),
        ("POST", f"{API_PREFIX}/restore/confirm"),
    }
)


async def _answer(
    scope: Scope,
    receive: Receive,
    send: Send,
    translator: Translator,
    status: int,
    code: str,
    headers: dict[str, str] | None = None,
    **params: object,
) -> None:
    response = JSONResponse(
        error_body(code, translator, **params), status_code=status, headers=headers
    )
    try:
        await response(scope, receive, send)
    except Exception:  # noqa: BLE001, S110 - the client may be gone
        pass


def client_key(address: str) -> str:
    """The client as a limit counts it: an IPv6 address by its /64 network, since one device can
    take any address in it; an IPv4 address (also written as IPv6) as it is."""
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(parsed, ipaddress.IPv4Address):
        return address
    if parsed.ipv4_mapped is not None:
        return str(parsed.ipv4_mapped)
    if parsed.is_loopback:
        return address
    return f"{ipaddress.IPv6Address(int(parsed) >> 64 << 64)}/64"


def _method(scope: Scope) -> str:
    return "GET" if scope["method"] == "HEAD" else scope["method"]


# ---- the size of a body ---------------------------------------------------------------------


class _TooLarge(Exception):
    pass


class BodyLimitMiddleware:
    """Pure ASGI. Sits right inside `GuardMiddleware`."""

    def __init__(self, app: ASGIApp, translator: Translator, limit: int = MAX_BODY) -> None:
        self.app = app
        self.translator = translator
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (_method(scope), scope["path"]) in BODY_EXEMPT:
            await self.app(scope, receive, send)
            return
        declared = dict(scope.get("headers", [])).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > self.limit:
            await _answer(scope, receive, send, self.translator, 413, "body_too_large")
            return
        seen = 0
        started = False

        async def counted() -> Message:
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > self.limit:
                raise _TooLarge
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted, tracking_send)
        except _TooLarge:
            if not started:
                await _answer(scope, receive, send, self.translator, 413, "body_too_large")


# ---- attempts at a password -----------------------------------------------------------------


@dataclass(slots=True)
class _Bucket:
    tokens: float
    stamp: float


class AttemptLimiter:
    """A token bucket per client: `capacity` attempts, one more every
    `refill_seconds`. At most `max_clients` addresses are remembered; when one more comes,
    full buckets go first (they hold nothing), then the oldest."""

    def __init__(
        self,
        capacity: int = ATTEMPTS_BURST,
        refill_seconds: float = ATTEMPTS_REFILL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        max_clients: int = MAX_CLIENTS,
    ) -> None:
        self.capacity = capacity
        self.refill_seconds = refill_seconds
        self.clock = clock
        self.max_clients = max_clients
        self._buckets: OrderedDict[str, _Bucket] = OrderedDict()

    def __len__(self) -> int:
        return len(self._buckets)

    def _current(self, key: str, now: float) -> _Bucket:
        bucket = self._buckets.get(key)
        if bucket is None:
            self._make_room(now)
            bucket = self._buckets[key] = _Bucket(float(self.capacity), now)
        else:
            gained = (now - bucket.stamp) / self.refill_seconds
            bucket.tokens = min(float(self.capacity), bucket.tokens + gained)
            bucket.stamp = now
            self._buckets.move_to_end(key)
        return bucket

    def _make_room(self, now: float) -> None:
        if len(self._buckets) < self.max_clients:
            return
        for key, bucket in list(self._buckets.items()):
            if bucket.tokens + (now - bucket.stamp) / self.refill_seconds >= self.capacity:
                del self._buckets[key]
        while len(self._buckets) >= self.max_clients:
            self._buckets.popitem(last=False)

    def take(self, key: str) -> float | None:
        """None: the attempt may go ahead (and is counted); else the seconds until one may."""
        now = self.clock()
        bucket = self._current(key, now)
        if bucket.tokens >= 1.0:
            bucket.tokens -= 1.0
            return None
        return (1.0 - bucket.tokens) * self.refill_seconds

    def refund(self, key: str) -> None:
        """Give back the attempt of a request that succeeded."""
        bucket = self._buckets.get(key)
        if bucket is not None:
            bucket.tokens = min(float(self.capacity), bucket.tokens + 1.0)


class AttemptMiddleware:
    """Pure ASGI. Counts the requests of `ATTEMPT_ROUTES` per client; an answer
    below 400 gives the attempt back."""

    def __init__(
        self, app: ASGIApp, translator: Translator, limiter: AttemptLimiter | None = None
    ) -> None:
        self.app = app
        self.translator = translator
        self.limiter = limiter if limiter is not None else AttemptLimiter()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (_method(scope), scope["path"]) not in ATTEMPT_ROUTES:
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        key = client_key(client[0]) if client else ""
        wait = self.limiter.take(key)
        if wait is not None:
            seconds = max(1, math.ceil(wait))
            await _answer(
                scope,
                receive,
                send,
                self.translator,
                429,
                "too_many_attempts",
                headers={"Retry-After": str(seconds)},
                seconds=seconds,
            )
            return
        status = 500

        async def watching_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, watching_send)
        finally:
            if status < 400:
                self.limiter.refund(key)

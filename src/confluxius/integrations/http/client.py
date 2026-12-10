"""HTTP/1.1 client: one request per call over a `Link`, with login, cookies and limits.

No text of an h11 exception, no URL, header, body or credential reaches an exception
message: every h11 error is turned into a flag and raised outside of its `except` block."""

from __future__ import annotations

import secrets
import time
from collections.abc import Mapping, Sequence
from datetime import UTC
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode

import h11

from confluxius.integrations.http.auth import (
    Challenge,
    basic_header,
    digest_header,
    parse_challenge,
)
from confluxius.plugin_api import CommunicationError, HttpResponse, Link

MAX_BODY_BYTES = 1_048_576
MAX_HEADER_BYTES = 16_384
MAX_HEADER_LINES = 100
MAX_COOKIES = 32

_MEMO_KEY = "http.session"
_IDEMPOTENT = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})
_WITH_LENGTH = frozenset({"POST", "PUT", "PATCH"})  # sent with Content-Length even if empty


class _Session:
    """What a connection remembers between requests; lives in `link.memo`."""

    __slots__ = ("challenge", "cookies", "nc")

    def __init__(self) -> None:
        self.cookies: dict[str, str] = {}
        self.challenge: Challenge | None = None
        self.nc = 0

    def store_cookies(self, lines: Sequence[str]) -> None:
        for line in lines:
            first, *attributes = line.split(";")
            name, separator, value = first.partition("=")
            name = name.strip()
            if not separator or not name:
                continue
            self.cookies.pop(name, None)  # an update moves the cookie to the newest position
            if _expires_now(attributes):
                continue
            self.cookies[name] = value.strip()
            while len(self.cookies) > MAX_COOKIES:
                del self.cookies[next(iter(self.cookies))]


def _expires_now(attributes: Sequence[str]) -> bool:
    """Whether the cookie is deleted: `Max-Age` of 0 or less, else (Max-Age comes first) an
    `Expires` that has passed, as a device sends at a logout (01 Jan 1970)."""
    found: dict[str, str] = {}
    for attribute in attributes:
        name, _, value = attribute.partition("=")
        found.setdefault(name.strip().lower(), value.strip())
    max_age = found.get("max-age")
    if max_age is not None and max_age.lstrip("-").isdigit():
        return int(max_age) <= 0
    expires = found.get("expires")
    return expires is not None and _passed(expires)


def _passed(date: str) -> bool:
    """Whether an HTTP date lies in the past; an unreadable one keeps the cookie."""
    try:
        when = parsedate_to_datetime(date.replace("-", " "))
    except (TypeError, ValueError, IndexError, OverflowError):
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.timestamp() <= time.time()


def _frame_error(reason: str) -> CommunicationError:
    return CommunicationError("frame_error", reason=reason)


class HttpClient:
    """Sends requests through the link of one transaction and returns complete responses.

    Redirects are not followed. A 401 with a Basic or Digest challenge is answered once
    with the credentials of the resource, if it has any."""

    def __init__(self, link: Link) -> None:
        self._link = link

    @property
    def has_credentials(self) -> bool:
        return self._link.credentials is not None

    async def get(
        self,
        path: str,
        *,
        query: Mapping[str, str] | None = None,
        headers: Sequence[tuple[str, str]] = (),
        once: bool = False,
    ) -> HttpResponse:
        return await self.request("GET", path, query=query, headers=headers, once=once)

    async def request(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, str] | None = None,
        headers: Sequence[tuple[str, str]] = (),
        body: bytes = b"",
        once: bool = False,
    ) -> HttpResponse:
        """`once=True`: never send again after `connection_closed`, whatever the method.
        The answer to a 401 challenge is still sent once, and not repeated either."""
        if not path.startswith("/"):
            raise ValueError("path must start with '/'")
        target = f"{path}?{urlencode(query)}" if query else path
        session = self._session()
        credentials = self._link.credentials

        result = await self._exchange(session, method, target, headers, body, once)
        if result.status != 401 or credentials is None:
            return result
        challenge = parse_challenge(result.header_values("www-authenticate"))
        if challenge is None:
            session.challenge = None
            return result
        previous = session.challenge
        if previous is None or (previous.scheme, previous.nonce) != (
            challenge.scheme,
            challenge.nonce,
        ):
            session.nc = 0
        session.challenge = challenge
        result = await self._exchange(session, method, target, headers, body, once)
        if result.status == 401:
            session.challenge = None
        return result

    def _session(self) -> _Session:
        session = self._link.memo.get(_MEMO_KEY)
        if not isinstance(session, _Session):
            session = _Session()
            self._link.memo[_MEMO_KEY] = session
        return session

    def _authorization(self, session: _Session, method: str, target: str) -> str | None:
        credentials = self._link.credentials
        challenge = session.challenge
        if credentials is None or challenge is None:
            return None
        if challenge.scheme == "basic":
            return basic_header(credentials)
        session.nc += 1
        return digest_header(
            challenge, credentials, method, target, session.nc, secrets.token_hex(8)
        )

    async def _exchange(
        self,
        session: _Session,
        method: str,
        target: str,
        headers: Sequence[tuple[str, str]],
        body: bytes,
        once: bool,
    ) -> HttpResponse:
        """Send once; send once more if an idempotent request met a closed connection
        (never with `once`)."""
        for attempt in (0, 1):
            try:
                result = await self._once(session, method, target, headers, body)
            except CommunicationError as error:
                if (
                    error.code != "connection_closed"
                    or attempt
                    or once
                    or method.upper() not in _IDEMPOTENT
                ):
                    raise
            else:
                session.store_cookies(result.header_values("set-cookie"))
                return result
        raise AssertionError("unreachable")

    async def _once(
        self,
        session: _Session,
        method: str,
        target: str,
        headers: Sequence[tuple[str, str]],
        body: bytes,
    ) -> HttpResponse:
        connection = h11.Connection(h11.CLIENT, max_incomplete_event_size=MAX_HEADER_BYTES)
        data = self._encode(connection, session, method, target, headers, body)
        await self._link.send(data)
        return await self._read(connection, method)

    def _encode(
        self,
        connection: h11.Connection,
        session: _Session,
        method: str,
        target: str,
        headers: Sequence[tuple[str, str]],
        body: bytes,
    ) -> bytes:
        lines = [("Host", self._link.peer), ("User-Agent", "confluxius"), *headers]
        if body or method.upper() in _WITH_LENGTH:
            lines.append(("Content-Length", str(len(body))))
        if session.cookies:
            lines.append(("Cookie", "; ".join(f"{k}={v}" for k, v in session.cookies.items())))
        authorization = self._authorization(session, method, target)
        if authorization is not None:
            lines.append(("Authorization", authorization))
        valid = True
        data = b""
        try:
            raw = [(name.encode("latin-1"), value.encode("latin-1")) for name, value in lines]
            data = connection.send(
                h11.Request(
                    method=method.encode("latin-1"), target=target.encode("latin-1"), headers=raw
                )
            )
            if body:
                data += connection.send(h11.Data(data=body)) or b""
            data += connection.send(h11.EndOfMessage()) or b""
        except (h11.ProtocolError, UnicodeError):
            valid = False
        if not valid:
            raise ValueError("invalid request")
        return data

    async def _receive_into(self, connection: h11.Connection, seen: bool) -> bool:
        """Feed the connection with the next chunk; True when the peer closed the connection
        after the first byte (an end of the data, not a failure)."""
        try:
            chunk = await self._link.receive_some()
        except CommunicationError as error:
            if error.code != "connection_closed" or not seen:
                raise
            chunk = b""
            closed = True
        else:
            closed = False
        connection.receive_data(chunk)
        return closed

    async def _read(self, connection: h11.Connection, method: str) -> HttpResponse:
        got = _Gathered(method)
        seen = False  # a byte of the response arrived
        closed = False  # the peer closed the connection after the first byte
        while True:
            try:
                event = connection.next_event()
            except h11.ProtocolError as error:
                got.failure = _protocol_failure(error)
                break
            if event is h11.NEED_DATA:
                if closed:
                    got.failure = "http"
                    break
                closed = await self._receive_into(connection, seen)
                seen = True
            elif got.take(event):
                break
        return self._finish(connection, got)

    def _finish(self, connection: h11.Connection, got: _Gathered) -> HttpResponse:
        """The response, or the error of a failed one; a connection that is not cleanly at its
        end is reset."""
        if got.failure or connection.their_state is not h11.DONE or connection.trailing_data[0]:
            self._link.reset()
        if got.failure == "large":
            raise CommunicationError("response_too_large")
        if got.failure:
            raise _frame_error(got.failure)
        return HttpResponse(
            status=got.status, reason=got.reason, headers=got.received, body=bytes(got.body)
        )


def _protocol_failure(error: h11.ProtocolError) -> str:
    return "large" if getattr(error, "error_status_hint", None) == 431 else "http"


class _Gathered:
    """What `_read` has gathered from the events of one response."""

    def __init__(self, method: str) -> None:
        self.method = method
        self.status = 0
        self.reason = ""
        self.received: tuple[tuple[str, str], ...] = ()
        self.body = bytearray()
        self.failure = ""

    def take(self, event: object) -> bool:
        """Note one event; True when the response ends here (complete or failed)."""
        if isinstance(event, h11.InformationalResponse):
            return False
        if isinstance(event, h11.Response):
            self.status = event.status_code
            self.reason = event.reason.decode("latin-1")
            self.received = tuple(
                (k.decode("latin-1"), v.decode("latin-1")) for k, v in event.headers
            )
            self.failure = _check_head(self.received, self.status, self.method)
            return bool(self.failure)
        if isinstance(event, h11.Data):
            self.body += event.data
            if len(self.body) > MAX_BODY_BYTES:
                self.failure = "large"
                return True
            return False
        if isinstance(event, h11.EndOfMessage):
            return True
        self.failure = "http"
        return True


def _check_head(headers: tuple[tuple[str, str], ...], status: int, method: str) -> str:
    """Empty if the head is acceptable, else the failure kind ("large", "encoding")."""
    # h11 limits only an incomplete head; a complete one that arrived in one piece is
    # measured here (status line and separators counted roughly)
    head_bytes = sum(len(name) + len(value) + 4 for name, value in headers)
    if len(headers) > MAX_HEADER_LINES or head_bytes > MAX_HEADER_BYTES:
        return "large"
    if method.upper() == "HEAD" or status in (204, 304):
        return ""
    for name, value in headers:
        if name == "content-length" and value.strip().isdigit():
            if int(value) > MAX_BODY_BYTES:
                return "large"
        elif name == "content-encoding" and value.strip().lower() not in ("", "identity"):
            return "encoding"
    return ""

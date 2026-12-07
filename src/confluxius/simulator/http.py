"""HTTP/1.1 device on h11: status and download paths, Basic or Digest login, a cookie login,
connections that close after k answers and endless chunked answers."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import secrets
import ssl
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import h11
import yaml

from confluxius.integrations.http.auth import _challenges

_NONCE_REQUESTS = 100  # the digest nonce changes after this many requests
_REALM = "confluxius-sim"
_STATUS_PATH = "/status"
_JSON = "application/json"
_CHUNK = b"x" * 4096
_BIG_LIMIT = 64 * 1024 * 1024


class HttpDevice:
    """A small device with `/status`, `/big?bytes=N` and `POST /login`.

    `requests` counts every request received, `connections` every accepted connection."""

    def __init__(
        self,
        *,
        auth: str = "none",
        username: str = "admin",
        password: str = "secret",
        close_after: int = 0,
        delay: float = 0.0,
        chunked: bool = False,
        endless: bool = False,
        cookie_login: bool = False,
        routes: Mapping[str, bytes] | None = None,
        drop_paths: frozenset[str] = frozenset(),
        slow_paths: Mapping[str, float] | None = None,
    ) -> None:
        if auth not in ("none", "basic", "digest"):
            raise ValueError("auth must be none, basic or digest")
        self.auth = auth
        self.username = username
        self.password = password
        self.close_after = close_after
        self.delay = delay
        self.chunked = chunked
        self.endless = endless
        self.cookie_login = cookie_login
        self.routes = dict(routes or {})
        self.drop_paths = frozenset(drop_paths)
        self.slow_paths = dict(slow_paths or {})
        self.requests = 0
        self.paths: list[str] = []
        self.connections = 0
        self._status_requests = 0
        self._sessions: set[str] = set()
        self._writers: set[asyncio.StreamWriter] = set()

    async def serve(
        self, host: str, port: int, *, ssl: ssl.SSLContext | None = None
    ) -> asyncio.Server:
        return await asyncio.start_server(self._handle, host, port, ssl=ssl)

    def drop_connections(self) -> None:
        """Close every open connection from the server side."""
        for writer in tuple(self._writers):
            writer.close()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self._writers.add(writer)
        try:
            await self._serve_connection(reader, writer)
        except (OSError, h11.ProtocolError, asyncio.CancelledError):
            pass
        finally:
            self._writers.discard(writer)
            with contextlib.suppress(Exception):
                writer.close()

    async def _serve_request(
        self, connection: h11.Connection, writer: asyncio.StreamWriter, request: h11.Request
    ) -> bool:
        """Answer one request; True when it is dropped without an answer."""
        self.requests += 1
        path = urlsplit(request.target.decode("latin-1")).path
        self.paths.append(path)
        if path in self.drop_paths:
            return True  # the whole request arrived: closed without an answer
        if self.delay:
            await asyncio.sleep(self.delay)
        if path in self.slow_paths:
            await asyncio.sleep(self.slow_paths[path])
        await self._respond(connection, writer, request)
        return False

    def _must_close(self, connection: h11.Connection, answered: int) -> bool:
        if self.close_after and answered >= self.close_after:
            return True  # closed without a "Connection: close" header
        return connection.our_state is h11.MUST_CLOSE

    async def _serve_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        connection = h11.Connection(h11.SERVER)
        request: h11.Request | None = None
        answered = 0
        while True:
            event = connection.next_event()
            if event is h11.NEED_DATA:
                connection.receive_data(await reader.read(65536))
            elif isinstance(event, h11.Request):
                request = event
            elif isinstance(event, h11.EndOfMessage) and request is not None:
                if await self._serve_request(connection, writer, request):
                    return
                request = None
                answered += 1
                if self._must_close(connection, answered):
                    return
                connection.start_next_cycle()
            elif isinstance(event, h11.ConnectionClosed):
                return

    async def _respond(
        self, connection: h11.Connection, writer: asyncio.StreamWriter, request: h11.Request
    ) -> None:
        method = request.method.decode("ascii")
        target = urlsplit(request.target.decode("latin-1"))
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in request.headers}
        extra: list[tuple[str, str]] = []

        denied = self._check_login(method, target.path, headers)
        if denied is not None:
            status, extra, body = denied
        elif target.path == "/login" and method == "POST":
            token = secrets.token_hex(8)
            self._sessions.add(token)
            status, extra, body = 200, [("Set-Cookie", f"sid={token}; Path=/")], b"{}"
        elif target.path == _STATUS_PATH and method == "GET" and _STATUS_PATH not in self.routes:
            self._status_requests += 1
            n = self._status_requests
            status, body = 200, json.dumps({"counter": n, "power_w": 1000 + n}).encode()
            extra = [("Content-Type", _JSON)]
            if self.endless:
                await self._send_endless(connection, writer)
                return
        elif target.path == "/big" and method == "GET":
            size = _int(parse_qs(target.query).get("bytes", ["0"])[0])
            status, body = 200, b"x" * max(0, min(size, _BIG_LIMIT))
        elif method == "GET" and target.path in self.routes:
            status, body = 200, self.routes[target.path]
            extra = [("Content-Type", _JSON)]
        elif target.path in self.slow_paths:  # a path without a route: answered after the wait
            status, body = 200, b"{}"
            extra = [("Content-Type", _JSON)]
        else:
            status, body = (
                (404 if target.path not in (_STATUS_PATH, "/big", "/login") else 405),
                b"",
            )
        await self._send(connection, writer, status, extra, body)

    def _check_login(
        self, method: str, path: str, headers: dict[str, str]
    ) -> tuple[int, list[tuple[str, str]], bytes] | None:
        if self.auth == "basic":
            expected = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
            given = headers.get("authorization", "")
            if not hmac.compare_digest(given, f"Basic {expected}"):
                return 401, [("WWW-Authenticate", f'Basic realm="{_REALM}"')], b""
        elif self.auth == "digest":
            denied = self._check_digest(method, headers.get("authorization", ""))
            if denied is not None:
                return denied
        cookies = _cookie_values(headers.get("cookie", ""))
        if (
            self.cookie_login
            and path in (_STATUS_PATH, "/big")
            and not any(sid in self._sessions for sid in cookies)
        ):
            return 401, [], b""  # no challenge: the client has to log in on its own
        return None

    def _nonce(self) -> str:
        return f"nonce-{(self.requests - 1) // _NONCE_REQUESTS}"

    def _check_digest(
        self, method: str, authorization: str
    ) -> tuple[int, list[tuple[str, str]], bytes] | None:
        nonce = self._nonce()

        def challenge(stale: bool) -> tuple[int, list[tuple[str, str]], bytes]:
            value = (
                f'Digest realm="{_REALM}", qop="auth", algorithm=SHA-256, nonce="{nonce}", '
                f'opaque="opaque-value"{", stale=true" if stale else ""}'
            )
            return 401, [("WWW-Authenticate", value)], b""

        parsed = _challenges(authorization)
        if not parsed or parsed[0][0] != "digest":
            return challenge(False)
        params = parsed[0][1]
        if params.get("nonce") != nonce:
            return challenge(bool(params.get("nonce")))

        def digest(text: str) -> str:
            return hashlib.sha256(text.encode()).hexdigest()

        ha1 = digest(f"{self.username}:{_REALM}:{self.password}")
        ha2 = digest(f"{method}:{params.get('uri', '')}")
        expected = digest(
            f"{ha1}:{nonce}:{params.get('nc', '')}:{params.get('cnonce', '')}:auth:{ha2}"
        )
        ok = params.get("username") == self.username and hmac.compare_digest(
            params.get("response", ""), expected
        )
        return None if ok else challenge(False)

    async def _send(
        self,
        connection: h11.Connection,
        writer: asyncio.StreamWriter,
        status: int,
        extra: list[tuple[str, str]],
        body: bytes,
    ) -> None:
        headers = [(k.encode(), v.encode()) for k, v in extra]
        if not self.chunked:
            headers.append((b"Content-Length", str(len(body)).encode()))
        # without a Content-Length h11 chooses the chunked encoding for an HTTP/1.1 peer
        writer.write(connection.send(h11.Response(status_code=status, headers=headers)))
        if self.chunked and len(body) > 1:
            half = len(body) // 2
            parts = (body[:half], body[half:])
        else:
            parts = (body,)
        for part in parts:
            if part:
                writer.write(connection.send(h11.Data(data=part)))
        writer.write(connection.send(h11.EndOfMessage()))
        await writer.drain()

    @staticmethod
    async def _send_endless(connection: h11.Connection, writer: asyncio.StreamWriter) -> None:
        writer.write(connection.send(h11.Response(status_code=200, headers=[])))
        while True:  # ends with an OSError when the client closes the connection
            writer.write(connection.send(h11.Data(data=_CHUNK)))
            await writer.drain()


def load_routes(path: str | Path) -> dict[str, bytes]:
    """Read a routes file {"/path": file.json}; the JSON files are relative to the YAML.

    Raises ValueError or TypeError for anything else; OSError if a file cannot be read."""
    base = Path(path).resolve().parent
    try:
        document = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise ValueError("the file is not valid YAML") from error
    if not isinstance(document, dict):
        raise TypeError("the file must hold a mapping of paths to JSON files")
    routes: dict[str, bytes] = {}
    for route, name in document.items():
        if not isinstance(route, str) or not route.startswith("/"):
            raise ValueError("a route must be a text starting with '/'")
        if not isinstance(name, str):
            raise TypeError("a route must name a JSON file")
        routes[route] = (base / name).read_bytes()
    return routes


def _int(text: str) -> int:
    try:
        return int(text)
    except ValueError:
        return 0


def _cookie_values(header: str) -> list[str]:
    values = []
    for part in header.split(";"):
        name, _, value = part.strip().partition("=")
        if name == "sid":
            values.append(value)
    return values

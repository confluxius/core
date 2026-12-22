"""The routes of the web UI: a public start point that tells the login page which language to
use and whether the first user is still missing (phase 10a).

The start point is answered without a login, so it carries nothing an attacker could use: no
name, no address, no device count."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from confluxius.core.diagnostics import is_local_host

API_PREFIX = "/api/v1"
_HTML = "text/html"
FORWARD_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip")


def client_may_setup(request: Request) -> bool:
    """True when this request may do the first setup: from this machine, or, while the setup
    from the network is open, from a home network address (decided by `SetupOnlyMiddleware`)."""
    return client_is_local(request) or bool(getattr(request.state, "setup_network_ok", False))


def client_is_local(request: Request) -> bool:
    """True when the request comes from this machine itself (same rule as `auth/setup`)."""
    peer = request.client.host if request.client else ""
    forwarded = any(name in request.headers for name in FORWARD_HEADERS)
    return not forwarded and is_local_host(peer)


def build_ui_start_route(
    language: Callable[[], str],
    setup_pending: Callable[[], bool],
    version: Callable[[], str],
    restart_available: Callable[[], bool] = lambda: False,
    restore: Callable[[], dict[str, object]] | None = None,
    language_explicit: Callable[[], Awaitable[bool]] | None = None,
    install_kind: Callable[[], str] = lambda: "other",
) -> list[Route]:
    async def start(request: Request) -> JSONResponse:
        pending = setup_pending()
        local = client_may_setup(request)
        body: dict[str, object] = {
            "language": language(),
            # False: nobody chose it, `language` is the default; the UI may then follow the browser
            "language_explicit": False if language_explicit is None else await language_explicit(),
            "setup_pending": pending,
            "setup_local": local,
            "version": version(),
            "restart_available": restart_available(),
            # service, container or other: the UI names the matching way to update
            "install_kind": install_kind(),
        }
        if pending and local and restore is not None:
            body["restore"] = restore()  # two words: confirmed, and why the last one failed
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    return [Route(f"{API_PREFIX}/ui/start", start, methods=["GET"])]


# ---- delivery of the built UI -----------------------------------------------------------------

DEFAULT_DIST = Path(__file__).parent / "ui_dist"
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self' https://www.confluxius.com; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
MEDIA_TYPES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".html": _HTML,
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".txt": "text/plain",
}
NOT_BUILT = (
    "<!doctype html><meta charset=utf-8><title>confluxius</title>"
    "<h1>The web UI is not built / Die Oberfl&auml;che ist nicht gebaut</h1>"
    "<p>The API works. To build the UI / Zum Bauen der Oberfl&auml;che:</p>"
    "<pre>npm --prefix ui ci &amp;&amp; npm --prefix ui run build</pre>"
)


class StaticUi:
    """Files of the built UI. `respond` is asked for a request that no API route answered and
    returns None when the request is not for the UI (an API path, another method, no file)."""

    def __init__(self, dist: Path | None) -> None:
        self._root = None if dist is None else dist.resolve()

    def respond(self, request: Request) -> Response | None:
        path = request.url.path
        if request.method not in ("GET", "HEAD") or path.startswith(f"{API_PREFIX}/"):
            return None
        head = request.method == "HEAD"
        target = None if self._root is None else self._file_for(path)
        if target is not None:
            immutable = path.startswith("/assets/")
            cache = "public, max-age=31536000, immutable" if immutable else "no-cache"
            media = MEDIA_TYPES.get(target.suffix.lower(), "application/octet-stream")
            return self._finish(FileResponse(target, media_type=media), head, cache)
        if path.startswith("/assets/") or "." in path.rsplit("/", 1)[-1]:
            return None  # a file that is not there is not a route of the application
        index = None if self._root is None else self._root / "index.html"
        if index is None or not index.is_file():
            return self._finish(Response(NOT_BUILT, 503, media_type=_HTML), head, "no-store")
        return self._finish(FileResponse(index, media_type=_HTML), head, "no-store")

    def _file_for(self, path: str) -> Path | None:
        assert self._root is not None
        relative = path.lstrip("/")
        if not relative or "\\" in relative or "\x00" in relative or relative.startswith("/"):
            return None
        if any(part in ("", ".", "..") for part in relative.split("/")):
            return None
        candidate = (self._root / relative).resolve()
        if not candidate.is_relative_to(self._root) or not candidate.is_file():
            return None
        return candidate

    @staticmethod
    def _finish(response: Response, head: bool, cache: str) -> Response:
        if head:
            response = Response(None, response.status_code, media_type=response.media_type)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        response.headers["Cache-Control"] = cache
        return response

"""The coordinate search of the master data: a place name to latitude and longitude.

The only call to the outside the platform makes on its own account, and only when a person asks
for it. The address of the service is fixed; the person gives the text and the language. The
text is never logged. Nominatim asks for at most one request a second and for a way to reach
whoever runs the program, so the platform keeps to one a second, remembers an answer for a day
and names the program and a contact address."""

from __future__ import annotations

import asyncio
import http.client
import json
import math
import time
import urllib.request
from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from urllib.parse import urlencode

from confluxius.core.clock import Clock
from confluxius.core.tool_errors import ToolError

GEOCODE_URL = "https://nominatim.openstreetmap.org/search"
CONTACT = "support@confluxius.com"
MAX_QUERY = 100
MAX_RESULTS = 5
MIN_GAP_SECONDS = 1.0
CACHE_SECONDS = 86400.0
CACHE_ENTRIES = 100
TIMEOUT_SECONDS = 10.0
MAX_BYTES = 262144
READ_CHUNK = 4096
MAX_NAME = 200
LANGUAGES = ("de", "en")

Fetcher = Callable[[str, Mapping[str, str]], Awaitable[object]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer the platform did not ask for: it is an error, not followed."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _get(url: str, headers: Mapping[str, str], timeout: float) -> object:
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers=dict(headers), method="GET")
    deadline = time.monotonic() + timeout  # one limit for the whole request, not one per read
    chunks: list[bytes] = []
    size = 0
    with opener.open(request, timeout=timeout) as response:
        while chunk := response.read1(READ_CHUNK):
            chunks.append(chunk)
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError("answer too big")
            if time.monotonic() > deadline:
                raise TimeoutError
    return json.loads(b"".join(chunks))


async def fetch_json(url: str, headers: Mapping[str, str]) -> object:
    """The JSON answer of one GET request. Raises OSError (network, error status, redirect),
    TimeoutError or ValueError (too big, not JSON); no text of the answer leaves in an error."""
    async with asyncio.timeout(TIMEOUT_SECONDS):
        return await asyncio.to_thread(_get, url, headers, TIMEOUT_SECONDS)


def _encodable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _position(entry: object) -> dict[str, object] | None:
    """One hit of the service as name and position, None if it has no usable position."""
    if not isinstance(entry, dict):
        return None
    name = entry.get("display_name")
    try:
        latitude, longitude = float(entry["lat"]), float(entry["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    if not isinstance(name, str) or not name:
        return None
    if not (math.isfinite(latitude) and math.isfinite(longitude)):
        return None
    if abs(latitude) > 90 or abs(longitude) > 180:
        return None
    return {
        "name": name[:MAX_NAME],
        "latitude": round(latitude, 4),
        "longitude": round(longitude, 4),
    }


class Geocoder:
    def __init__(
        self,
        clock: Clock,
        version: str,
        *,
        fetch: Fetcher = fetch_json,
        url: str = GEOCODE_URL,
    ) -> None:
        self._clock = clock
        self._agent = f"confluxius/{version} ({CONTACT})"
        self._fetch = fetch
        self._url = url
        self._last: float | None = None  # when the last request went out, failed or not
        self._cache: dict[tuple[str, str], tuple[float, list[dict[str, object]]]] = {}

    async def search(self, query: str, language: str) -> list[dict[str, object]]:
        """Up to five places for the text; ToolError `invalid_parameter`, `geocode_rate_limited`,
        `geocode_unreachable` or `geocode_no_results`."""
        text = query.strip() if isinstance(query, str) else ""
        if not 0 < len(text) <= MAX_QUERY or language not in LANGUAGES or not _encodable(text):
            raise ToolError("invalid_parameter")
        key = (" ".join(text.split()).casefold(), language)
        now = self._clock.monotonic()
        kept = self._cache.get(key)
        if kept is not None and now - kept[0] < CACHE_SECONDS:
            return [dict(item) for item in kept[1]]
        if self._last is not None and now - self._last < MIN_GAP_SECONDS:
            raise ToolError("geocode_rate_limited")
        self._last = now  # before the wait: a second request meanwhile meets the limit
        found = await self._ask(text, language)
        if not found:
            raise ToolError("geocode_no_results")
        self._cache.pop(key, None)
        self._cache[key] = (now, found)
        while len(self._cache) > CACHE_ENTRIES:
            del self._cache[next(iter(self._cache))]
        return [dict(item) for item in found]

    async def _ask(self, text: str, language: str) -> list[dict[str, object]]:
        query = urlencode(
            {"q": text, "format": "jsonv2", "limit": MAX_RESULTS, "accept-language": language}
        )
        try:
            answer = await self._fetch(f"{self._url}?{query}", {"User-Agent": self._agent})
        except (OSError, ValueError, http.client.HTTPException, RecursionError):
            raise ToolError("geocode_unreachable") from None
        if not isinstance(answer, list):
            raise ToolError("geocode_unreachable")
        places = (_position(entry) for entry in answer)
        return [place for place in places if place is not None][:MAX_RESULTS]

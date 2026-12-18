"""One HTTP request of a notification, to exactly the address that was given.

Neither the address nor the answer goes into an error: the address of Telegram holds the
token, and an answer may quote what nobody should read."""

from __future__ import annotations

import asyncio
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any

TIMEOUT_SECONDS = 10.0
BODY_LIMIT = 65536  # of an answer: more is never needed


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The message goes to the server that was entered and to no other."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _request(url: str, headers: Mapping[str, str], body: bytes) -> tuple[int, bytes]:
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, response.read(BODY_LIMIT)
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.read(BODY_LIMIT)


async def request_json(url: str, headers: Mapping[str, str], body: bytes) -> tuple[int, bytes]:
    """The status and the answer of one POST request. Raises OSError, TimeoutError,
    ValueError or http.client.HTTPException."""
    async with asyncio.timeout(TIMEOUT_SECONDS):
        return await asyncio.to_thread(_request, url, headers, body)

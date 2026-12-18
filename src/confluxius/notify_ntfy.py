"""One message to an ntfy server.

The topic works like a password and the token is one. Neither of them, nor the address or a
text the server answered, goes into a log line or an error: an error is a code."""

from __future__ import annotations

import http.client
import json
from collections.abc import Awaitable, Callable, Mapping
from urllib.parse import urlsplit

from confluxius.config.notifications import NtfyTarget
from confluxius.core.netguard import check_target
from confluxius.core.tool_errors import ToolError
from confluxius.notify_http import request_json
from confluxius.notify_text import Message

Check = Callable[[str, int], Awaitable[str]]
Post = Callable[[str, Mapping[str, str], bytes], Awaitable[int]]


class SendError(Exception):
    """A message was not taken. `temporary`: it may be taken later as it is."""

    def __init__(self, code: str, temporary: bool, retry_after: float | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.temporary = temporary
        self.retry_after = retry_after  # seconds the server asked to wait, if it did


async def post_json(url: str, headers: Mapping[str, str], body: bytes) -> int:
    """The status of one POST request; the answer of ntfy says nothing that is needed."""
    status, _ = await request_json(url, headers, body)
    return status


async def _home_network(host: str, port: int) -> str:
    return await check_target(host, port)


def _judge(status: int) -> SendError | None:
    if 200 <= status < 300:
        return None
    if status == 429 or status >= 500:
        return SendError("notifications_busy", True)
    if status in (401, 403):
        return SendError("notifications_refused", False)
    return SendError("notifications_rejected", False)


class NtfySender:
    def __init__(
        self, version: str, *, check: Check = _home_network, post: Post = post_json
    ) -> None:
        self._agent = f"confluxius/{version}"
        self._check = check
        self._post = post

    async def check(self, target: NtfyTarget) -> None:
        """Raise `SendError` if the server may not be asked; nothing is sent."""
        await self._address(target.server)

    async def send(self, target: NtfyTarget, message: Message) -> None:
        """Hand the message to the server, or raise `SendError`."""
        url, host = await self._address(target.server)
        headers = {
            "Content-Type": "application/json",
            "User-Agent": self._agent,
            "Host": host,
        }
        if target.token:
            headers["Authorization"] = f"Bearer {target.token}"
        content = {
            "topic": target.topic,
            "title": message.title,
            "message": message.body,
            "priority": message.priority,
        }
        body = json.dumps(content, ensure_ascii=False).encode()
        try:
            status = await self._post(url, headers, body)
        except (OSError, ValueError, http.client.HTTPException):
            # `from None`: the text of the error may quote what nobody should read
            raise SendError("notifications_unreachable", True) from None
        problem = _judge(status)
        if problem is not None:
            raise problem

    async def _address(self, server: str) -> tuple[str, str]:
        """The URL to ask and the name for the Host header. Without TLS only an address of the
        home network is asked, and exactly the one that was checked."""
        parts = urlsplit(server)
        if parts.scheme == "https":
            return f"https://{parts.netloc}/", parts.netloc
        port = parts.port or 80
        try:
            address = await self._check(parts.hostname or "", port)
        except ToolError as error:
            if error.code == "unreachable":
                raise SendError("notifications_unreachable", True) from None
            raise SendError("notifications_address_not_allowed", False) from None
        except (OSError, ValueError):  # a name nobody can look up
            raise SendError("notifications_unreachable", True) from None
        shown = f"[{address}]" if ":" in address else address
        return f"http://{shown}:{port}/", parts.netloc

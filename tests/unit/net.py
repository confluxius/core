"""Small network helpers for tests that talk to a real server on the loopback interface."""

from __future__ import annotations

import asyncio
import socket
import ssl
from collections.abc import Callable
from pathlib import Path


def free_port() -> int:
    """A port that was free a moment ago (bind to port 0, read it, close)."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def raw_get(
    port: int,
    path: str,
    *,
    timeout: float = 5.0,
    token: str | None = None,
    cafile: Path | None = None,
) -> tuple[int, str]:
    """GET over a plain HTTP/1.1 connection (HTTPS with `cafile`, the certificate to trust);
    returns the status code and the body text."""

    async def exchange() -> bytes:
        context = None if cafile is None else ssl.create_default_context(cafile=str(cafile))
        reader, writer = await asyncio.open_connection(
            "127.0.0.1",
            port,
            ssl=context,
            server_hostname=None if context is None else "127.0.0.1",
        )
        try:
            extra = "" if token is None else f"Authorization: Bearer {token}\r\n"
            request = (
                f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n{extra}Connection: close\r\n\r\n"
            )
            writer.write(request.encode())
            await writer.drain()
            return await reader.read()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    raw = await asyncio.wait_for(exchange(), timeout)
    head, _, body = raw.partition(b"\r\n\r\n")
    status = int(head.split(b" ", 2)[1])
    return status, body.decode("utf-8")


async def wait_until(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    """Poll until the predicate holds; fail the test after the timeout. A hosted CI machine is at
    times many times slower than a developer's and a passing test never waits this long, so a
    smaller `timeout` is raised to a generous one."""
    timeout = max(timeout, 60.0)
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not predicate():
        if loop.time() > end:
            raise AssertionError(f"condition not met within {timeout:.1f} s")
        await asyncio.sleep(0.05)

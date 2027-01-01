"""Server-sent event stream: snapshot first, then live events, keepalive and resync."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Iterator, Mapping

from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from confluxius.core.bus import Subscription, SubscriptionClosed
from confluxius.core.events import (
    ActiveSourceChanged,
    Event,
    GroupFailed,
    PlatformStopping,
    PluginStateChanged,
    StateChanged,
)
from confluxius.web.provider import StatusProvider
from confluxius.web.serialize import state_json

KEEPALIVE_SECONDS = 15.0
QUEUE_SIZE = 1000
RETRY_MS = 5000
MAX_BATCH = 100  # events sent together at most; other work gets in between


class StreamLimiter:
    """Counts open streams; the event loop is single-threaded, so no lock is needed."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.active = 0

    def try_acquire(self) -> bool:
        if self.active >= self.limit:
            return False
        self.active += 1
        return True

    def release(self) -> None:
        if self.active > 0:
            self.active -= 1


class SlotStreamingResponse(StreamingResponse):
    """Frees the limiter slot when the response ends, even if the body was never iterated."""

    def __init__(
        self,
        content: AsyncIterator[bytes],
        limiter: StreamLimiter,
        *,
        status_code: int = 200,
        headers: Mapping[str, str] | None = None,
        media_type: str | None = None,
    ) -> None:
        super().__init__(content, status_code=status_code, headers=headers, media_type=media_type)
        self._limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                # Starlette does not close the body iterator itself; do it so the subscription goes.
                close = getattr(self.body_iterator, "aclose", None)
                if close is not None:
                    await close()
            except Exception:  # noqa: BLE001, S110
                pass
            finally:
                self._limiter.release()


def _block(name: str, data: object) -> bytes:
    payload = json.dumps(data, separators=(",", ":"))
    return f"event: {name}\ndata: {payload}\n\n".encode()


def _snapshot(provider: StatusProvider) -> bytes:
    items = []
    for state in provider.states():
        record = provider.entity_by_uid(state.entity_uid)
        items.append(state_json(state, None if record is None else record.entity_id))
    return _block("snapshot", {"items": items})


def _event_block(provider: StatusProvider, event: Event) -> bytes | None:
    if isinstance(event, StateChanged):
        record = provider.entity_by_uid(event.state.entity_uid)
        return _block(
            "state", state_json(event.state, None if record is None else record.entity_id)
        )
    if isinstance(event, ActiveSourceChanged):
        return _block("source", {"role": event.role, "entity_uid": event.entity_uid})
    if isinstance(event, PluginStateChanged):
        return _block(
            "plugin",
            {
                "instance": event.instance,
                "plugin": event.plugin,
                "state": event.state,
                "code": event.code,
            },
        )
    if isinstance(event, GroupFailed):
        return _block("group_failed", {"group": event.group, "error": event.error})
    if isinstance(event, PlatformStopping):
        return _block("stopping", {})
    return None


def _kept_after_loss(event: Event, subscription: Subscription[Event]) -> list[Event]:
    """After lost events: the event and the queued ones without state changes (the new
    snapshot covers them, they would only replay stale values), in order, up to and including
    a PlatformStopping."""
    kept = [item for item in (event, *subscription.drain()) if not isinstance(item, StateChanged)]
    for index, item in enumerate(kept):
        if isinstance(item, PlatformStopping):
            return kept[: index + 1]
    return kept


def _loss_blocks(provider: StatusProvider, kept: list[Event]) -> Iterator[bytes]:
    """A new snapshot (unless the platform stops) and the blocks of the kept events."""
    if not any(isinstance(item, PlatformStopping) for item in kept):
        yield _snapshot(provider)
    for item in kept:
        block = _event_block(provider, item)
        if block is not None:
            yield block


def _blocks_of(
    provider: StatusProvider, event: Event, subscription: Subscription[Event], lost: bool
) -> tuple[list[bytes], bool]:
    """What to send for an event and whether the stream ends after it. Events that wait behind
    it go out in the same sending. If events were lost before it: a new snapshot and the other
    kinds, in order."""
    if lost:
        kept = _kept_after_loss(event, subscription)
        stops = any(isinstance(item, PlatformStopping) for item in kept)
        return list(_loss_blocks(provider, kept)), stops
    blocks = []
    for item in (event, *subscription.drain(MAX_BATCH - 1)):
        block = _event_block(provider, item)
        if block is not None:
            blocks.append(block)
        if isinstance(item, PlatformStopping):
            return [b"".join(blocks)], True
    return ([b"".join(blocks)] if blocks else []), False


def _revoked(alive: Callable[[], bool] | None) -> bool:
    return alive is not None and not alive()


async def event_stream(
    provider: StatusProvider,
    *,
    keepalive: float = KEEPALIVE_SECONDS,
    queue_size: int = QUEUE_SIZE,
    alive: Callable[[], bool] | None = None,
) -> AsyncIterator[bytes]:
    """`alive` (with a login) is asked at every keepalive and event: a stream whose token was
    revoked, logged out or has expired ends instead of delivering data for ever."""
    # Subscribe before the snapshot so no change falls into the gap between them.
    subscription = provider.bus.subscribe(Event, name="web-stream", maxsize=queue_size)
    try:
        yield f"retry: {RETRY_MS}\n\n".encode()
        snapshot = _snapshot(provider)
        seen_drops = subscription.dropped  # taken with the snapshot, before the consumer resumes us
        yield snapshot
        while True:
            try:
                event = await asyncio.wait_for(subscription.get(), keepalive)
            except TimeoutError:
                if _revoked(alive):
                    return
                yield b": keepalive\n\n"
                continue
            except SubscriptionClosed:
                return
            if _revoked(alive):
                return
            lost = subscription.dropped > seen_drops
            seen_drops = subscription.dropped
            blocks, stop = _blocks_of(provider, event, subscription, lost)
            for block in blocks:
                yield block
            if stop:
                return
    finally:
        subscription.close()

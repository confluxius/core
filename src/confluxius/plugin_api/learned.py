"""For device plugins that ask an HTTP device what it is (`learns_devices`, since 0.33.2).

`Rediscovery` decides when the device is asked again, `write_with_deadline` bounds one write, and
`json_document` and `check_write_status` judge an answer. Logs carry codes only: never an
address, a name, a body or the text of an exception."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from confluxius.plugin_api.communication import CommunicationError
from confluxius.plugin_api.contracts import (
    PluginContext,
    PluginError,
    StateFeed,
    StateView,
    WriteRefused,
    WriteResult,
)
from confluxius.plugin_api.http import HttpResponse
from confluxius.plugin_api.vocabulary import Quality

RETRY_DELAYS = (10.0, 30.0, 60.0)  # then 60 s again
REDISCOVER_SECONDS = 86_400.0
WOKEN_GAP_SECONDS = 60.0  # least time between two discoveries woken by changing states


class Rediscovery:
    """Asks a device what it is: at the start, once a day, when its states are lost (it may have
    been replaced by another one) and when they come back.

    `learn` of `run` asks the device, hands its profile over and calls `follow` with its key; an
    exception means that it failed and is tried again. `lost` are the qualities of a state that
    count as a loss."""

    def __init__(
        self, context: PluginContext, lost: Collection[Quality] = (Quality.UNAVAILABLE,)
    ) -> None:
        self._context = context
        self._lost = frozenset(lost)
        self._wake = asyncio.Event()  # set when the device is to be asked again at once
        self._was_lost = False
        self._logged: set[str] = set()  # codes already logged in the current failure streak
        self.key: str | None = None  # the device key, once it is known
        self.attempted = False
        self.last_error: str | None = None
        self.device_changed: str | None = None  # when the key last changed (never the key)

    def ask_again(self) -> None:
        """Ask the device again as soon as possible."""
        self._wake.set()

    def follow(self, device_key: str) -> None:
        """The device that was handed over: its states are the ones to watch from now on."""
        if self.key is not None and device_key != self.key:
            self._context.log.warning("device_changed")
            self.device_changed = self._context.utc_now().isoformat()
            self._was_lost = False
        self.key = device_key

    async def run(self, learn: Callable[[], Awaitable[None]]) -> None:
        """Until the instance ends."""
        watcher = asyncio.ensure_future(self._watch(self._context.subscribe_states()))
        try:
            await self._loop(learn)
        except PluginError as error:
            if error.code != "closed":
                raise
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)

    async def _loop(self, learn: Callable[[], Awaitable[None]]) -> None:
        failures = 0
        woken = False
        while True:
            self._wake.clear()
            if await self._try(learn):
                failures = 0
                if woken:
                    # a flapping device is not asked again and again; a wake meanwhile is kept
                    await self._context.sleep(WOKEN_GAP_SECONDS)
                woken = await self._wait_for_reason(REDISCOVER_SECONDS)
                continue
            woken = False
            delay = RETRY_DELAYS[min(failures, len(RETRY_DELAYS) - 1)]
            failures += 1
            # a device that returns (states valid again) ends the wait; failed tries are cheap
            await self._wait_for_reason(delay)

    async def _try(self, learn: Callable[[], Awaitable[None]]) -> bool:
        self.attempted = True
        try:
            await learn()
        except (CommunicationError, PluginError) as error:
            if isinstance(error, PluginError) and error.code == "closed":
                raise
            self._failed(error.code)
            return False
        except Exception as error:  # noqa: BLE001 - discovery must come back; only the type is kept
            self._failed(type(error).__name__)
            return False
        self.last_error = None
        self._logged.clear()
        return True

    def _failed(self, code: str) -> None:
        self.last_error = code
        if code not in self._logged:  # once per code and streak
            self._logged.add(code)
            self._context.log.warning("%s_discovery_failed %s", self._context.plugin_id, code)

    async def _wait_for_reason(self, seconds: float) -> bool:
        """Until the time is over or the availability of the device's states changed; True if
        woken by the states."""
        tasks = [
            asyncio.ensure_future(self._context.sleep(seconds)),
            asyncio.ensure_future(self._wake.wait()),
        ]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return self._wake.is_set()

    async def _watch(self, feed: StateFeed) -> None:
        dropped = 0
        losing = False
        async for view in feed:
            if feed.dropped > dropped:
                if not losing:  # one warning per run of lost states
                    self._context.log.warning(
                        "%s states lost: %d", self._context.plugin_id, feed.dropped - dropped
                    )
                losing = True
                dropped = feed.dropped
                self._wake.set()  # a change of availability may be among them
            else:
                losing = False
            self._note(view)

    def _note(self, view: StateView) -> None:
        """Wakes the discovery when a state of this device is lost for the first time in a
        streak, or valid again after that."""
        if self.key is None or not view.entity_uid.startswith(self._uid_prefix(self.key)):
            return
        if view.quality in self._lost:
            if not self._was_lost:
                self._was_lost = True
                self._wake.set()
        elif view.quality is Quality.VALID and self._was_lost:
            self._was_lost = False
            self._wake.set()

    def _uid_prefix(self, key: str) -> str:
        # the uid of an entity is `<plugin>:<device>:<point>`, each part percent-encoded
        return f"{quote(self._context.plugin_id, safe='')}:{quote(key, safe='')}:"


@dataclass(slots=True)
class WriteAttempt:
    sent: bool = False  # the write request went to the client


async def write_with_deadline(
    context: PluginContext, seconds: float, work: Callable[[WriteAttempt], Awaitable[WriteResult]]
) -> WriteResult:
    """Run `work` under one deadline for everything. When it runs out the work is cancelled and
    awaited (the transaction is free again, nothing runs on): `WriteRefused("write_deadline")` if
    the request never went to the client, `TimeoutError` if it did (the device may have acted);
    `work` sets `sent` right before it sends. A work cut off without the deadline is a
    `CommunicationError`. A cancelled caller cancels the work and is cancelled itself."""
    attempt = WriteAttempt()
    task = asyncio.ensure_future(work(attempt))
    timer = asyncio.ensure_future(context.sleep(seconds))
    try:
        await asyncio.wait({task, timer}, return_when=asyncio.FIRST_COMPLETED)
        # decided before the cleanup below cancels the timer: only a timer that ran out
        # (not cancelled, no error) is the deadline
        fired = timer.done() and not timer.cancelled() and timer.exception() is None
    finally:  # also when the caller is cancelled: no work is left behind
        timer.cancel()
        task.cancel()
        await asyncio.gather(task, timer, return_exceptions=True)
    if not task.cancelled():  # finished (also with an error) before or while it was cut off
        return task.result()
    if not fired:  # cut off by something else than the deadline: nothing is known of it
        raise CommunicationError("connection_closed")
    if attempt.sent:
        raise TimeoutError("write_deadline")
    raise WriteRefused("write_deadline")


def json_document(response: HttpResponse, has_credentials: bool) -> Mapping[str, Any]:
    """The JSON object of an answer to a read request, else a `CommunicationError`."""
    if response.status == 401:
        raise CommunicationError("auth_failed" if has_credentials else "auth_required")
    if response.status != 200:
        raise CommunicationError("device_exception")
    document: Any = None
    failed = False
    try:
        document = json.loads(response.body)
    except (ValueError, RecursionError):
        failed = True  # raised below, without the text of the device in the context
    if failed or not isinstance(document, dict):
        raise CommunicationError("frame_error")
    return document


def check_write_status(status: int, has_credentials: bool) -> None:
    """Judge the answer to a write request: a refusal that is sure (401, 429, other 4xx) is a
    `WriteRefused`, anything else but 200 a `CommunicationError` (the outcome is unknown)."""
    if status == 401:
        raise WriteRefused("auth_failed" if has_credentials else "auth_required")
    if status == 429:
        raise WriteRefused("rate_limited")
    if 400 <= status < 500:
        raise WriteRefused("device_rejected")
    if status != 200:
        raise CommunicationError("device_exception")

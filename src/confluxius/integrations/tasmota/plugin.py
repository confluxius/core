"""Device plugin `tasmota`: learns a device with Tasmota firmware over HTTP and reads it.

The device is asked once at the start, once a day, when its states turn `unavailable` and
after they came back; the plugin only sends GET requests to `/cm`: `Status 0` to learn the
device and, for a written relay, `Power<n> on|off` built from the catalog (never from text of
the caller or of the device). The cyclic reading is done by the scheduler from the profile that
`use_profile` hands over.

Logs carry codes only: never a MAC, address, name, body or exception text."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from confluxius.integrations.tasmota.catalog import (
    RELAY_POINT,
    Built,
    TasmotaInfo,
    build,
    device_key,
    parse_info,
)
from confluxius.plugin_api import (
    Attachment,
    CommunicationError,
    DeviceIntegration,
    Discovery,
    EntityDescription,
    EntityType,
    Form,
    FormStep,
    PluginContext,
    PluginError,
    Priority,
    Quality,
    Setup,
    WriteRefused,
    WriteResult,
)
from confluxius.plugin_api.schema import Field

_TARGET = "/cm"
_DEFAULT_INTERVAL = 10.0
_RETRY_DELAYS = (10.0, 30.0, 60.0)  # then 60 s again
_REDISCOVER_SECONDS = 86_400.0
_WOKEN_GAP_SECONDS = 60.0  # least time between two discoveries woken by changing states
_DISPLAY_MAX = 5
# the whole of one write, from the call on and including the wait for the transaction; the
# platform's `execute_timeout_seconds` is not visible to a plugin, but the core cancels the
# write at that time anyway (the command then ends unconfirmed), so a smaller one cuts this short
WRITE_DEADLINE_SECONDS = 10.0


@dataclass(slots=True)
class _Attempt:
    sent: bool = False  # the write request went to the client


def _state_of(node: object) -> Decimal | None:
    """1 or 0 from the text `ON` or `OFF` of a relay, otherwise nothing."""
    if isinstance(node, str) and node.lower() in ("on", "off"):
        return Decimal(int(node.lower() == "on"))
    return None


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _seconds(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _DEFAULT_INTERVAL
    return float(value) if 1 <= value <= 3600 else _DEFAULT_INTERVAL


class TasmotaIntegration(DeviceIntegration):
    learns_devices = True  # the profile comes from the device itself (see `run()`)

    wizard = Setup(
        Attachment(kinds=("network",), adapter="http", default_port=80, tls="optional", auth=True),
        ("connection", "form:main", "test", "name"),
    )
    form = Form(
        steps=(FormStep(key="main", title_key="form.main.title", fields=("interval_seconds",)),)
    )

    settings_schema = Field(
        kind="object",
        fields={
            "interval_seconds": Field(
                kind="number",
                minimum=1,
                maximum=3600,
                default=10,
                label_key="settings.interval_seconds.label",
                help_key="settings.interval_seconds.help",
            ),
        },
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context
        self._interval = _seconds(context.settings.get("interval_seconds", _DEFAULT_INTERVAL))
        self._info: TasmotaInfo | None = None
        self._built: Built | None = None
        self._fingerprint: tuple[Any, ...] | None = None
        self._key: str | None = None
        self._last_error: str | None = None
        self._attempted = False
        self._device_changed: str | None = None  # when the MAC last changed (never the MAC)
        self._logged: set[str] = set()  # codes already logged in the current failure streak
        self._wake = asyncio.Event()  # set when the device is to be asked again at once
        self._was_unavailable = False

    async def discover(self) -> Discovery:
        # the device is known only after it was asked (see `run()`): nothing to register yet
        raise NotImplementedError

    def display_defaults(self, entities: Sequence[EntityDescription]) -> tuple[str, ...]:
        """The relays first, then the sensors."""
        relays = [e.point for e in entities if e.entity_type is EntityType.SWITCH]
        others = [e.point for e in entities if e.entity_type is not EntityType.SWITCH]
        return tuple(dict.fromkeys(relays + others))[:_DISPLAY_MAX]

    def describe(self) -> Mapping[str, Any]:
        """What the last discovery revealed. For the probe and the API, never for logs."""
        if not self._attempted:
            return {}
        info, built = self._info, self._built
        if info is None or built is None:
            return {"last_error": self._last_error, "device_changed": self._device_changed}
        return {
            "module": info.module,
            "firmware": info.firmware,
            "mac": info.mac,
            "components": sorted(entity.point for entity in built.discovery.entities),
            "unknown": list(built.unknown),
            "last_error": self._last_error,
            "device_changed": self._device_changed,
        }

    # --- run -------------------------------------------------------------------------------

    async def run(self) -> None:
        feed = self.context.subscribe_states()
        watcher = asyncio.ensure_future(self._watch_returns(feed))
        try:
            await self._loop()
        except PluginError as error:
            if error.code != "closed":
                raise
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)

    async def _loop(self) -> None:
        context = self.context
        failures = 0
        woken = False
        while True:
            self._wake.clear()
            if await self._discover():
                failures = 0
                if woken:
                    # a flapping device is not asked again and again; a wake meanwhile is kept
                    await context.sleep(_WOKEN_GAP_SECONDS)
                woken = await self._wait_for_reason(_REDISCOVER_SECONDS)
                continue
            woken = False
            delay = _RETRY_DELAYS[min(failures, len(_RETRY_DELAYS) - 1)]
            failures += 1
            # a device that returns (states valid again) ends the wait; failed tries are cheap
            await self._wait_for_reason(delay)

    async def _wait_for_reason(self, seconds: float) -> bool:
        """Until the time is over or the availability of the device's states changed; True if
        woken by the states."""
        tasks = [
            asyncio.ensure_future(self.context.sleep(seconds)),
            asyncio.ensure_future(self._wake.wait()),
        ]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return self._wake.is_set()

    async def _watch_returns(self, feed: Any) -> None:
        """Ask the device again when its states turn unavailable (once per streak: it may have
        been replaced by another one) and when they turn valid again after that."""
        lost = 0
        losing = False
        async for view in feed:
            if feed.dropped > lost:
                if not losing:  # one warning per run of lost states
                    self.context.log.warning("tasmota states lost: %d", feed.dropped - lost)
                losing = True
                lost = feed.dropped
                self._wake.set()  # a change of availability may be among them
            else:
                losing = False
            self._note_availability(view)

    def _note_availability(self, view: Any) -> None:
        """Wakes the discovery when a state of this device turns unavailable or stale (a sensor
        that is no longer in the answer only goes stale) for the first time in a streak, or
        valid again after that."""
        if self._key is None or not view.entity_uid.startswith(self._uid_prefix()):
            return
        if view.quality in (Quality.UNAVAILABLE, Quality.STALE):
            if not self._was_unavailable:
                self._was_unavailable = True
                self._wake.set()
        elif view.quality is Quality.VALID and self._was_unavailable:
            self._was_unavailable = False
            self._wake.set()

    def _uid_prefix(self) -> str:
        # the uid of an entity is `<plugin>:<device>:<point>`, each part percent-encoded
        return f"{quote(self.context.plugin_id, safe='')}:{quote(self._key or '', safe='')}:"

    # --- discovery -------------------------------------------------------------------------

    async def _discover(self) -> bool:
        self._attempted = True
        try:
            status0 = await self._ask()
            info = parse_info(status0)
            if not device_key(info.mac):
                raise CommunicationError("frame_error")
            built = build(info, status0, self._interval)
            self._succeeded(info, built)
        except CommunicationError as error:
            self._failed(error.code)
            return False
        except PluginError as error:
            if error.code == "closed":
                raise
            self._failed(error.code)
            return False
        except Exception as error:  # noqa: BLE001 - discovery must come back; only the type is kept
            self._failed(type(error).__name__)
            return False
        return True

    async def _ask(self) -> Mapping[str, Any]:
        async with self.context.connection().transaction(Priority.MANUAL) as client:
            return await self._get(client, "Status 0")

    @staticmethod
    async def _get(client: Any, command: str) -> Mapping[str, Any]:
        response = await client.get(_TARGET, query={"cmnd": command})
        if response.status == 401:
            raise CommunicationError("auth_failed" if client.has_credentials else "auth_required")
        if response.status != 200:
            raise CommunicationError("device_exception")
        document: Any = None
        failed = False
        try:
            document = json.loads(response.body)
        except (ValueError, RecursionError):
            failed = True
        if failed or not isinstance(document, dict):
            raise CommunicationError("frame_error")
        return document

    def _failed(self, code: str) -> None:
        self._last_error = code
        if code not in self._logged:  # once per code and streak
            self._logged.add(code)
            self.context.log.warning("tasmota_discovery_failed %s", code)

    def _succeeded(self, info: TasmotaInfo, built: Built) -> None:
        context = self.context
        key = built.discovery.device_key
        changed = self._key is not None and key != self._key
        points = tuple(sorted(entity.point for entity in built.discovery.entities))
        writes = tuple(sorted(write.point for write in built.discovery.write_points))
        fingerprint = (key, info.firmware, info.module, points, writes)
        if fingerprint != self._fingerprint:
            context.use_profile(built.discovery, built.profile, "http")
            self._fingerprint = fingerprint
            if built.unknown:
                context.log.info("tasmota_sensors_left_out count=%d", len(built.unknown))
        self._last_error = None
        self._logged.clear()
        if changed:
            context.log.warning("device_changed")
            self._device_changed = context.utc_now().isoformat()
            self._was_unavailable = False
        self._info, self._built = info, built
        self._key = key

    # --- writing ---------------------------------------------------------------------------

    async def write(self, point: str, value: Decimal) -> WriteResult:
        """Switch a relay under one deadline of `WRITE_DEADLINE_SECONDS` for everything. When it
        runs out the work is cancelled and awaited (the transaction is free again, nothing runs
        on): `WriteRefused("write_deadline")` if the request never went to the client,
        `TimeoutError` if it did (the device may have acted). A work cut off without the deadline
        is a `CommunicationError`. A cancelled caller cancels the work and is cancelled itself."""
        attempt = _Attempt()
        work = asyncio.ensure_future(self._write(point, value, attempt))
        timer = asyncio.ensure_future(self.context.sleep(WRITE_DEADLINE_SECONDS))
        try:
            await asyncio.wait({work, timer}, return_when=asyncio.FIRST_COMPLETED)
            # decided before the cleanup below cancels the timer: only a timer that ran out
            # (not cancelled, no error) is the deadline
            fired = timer.done() and not timer.cancelled() and timer.exception() is None
        finally:  # also when the caller is cancelled: no work is left behind
            timer.cancel()
            work.cancel()
            await asyncio.gather(work, timer, return_exceptions=True)
        if not work.cancelled():  # finished (also with an error) before or while it was cut off
            return work.result()
        if not fired:  # cut off by something else than the deadline: nothing is known of it
            raise CommunicationError("connection_closed")
        if attempt.sent:
            raise TimeoutError("write_deadline")
        raise WriteRefused("write_deadline")

    async def _write(self, point: str, value: Decimal, attempt: _Attempt) -> WriteResult:
        """The work of `write`: switch a relay and read the states back. Everything is checked
        before the first request: a refusal here never reached the device. A refusal by the
        device that is sure (401, 429, other 4xx) is a `WriteRefused`; anything uncertain
        (timeout, 5xx) is left to the caller as it is."""
        built = self._built
        if built is None or self._key is None:
            raise WriteRefused("device_unknown")
        written = {write.point for write in built.discovery.write_points}
        match = RELAY_POINT.fullmatch(point)
        if match is None or point not in written:
            raise WriteRefused("point_unknown")
        if not value.is_finite() or value not in (0, 1):
            raise WriteRefused("value_invalid")
        command = f"Power{match.group(1)} {'on' if value else 'off'}"
        key = str(built.profile.variants["http"].points[point]["path"]).split(".")[-1]
        async with self.context.connection().transaction(Priority.CONTROL) as client:
            # the device at this address must still be the one that was released
            answer = await self._get(client, "Status 0")
            if device_key(parse_info(answer).mac) != self._key:
                self._wake.set()  # discover again
                raise WriteRefused("device_changed")
            # never sent again, not even after the connection closed: the device may have acted
            attempt.sent = True  # set right before the request is awaited, nothing in between
            response = await client.get(_TARGET, query={"cmnd": command}, once=True)
            self._check_write(response.status, client.has_credentials)
            try:
                states = await self._get(client, "Status 11")
            except CommunicationError as error:
                if error.code != "frame_error":  # a broken answer only leaves it unconfirmed
                    raise
                states = {}
        readback = _state_of(_mapping(states.get("StatusSTS")).get(key))
        if readback is not None:
            # a fresh reading: show it at once instead of at the next poll
            self.context.publish(self._key, point, bool(readback))
        return WriteResult(readback)

    @staticmethod
    def _check_write(status: int, has_credentials: bool) -> None:
        if status == 401:
            raise WriteRefused("auth_failed" if has_credentials else "auth_required")
        if status == 429:
            raise WriteRefused("rate_limited")
        if 400 <= status < 500:
            raise WriteRefused("device_rejected")
        if status != 200:
            raise CommunicationError("device_exception")

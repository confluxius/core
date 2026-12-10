"""Device plugin `shelly`: learns a Shelly device (generation 1 or 2) over HTTP and reads it.

The device is asked once at the start, once a day, when its states turn `unavailable`
and after they came back;
the plugin only ever sends GET requests: to the three discovery targets and, for a written
point, to a fixed target built from the catalog and the setpoint (never from text of the caller
or of the device). The cyclic reading is done by the scheduler from the profile that
`use_profile` hands over.

Logs carry codes only: never a MAC, address, name, body or exception text."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from confluxius.integrations.shelly.catalog import (
    POSITION_POINT,
    Built,
    ShellyInfo,
    build,
    default_display,
    device_key,
    parse_info,
)
from confluxius.plugin_api import (
    Attachment,
    CommunicationError,
    DeviceIntegration,
    Discovery,
    EntityDescription,
    Form,
    FormStep,
    OutputAction,
    PluginContext,
    PluginError,
    Priority,
    Quality,
    Setup,
    WriteRefused,
    WriteResult,
)
from confluxius.plugin_api.schema import Field

_SHELLY_PATH = "/shelly"
_DEFAULT_INTERVAL = 10.0
_RETRY_DELAYS = (10.0, 30.0, 60.0)  # then 60 s again
_REDISCOVER_SECONDS = 86_400.0
_SWITCH_KINDS = ("relay", "switch", "light")  # written points whose value is on or off
_FOLLOW_EVERY_SECONDS = 1.0  # a moving roller is asked this often, to show its way
_FOLLOW_MAX_SECONDS = 120.0  # and at most this long after a command
_FOLLOW_STANDING = 2  # readings in a row that say "standing" end the following
_ROLLER_POINT = re.compile(r"(roller|cover)_(\d+)")
# the states that mean "moving": generation 1 reports the direction, later ones the action
_MOVING_GEN1 = frozenset({"open", "close"})
_MOVING_GEN2 = frozenset({"opening", "closing", "calibrating"})
_WOKEN_GAP_SECONDS = 60.0  # least time between two discoveries woken by changing states
# the whole of one write, from the call on and including the wait for the transaction; the
# platform's `execute_timeout_seconds` is not visible to a plugin, but the core cancels the
# write at that time anyway (the command then ends unconfirmed), so a smaller one cuts this short
WRITE_DEADLINE_SECONDS = 10.0
_GEN1_TARGETS = (_SHELLY_PATH, "/settings", "/status")
_GEN2_TARGETS = (_SHELLY_PATH, "/rpc/Shelly.GetConfig", "/rpc/Shelly.GetStatus")


@dataclass(slots=True)
class _Attempt:
    sent: bool = False  # the write request went to the client


@dataclass(frozen=True, slots=True)
class _Writer:
    """How one written point reaches the device: what kind it is, which channel, the limits of
    its value and where the status shows the value after the write."""

    kind: str  # relay | switch | roller | cover | light | brightness | pulse | go
    index: int
    minimum: int
    maximum: int
    # pulse: the path of the relay state (relays.N.ison / switch:N.output), a button has no
    # address of its own
    value_path: tuple[str, ...]
    action: OutputAction | None = None  # go: UP | DOWN | STOP

    @property
    def button(self) -> bool:
        return self.kind in ("pulse", "go")


# (point name pattern, kind, only generation, value point): generation 1 has relays and rollers,
# generation 2 switches and covers, 0 means both. The value point names the point whose address
# holds the value (a button has none of its own; `{}` stands for the channel number).
_WRITE_NAMES = (
    (re.compile(r"relay_(\d+)"), "relay", 1, None),
    (re.compile(r"roller_(\d+)_position"), "roller", 1, None),
    (re.compile(r"switch_(\d+)"), "switch", 2, None),
    (re.compile(r"cover_(\d+)_position"), "cover", 2, None),
    (re.compile(r"light_(\d+)"), "light", 0, None),
    (re.compile(r"light_(\d+)_brightness"), "brightness", 0, None),
    (re.compile(r"relay_(\d+)_pulse"), "pulse", 1, "relay_{}"),
    (re.compile(r"switch_(\d+)_pulse"), "pulse", 2, "switch_{}"),
    (re.compile(r"roller_(\d+)_(?:open|close|stop)"), "go", 1, None),
    (re.compile(r"cover_(\d+)_(?:open|close|stop)"), "go", 2, None),
)


def _write_kind(name: str, gen: int) -> tuple[str, int, str | None] | None:
    """Kind, channel and value point of a write point name for this generation."""
    for pattern, kind, only_gen, value_point in _WRITE_NAMES:
        match = pattern.fullmatch(name)
        if match is None or only_gen not in (0, min(gen, 2)):  # gen 3, 4 speak RPC like 2
            continue
        index = int(match.group(1))
        return kind, index, value_point.format(index) if value_point else name
    return None


def _writers(built: Built, gen: int) -> dict[str, _Writer]:
    addresses = built.profile.variants["http"].points
    found: dict[str, _Writer] = {}
    for name, write in built.profile.write_points().items():
        known = _write_kind(name, gen)
        if known is None:
            continue
        kind, index, source = known
        # a button without a state to look at (a roller) has no path
        path = tuple(str(addresses[source]["path"]).split(".")) if source in addresses else ()
        found[name] = _Writer(
            kind,
            index,
            int(write.minimum),
            int(write.maximum),
            path,
            write.action if kind == "go" else None,
        )
    return found


def _at(node: object, path: tuple[str, ...]) -> object:
    """The value at a status path; list entries are addressed by their number."""
    for key in path:
        if isinstance(node, Mapping):
            node = node.get(key)
        elif isinstance(node, list) and key.isdigit() and int(key) < len(node):
            node = node[int(key)]
        else:
            return None
    return node


def _request(gen: int, writer: _Writer, value: int) -> tuple[str, dict[str, str]]:
    """Target and query of a write, built from the catalog and the setpoint alone."""
    channel = str(writer.index)
    if writer.kind == "go":
        return _go_request(gen, writer.action, channel)
    if writer.kind == "pulse":  # the device switches back by itself after one second
        if gen == 1:
            return f"/relay/{channel}", {"turn": "on", "timer": "1"}
        return "/rpc/Switch.Set", {"id": channel, "on": "true", "toggle_after": "1"}
    if gen == 1:
        return _gen1_request(writer.kind, channel, value)
    return _gen2_request(writer.kind, channel, value)


def _go_request(gen: int, action: OutputAction | None, channel: str) -> tuple[str, dict[str, str]]:
    if gen == 1:
        go = {OutputAction.UP: "open", OutputAction.DOWN: "close"}.get(action, "stop")
        return f"/roller/{channel}", {"go": go}
    verb = {OutputAction.UP: "Open", OutputAction.DOWN: "Close"}.get(action, "Stop")
    return f"/rpc/Cover.{verb}", {"id": channel}


def _gen1_request(kind: str, channel: str, value: int) -> tuple[str, dict[str, str]]:
    switch = "on" if value else "off"
    if kind == "relay":
        return f"/relay/{channel}", {"turn": switch}
    if kind == "roller":
        return f"/roller/{channel}", {"go": "to_pos", "roller_pos": str(value)}
    if kind == "light":
        return f"/light/{channel}", {"turn": switch}
    return f"/light/{channel}", {"brightness": str(value)}


def _gen2_request(kind: str, channel: str, value: int) -> tuple[str, dict[str, str]]:
    flag = "true" if value else "false"
    if kind == "switch":
        return "/rpc/Switch.Set", {"id": channel, "on": flag}
    if kind == "cover":
        return "/rpc/Cover.GoToPosition", {"id": channel, "pos": str(value)}
    if kind == "light":
        return "/rpc/Light.Set", {"id": channel, "on": flag}
    return "/rpc/Light.Set", {"id": channel, "brightness": str(value)}


def _seconds(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _DEFAULT_INTERVAL
    return float(value) if 1 <= value <= 3600 else _DEFAULT_INTERVAL


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


class ShellyIntegration(DeviceIntegration):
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
        self._info: ShellyInfo | None = None
        self._status: Mapping[str, Any] = {}
        self._built: Built | None = None
        self._fingerprint: tuple[Any, ...] | None = None
        self._key: str | None = None
        self._last_error: str | None = None
        self._attempted = False
        self._device_changed: str | None = None  # when the MAC last changed (never the MAC)
        self._logged: set[str] = set()  # codes already logged in the current failure streak
        self._wake = asyncio.Event()  # set when the device is to be asked again at once
        self._was_unavailable = False
        self._writers: dict[str, _Writer] = {}  # written points of the last discovery
        self._followers: dict[str, asyncio.Future[None]] = {}  # per roller, while it moves

    async def discover(self) -> Discovery:
        # the device is known only after it was asked (see `run()`): nothing to register yet
        raise NotImplementedError

    def display_defaults(self, entities: Sequence[EntityDescription]) -> tuple[str, ...]:
        points = [entity.point for entity in entities]
        built = getattr(self, "_built", None)
        if built is None:  # not discovered yet (the testkit): the entities are all we know
            return default_display(points)
        written = {write.point for write in built.discovery.write_points}
        # a position is written only for a calibrated roller; the state then shows the movement
        uncalibrated = frozenset(
            p for p in points if POSITION_POINT.fullmatch(p) and p not in written
        )
        return default_display(points, uncalibrated)

    def describe(self) -> Mapping[str, Any]:
        """What the last discovery revealed. For the probe and the API, never for logs."""
        if not self._attempted:
            return {}
        info, built = self._info, self._built
        if info is None or built is None:
            return {"last_error": self._last_error, "device_changed": self._device_changed}
        return {
            "generation": info.gen,
            "model": info.model,
            "firmware": info.firmware,
            "mac": info.mac,
            "auth": info.auth,
            "components": sorted(entity.point for entity in built.discovery.entities),
            "unknown": list(built.unknown),
            "available_update": self._available_update(info, self._status),
            "last_error": self._last_error,
            "device_changed": self._device_changed,
        }

    @staticmethod
    def _available_update(info: ShellyInfo, status: Mapping[str, Any]) -> str | None:
        if info.gen == 1:
            update = _mapping(status.get("update"))
            return _text(update.get("new_version")) if update.get("has_update") is True else None
        available = _mapping(_mapping(status.get("sys")).get("available_updates"))
        return _text(_mapping(available.get("stable")).get("version"))

    # --- run -------------------------------------------------------------------------------

    async def run(self) -> None:
        context = self.context
        feed = context.subscribe_states()
        watcher = asyncio.ensure_future(self._watch_returns(feed))
        try:
            await self._loop()
        except PluginError as error:
            if error.code != "closed":
                raise
        finally:
            followers = list(self._followers.values())
            self._followers.clear()
            for task in (watcher, *followers):
                task.cancel()
            await asyncio.gather(watcher, *followers, return_exceptions=True)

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
        been replaced by another model) and when they turn valid again after that."""
        lost = 0
        losing = False
        async for view in feed:
            if feed.dropped > lost:
                if not losing:  # one warning per run of lost states
                    self.context.log.warning("shelly states lost: %d", feed.dropped - lost)
                losing = True
                lost = feed.dropped
                self._wake.set()  # a change of availability may be among them
            else:
                losing = False
            self._note_availability(view)

    def _note_availability(self, view: Any) -> None:
        """Wakes the discovery when a state of this device turns unavailable for the first
        time in a streak, or valid again after that."""
        if self._key is None or not view.entity_uid.startswith(self._uid_prefix()):
            return
        if view.quality is Quality.UNAVAILABLE:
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
            info, status = await self._ask()
            built = self._build(info, status)
            self._succeeded(info, status, built)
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

    async def _ask(self) -> tuple[ShellyInfo, Mapping[str, Any]]:
        async with self.context.connection().transaction(Priority.MANUAL) as client:
            shelly = await self._get(client, _SHELLY_PATH)
            gen = shelly.get("gen")
            targets = _GEN1_TARGETS if gen is None or gen == 1 else _GEN2_TARGETS
            settings = await self._get(client, targets[1])
            status = await self._get(client, targets[2])
        return parse_info(shelly, settings), status

    @staticmethod
    async def _get(client: Any, target: str) -> Mapping[str, Any]:
        response = await client.get(target)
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

    def _build(self, info: ShellyInfo, status: Mapping[str, Any]) -> Built:
        if not device_key(info.mac):
            raise CommunicationError("frame_error")
        return build(info, status, self._interval)

    def _failed(self, code: str) -> None:
        self._last_error = code
        if code not in self._logged:  # once per code and streak
            self._logged.add(code)
            self.context.log.warning("shelly_discovery_failed %s", code)

    def _succeeded(self, info: ShellyInfo, status: Mapping[str, Any], built: Built) -> None:
        context = self.context
        key = built.discovery.device_key
        changed = self._key is not None and key != self._key
        points = tuple(sorted(entity.point for entity in built.discovery.entities))
        # a calibration change adds or removes write points: the profile is handed over again
        writes = tuple(sorted(write.point for write in built.discovery.write_points))
        fingerprint = (key, info.firmware, info.model, points, writes)
        if fingerprint != self._fingerprint:
            context.use_profile(built.discovery, built.profile, "http")
            self._fingerprint = fingerprint
            if built.unknown:
                context.log.info("shelly_unknown_components count=%d", len(built.unknown))
        self._last_error = None
        self._logged.clear()
        if changed:
            context.log.warning("device_changed")
            self._device_changed = context.utc_now().isoformat()
            self._was_unavailable = False
        self._info, self._status, self._built = info, status, built
        self._writers = _writers(built, info.gen)
        self._key = key

    # --- writing ---------------------------------------------------------------------------

    async def write(self, point: str, value: Decimal) -> WriteResult:
        """Set a switch, roller position, light or brightness, or send a button, under one
        deadline of `WRITE_DEADLINE_SECONDS` for everything. When it runs out the work is
        cancelled and awaited (the transaction is free again, nothing runs on):
        `WriteRefused("write_deadline")` if the request never went to the client, `TimeoutError`
        if it did (the device may have acted). A work cut off without the deadline is a
        `CommunicationError`. A cancelled caller cancels the work and is cancelled itself."""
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
            result = work.result()
            self._follow(point)
            return result
        if not fired:  # cut off by something else than the deadline: nothing is known of it
            raise CommunicationError("connection_closed")
        if attempt.sent:
            raise TimeoutError("write_deadline")
        raise WriteRefused("write_deadline")

    async def _write(self, point: str, value: Decimal, attempt: _Attempt) -> WriteResult:
        """The work of `write`: set a point and read the device's status back (a button reads
        nothing back). Everything is checked before the first request: a refusal here never reached the
        device. A refusal by the device that is sure (401, 429, other 4xx) is a `WriteRefused`;
        anything uncertain (timeout, 5xx, a broken answer) is left to the caller as it is."""
        info, built = self._info, self._built
        if info is None or built is None:
            raise WriteRefused("device_unknown")
        writer = self._writers.get(point)
        if writer is None:
            raise WriteRefused("point_unknown")
        if not value.is_finite() or value != value.to_integral_value():
            raise WriteRefused("value_invalid")
        number = int(value)
        if not writer.minimum <= number <= writer.maximum:
            raise WriteRefused("value_invalid")
        target, query = _request(min(info.gen, 2), writer, number)
        status_target = str(built.profile.variants["http"].options["request"])
        async with self.context.connection().transaction(Priority.CONTROL) as client:
            # the device at this address must still be the one that was released
            answer = await self._get(client, _SHELLY_PATH)
            if device_key(str(answer.get("mac") or "")) != self._key:
                self._wake.set()  # discover again
                raise WriteRefused("device_changed")
            if writer.kind == "pulse":
                # a pulse on a relay that is on would switch it off after a second
                relay = _at(await self._get(client, status_target), writer.value_path)
                if relay is True:
                    raise WriteRefused("relay_on")
                if relay is not False:
                    raise WriteRefused("state_unknown")
            # never sent again, not even after the connection closed: the device may have acted
            attempt.sent = True  # set right before the request is awaited, nothing in between
            response = await client.get(target, query=query, once=True)
            self._check_write(response.status, client.has_credentials)
            if writer.button:  # nothing is read back: the answer of the device is the result
                return WriteResult(None)
            status = await self._get(client, status_target)
        readback = self._readback(status, writer)
        self._publish_readback(point, writer, readback)
        return WriteResult(readback)

    def _publish_readback(self, point: str, writer: _Writer, readback: Decimal | None) -> None:
        """The value just read from the device is a fresh reading: show it at once instead of at
        the next poll, which may be seconds away. The next poll publishes the same point again."""
        if readback is None or self._key is None:
            return
        value: bool | Decimal = bool(readback) if writer.kind in _SWITCH_KINDS else readback
        self.context.publish(self._key, point, value)

    def _follow(self, point: str) -> None:
        """After a command to a roller: show its position and movement while it goes, instead
        of at the next poll, which may be many seconds away."""
        match = _ROLLER_POINT.match(point)
        if match is None or self._built is None or self._info is None:
            return
        base = match.group(0)
        old = self._followers.pop(base, None)
        if old is not None:
            old.cancel()
        self._followers[base] = asyncio.ensure_future(self._follow_roller(base))

    async def _follow_roller(self, base: str) -> None:
        built, info = self._built, self._info
        if built is None or info is None:
            return
        target = str(built.profile.variants["http"].options["request"])
        moving = _MOVING_GEN1 if min(info.gen, 2) == 1 else _MOVING_GEN2
        standing = 0
        waited = 0.0
        try:
            while waited < _FOLLOW_MAX_SECONDS:
                await self.context.sleep(_FOLLOW_EVERY_SECONDS)
                waited += _FOLLOW_EVERY_SECONDS
                try:
                    async with self.context.connection().transaction(Priority.MANUAL) as client:
                        status = await self._get(client, target)
                except (PluginError, CommunicationError):
                    return  # closed, or the device does not answer: the regular poll takes over
                shown = self._publish_status(built, status, (f"{base}_position", f"{base}_state"))
                standing = standing + 1 if shown is not None and shown not in moving else 0
                if standing >= _FOLLOW_STANDING:
                    return
        finally:
            if self._followers.get(base) is asyncio.current_task():
                del self._followers[base]

    def _publish_status(
        self, built: Built, status: Mapping[str, Any], names: tuple[str, ...]
    ) -> str | None:
        """Publish the named points from a status answer; the text among them (the state of
        the roller) is returned."""
        addresses = built.profile.variants["http"].points
        shown = None
        for name in names:
            if name not in addresses or self._key is None:
                continue
            value = _at(status, tuple(str(addresses[name]["path"]).split(".")))
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                self.context.publish(self._key, name, Decimal(str(value)))
            elif isinstance(value, str):
                self.context.publish(self._key, name, value)
                shown = value
        return shown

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

    @staticmethod
    def _readback(status: Mapping[str, Any], writer: _Writer) -> Decimal | None:
        value = _at(status, writer.value_path)
        if isinstance(value, bool):
            return Decimal(int(value))
        if isinstance(value, (int, float)):
            return Decimal(str(value))
        return None

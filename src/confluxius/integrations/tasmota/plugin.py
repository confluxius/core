"""Device plugin `tasmota`: learns a device with Tasmota firmware over HTTP and reads it.

The device is asked once at the start, once a day, when its states turn `unavailable` and
after they came back; the plugin only sends GET requests to `/cm`: `Status 0` to learn the
device and, for a written relay, `Power<n> on|off` built from the catalog (never from text of
the caller or of the device). The cyclic reading is done by the scheduler from the profile that
`use_profile` hands over.

Logs carry codes only: never a MAC, address, name, body or exception text."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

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
    Priority,
    Quality,
    Setup,
    WriteRefused,
    WriteResult,
)
from confluxius.plugin_api.learned import (
    Rediscovery,
    WriteAttempt,
    check_write_status,
    json_document,
    write_with_deadline,
)
from confluxius.plugin_api.schema import Field

_TARGET = "/cm"
_DEFAULT_INTERVAL = 10.0
_DISPLAY_MAX = 5
# the whole of one write, from the call on and including the wait for the transaction; the
# platform's `execute_timeout_seconds` is not visible to a plugin, but the core cancels the
# write at that time anyway (the command then ends unconfirmed), so a smaller one cuts this short
WRITE_DEADLINE_SECONDS = 10.0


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
        # a sensor that is no longer in the answer only goes stale
        self._known = Rediscovery(context, lost=(Quality.UNAVAILABLE, Quality.STALE))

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
        if not self._known.attempted:
            return {}
        info, built = self._info, self._built
        if info is None or built is None:
            return {
                "last_error": self._known.last_error,
                "device_changed": self._known.device_changed,
            }
        return {
            "module": info.module,
            "firmware": info.firmware,
            "mac": info.mac,
            "components": sorted(entity.point for entity in built.discovery.entities),
            "unknown": list(built.unknown),
            "last_error": self._known.last_error,
            "device_changed": self._known.device_changed,
        }

    # --- run -------------------------------------------------------------------------------

    async def run(self) -> None:
        await self._known.run(self._learn)

    # --- discovery -------------------------------------------------------------------------

    async def _learn(self) -> None:
        status0 = await self._ask()
        info = parse_info(status0)
        if not device_key(info.mac):
            raise CommunicationError("frame_error")
        self._succeeded(info, build(info, status0, self._interval))

    async def _ask(self) -> Mapping[str, Any]:
        async with self.context.connection().transaction(Priority.MANUAL) as client:
            return await self._get(client, "Status 0")

    @staticmethod
    async def _get(client: Any, command: str) -> Mapping[str, Any]:
        response = await client.get(_TARGET, query={"cmnd": command})
        return json_document(response, client.has_credentials)

    def _succeeded(self, info: TasmotaInfo, built: Built) -> None:
        context = self.context
        key = built.discovery.device_key
        points = tuple(sorted(entity.point for entity in built.discovery.entities))
        writes = tuple(sorted(write.point for write in built.discovery.write_points))
        fingerprint = (key, info.firmware, info.module, points, writes)
        if fingerprint != self._fingerprint:
            context.use_profile(built.discovery, built.profile, "http")
            self._fingerprint = fingerprint
            if built.unknown:
                context.log.info("tasmota_sensors_left_out count=%d", len(built.unknown))
        self._known.follow(key)
        self._info, self._built = info, built

    # --- writing ---------------------------------------------------------------------------

    async def write(self, point: str, value: Decimal) -> WriteResult:
        """Switch a relay under one deadline of `WRITE_DEADLINE_SECONDS` for everything. When it
        runs out the work is cancelled and awaited (the transaction is free again, nothing runs
        on): `WriteRefused("write_deadline")` if the request never went to the client,
        `TimeoutError` if it did (the device may have acted). A work cut off without the deadline
        is a `CommunicationError`. A cancelled caller cancels the work and is cancelled itself."""
        return await write_with_deadline(
            self.context, WRITE_DEADLINE_SECONDS, lambda attempt: self._write(point, value, attempt)
        )

    async def _write(self, point: str, value: Decimal, attempt: WriteAttempt) -> WriteResult:
        """The work of `write`: switch a relay and read the states back. Everything is checked
        before the first request: a refusal here never reached the device. A refusal by the
        device that is sure (401, 429, other 4xx) is a `WriteRefused`; anything uncertain
        (timeout, 5xx) is left to the caller as it is."""
        built = self._built
        if built is None or self._known.key is None:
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
            if device_key(parse_info(answer).mac) != self._known.key:
                self._known.ask_again()
                raise WriteRefused("device_changed")
            # never sent again, not even after the connection closed: the device may have acted
            attempt.sent = True  # set right before the request is awaited, nothing in between
            response = await client.get(_TARGET, query={"cmnd": command}, once=True)
            check_write_status(response.status, client.has_credentials)
            try:
                states = await self._get(client, "Status 11")
            except CommunicationError as error:
                if error.code != "frame_error":  # a broken answer only leaves it unconfirmed
                    raise
                states = {}
        readback = _state_of(_mapping(states.get("StatusSTS")).get(key))
        if readback is not None:
            # a fresh reading: show it at once instead of at the next poll
            self.context.publish(self._known.key, point, bool(readback))
        return WriteResult(readback)

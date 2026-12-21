"""Device plugin `sma_energy_meter`: reads the Speedwire multicast packets of the SMA Energy
Meter and the Sunny Home Manager 2.0, keeps the packets of its serial number, throttles
publishing and reports silence.

Foreign and damaged packets are normal traffic on the shared port: they are dropped without
a log line. Logs carry codes only, never a serial number, bytes or values."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar

from confluxius.integrations.sma_energy_meter.catalog import (
    MANUFACTURER,
    MODEL,
    POINTS,
    build_profile,
    entity,
    raws,
)
from confluxius.integrations.sma_energy_meter.discovery import EntitySet
from confluxius.integrations.sma_energy_meter.feedback import message
from confluxius.integrations.sma_energy_meter.protocol import Telegram, parse
from confluxius.plugin_api import (
    Attachment,
    CommunicationError,
    DeviceIntegration,
    Discovery,
    EntityDescription,
    FieldError,
    Form,
    FormStep,
    Heard,
    Multicast,
    PluginContext,
    PluginError,
    Quality,
    Setup,
    Throttle,
)
from confluxius.plugin_api.schema import Field

GROUP = "239.12.255.254"
PORT = 9522
DEVICE_ABSENCE = 30.0  # seconds without a packet of this serial before the device is absent
LABEL = "SMA Energy Meter / Sunny Home Manager"
_RETRY_FIRST = 1.0
_RETRY_MAX = 30.0
_REATTACH_PAUSE = 1.0
_HINTS = ("setup.grid_role_once",)
_DISPLAY = ("import_power", "export_power", "import_energy", "export_energy")


def _text(value: Decimal) -> str:
    return format(value.normalize(), "f")


def identify(datagram: bytes) -> Heard | None:
    """The sender of a meter packet for the wizard; None for anything else. Never raises."""
    telegram = parse(datagram)
    if telegram is None:
        return None
    parts = []
    if (value := telegram.values.get("import_power")) is not None:
        parts.append(f"{_text(value)} W \N{DOWNWARDS ARROW}")
    if (value := telegram.values.get("export_power")) is not None:
        parts.append(f"{_text(value)} W \N{UPWARDS ARROW}")
    return Heard(address=str(telegram.serial), label=LABEL, summary=" \N{MIDDLE DOT} ".join(parts))


def _serial(address: str) -> str:
    """The serial number as the packets give it: without leading zeros."""
    return address.lstrip("0") or address


def _seconds(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0 <= value < float("inf") else None


class SmaEnergyMeterIntegration(DeviceIntegration):
    learns_devices = True  # the entities are known from the first packet (see `run()`)
    suggested_roles: ClassVar[Mapping[str, str]] = {
        "import_power": "grid_import",
        "export_power": "grid_export",
        "import_energy": "grid_import",
        "export_energy": "grid_export",
    }

    settings_schema = Field(
        kind="object",
        fields={
            "min_interval_seconds": Field(
                kind="number",
                minimum=0,
                maximum=86400,
                default=10,
                label_key="settings.min_interval_seconds.label",
                help_key="settings.min_interval_seconds.help",
            ),
        },
    )
    wizard = Setup(
        Attachment(kinds=("multicast",), multicast=Multicast(GROUP, PORT)),
        ("connection", "detect", "test", "name"),
        identify=identify,
    )
    form = Form(
        steps=(
            FormStep(key="timing", title_key="form.timing.title", fields=("min_interval_seconds",)),
        )
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context
        self._min_interval = _seconds(context.settings.get("min_interval_seconds", 10)) or 0.0
        self._throttle = Throttle(self._min_interval, {})
        self._entities = EntitySet()
        self._key = ""  # the serial of this device, from the connection
        self._registered = False
        self._last: Telegram | None = None
        self._last_heard = 0.0
        self._silent = False
        self._failing = False
        self._failed_total = 0  # packets the processing chain failed on
        self._last_frame: tuple[bytes, Telegram, datetime] | None = None  # for a feedback report
        self._backoff = _RETRY_FIRST
        self._invalid: dict[str, tuple[Quality, str | None]] = {}
        self._invalid_at: dict[str, float] = {}  # when a point was last published as invalid

    async def discover(self) -> Discovery:
        # the entities are known only from the first packet (see `run()`)
        raise NotImplementedError

    def display_defaults(self, entities: Sequence[EntityDescription]) -> tuple[str, ...]:
        shown = {e.point for e in entities}
        return tuple(point for point in _DISPLAY if point in shown)

    async def check(self, step: str, values: Mapping[str, Any]) -> Sequence[FieldError]:
        return ()

    def describe(self) -> Mapping[str, Any]:
        """What the last packet revealed. For the probe and the API, never for logs."""
        if self._last is None:
            return {}
        return {
            "manufacturer": MANUFACTURER,
            "model": MODEL,
            "susy_id": self._last.susy_id,
            "firmware": self._last.firmware,
            "known": sorted(self._last.values),
            "hints": list(_HINTS),
        }

    def feedback_message(self) -> Mapping[str, Any] | None:
        """The last packet for a feedback report, without the serial number; None before the
        first one."""
        if self._last_frame is None:
            return None
        return message(*self._last_frame, failed=self._failed_total)

    # --- run -------------------------------------------------------------------------------

    async def run(self) -> None:
        self._key = _serial(self.context.connection().address)
        self._last_heard = self.context.monotonic()  # a meter that never sends is silent too
        watchdog = asyncio.ensure_future(self._watch())
        try:
            await self._receive()
        except PluginError as error:
            if error.code != "closed":
                raise
        finally:
            watchdog.cancel()
            await asyncio.gather(watchdog, return_exceptions=True)

    async def _consume(self) -> None:
        async with self.context.connection().datagrams() as packets:
            async for datagram in packets:
                self._backoff = _RETRY_FIRST
                self._feed(datagram)

    async def _attempt(self) -> str:
        """One reception until it ends, and what follows: "stop", "again" or "backoff"."""
        context = self.context
        try:
            await self._consume()
        except PluginError as error:
            if error.code == "closed":
                return "stop"
            raise
        except CommunicationError as error:
            if error.code == "closed":
                return "stop"
            context.log.warning("sma_receive_error %s", error.code)
        except Exception as error:  # noqa: BLE001 - the reception must come back
            context.log.warning("sma_receive_error %s", type(error).__name__)
        else:
            await context.sleep(_REATTACH_PAUSE)
            return "again"
        return "backoff"

    async def _receive(self) -> None:
        self._backoff = _RETRY_FIRST
        while True:
            outcome = await self._attempt()
            if outcome == "stop":
                return
            if outcome == "backoff":
                await self.context.sleep(self._backoff)
                self._backoff = min(self._backoff * 2, _RETRY_MAX)

    def _feed(self, datagram: bytes) -> None:
        telegram = parse(datagram)
        if telegram is None or str(telegram.serial) != self._key:
            return  # foreign traffic or another meter: not an event
        try:
            self._handle(telegram)
        except Exception as error:
            if isinstance(error, PluginError) and error.code == "closed":
                raise
            self._failed_total += 1
            if not self._failing:  # once per run of failures, not per packet
                self._failing = True
                self.context.log.warning("sma_processing_failed %s", type(error).__name__)
            return
        self._failing = False
        self._last_frame = (datagram, telegram, self.context.utc_now())

    # --- packets ---------------------------------------------------------------------------

    def _handle(self, telegram: Telegram) -> None:
        context = self.context
        now = context.monotonic()
        key = self._key
        self._last = telegram
        self._last_heard = now
        if self._silent:
            self._silent = False
            self._throttle = Throttle(self._min_interval, {})
        present = {point: entity(point) for point in POINTS if point in telegram.values}
        changed = self._entities.update(present, now)
        if changed or not self._registered:
            self._register(telegram, key)
        results = context.evaluate(key, build_profile(present), raws(telegram.values))
        for point, result in results.items():
            if result.quality is Quality.VALID and isinstance(result.value, Decimal):
                counter = present[point].value_behavior == "total_increasing"
                self._publish_valid(key, point, result.value, now, counter)
            else:
                self._publish_invalid(key, point, result, now)

    def _publish_valid(
        self, key: str, point: str, number: Decimal, now: float, counter: bool
    ) -> None:
        value = self._throttle.offer(point, number, now, counter=counter)
        self._invalid.pop(point, None)
        if value is not None:
            self.context.publish(key, point, value)

    def _publish_invalid(self, key: str, point: str, result: Any, now: float) -> None:
        """Once per change, and like the valid values at most once per interval: a point that
        flips between valid and invalid is not published with every packet."""
        state = (result.quality, result.reason)
        if self._invalid.get(point) == state:
            return
        last = self._invalid_at.get(point)
        if last is not None and now - last < self._min_interval:
            return  # still not the published state: the next packet tries again
        self._invalid[point] = state
        self._invalid_at[point] = now
        self.context.publish(key, point, result.value, quality=result.quality)

    def _register(self, telegram: Telegram, key: str) -> None:
        self.context.register_device(
            Discovery(
                device_key=key,
                name=f"{MANUFACTURER} {key[-4:]}",
                manufacturer=MANUFACTURER,
                model=MODEL,
                firmware=telegram.firmware,
                entities=tuple(self._entities.entities.values()),
                push_interval_seconds=self._min_interval or None,
            )
        )
        self._registered = True

    # --- watchdog --------------------------------------------------------------------------

    async def _watch(self) -> None:
        context = self.context
        while True:
            await context.sleep(1.0)
            if self._silent or context.monotonic() - self._last_heard < DEVICE_ABSENCE:
                continue
            self._silent = True  # once per outage
            self._invalid.clear()
            self._invalid_at.clear()
            context.log.warning("sma_silent")
            for point in self._entities.entities:
                with contextlib.suppress(PluginError):
                    context.publish(self._key, point, None, quality=Quality.UNAVAILABLE)

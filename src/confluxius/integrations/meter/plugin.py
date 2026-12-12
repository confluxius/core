"""Device plugin `meter`: reads SML or D0 telegrams from a serial data stream, discovers the
entities from the OBIS codes, throttles publishing and reports silence.

Logs carry codes only: never a meter id, bytes, values or exception text."""

from __future__ import annotations

import asyncio
import contextlib
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar

from confluxius.integrations.meter.catalog import (
    build_profile,
    point_name,
    properties,
    raws,
)
from confluxius.integrations.meter.d0 import D0Error, parse_d0
from confluxius.integrations.meter.detect import StreamFramer
from confluxius.integrations.meter.discovery import EntitySet
from confluxius.integrations.meter.feedback import message
from confluxius.integrations.meter.sml import SmlError, parse_sml
from confluxius.integrations.meter.telegram import Telegram
from confluxius.integrations.meter.throttle import Throttle
from confluxius.plugin_api import (
    Attachment,
    CommunicationError,
    DeviceIntegration,
    Discovery,
    FieldError,
    Form,
    FormStep,
    PluginContext,
    PluginError,
    Quality,
    ReadGroup,
    Setup,
)
from confluxius.plugin_api.schema import Field

_RETRY_FIRST = 1.0
_RETRY_MAX = 30.0
_BUSY_RETRY = 30.0  # seconds before a stream that is claimed elsewhere is tried again
_REATTACH_PAUSE = 1.0
_DROP_LOG_INTERVAL = 60.0
_COUNTER = "total_increasing"
_HINT_COARSE = "meter.hint.coarse_counters"
_HINT_NO_ID = "meter.hint.no_meter_id"
_MAX_IDS = 8  # meters of one stream that are remembered (a stream normally has one)


def _seconds(value: object) -> float | None:
    """A finite number of seconds that is not negative, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0 <= value < float("inf") else None


class MeterIntegration(DeviceIntegration):
    learns_devices = True  # the device is known from its first telegram (see `run()`)
    # suggested roles for the setup wizard (point name -> role); optional, not part of the API
    suggested_roles: ClassVar[Mapping[str, str]] = {
        "obis_1_0_1_8_0_255": "grid_import",
        "obis_1_0_2_8_0_255": "grid_export",
    }

    settings_schema = Field(
        kind="object",
        fields={
            "format": Field(
                kind="choice",
                choices=("auto", "sml", "d0"),
                default="auto",
                label_key="settings.format.label",
                help_key="settings.format.help",
            ),
            "server_id": Field(
                kind="string",
                label_key="settings.server_id.label",
                help_key="settings.server_id.help",
            ),
            "min_interval_seconds": Field(
                kind="number",
                minimum=0,
                maximum=86400,
                default=10,
                label_key="settings.min_interval_seconds.label",
                help_key="settings.min_interval_seconds.help",
            ),
            "intervals": Field(
                kind="any",
                default={},
                label_key="settings.intervals.label",
                help_key="settings.intervals.help",
            ),
            "silence_seconds": Field(
                kind="number",
                minimum=2,
                maximum=86400,
                default=30,
                label_key="settings.silence_seconds.label",
                help_key="settings.silence_seconds.help",
            ),
        },
    )
    wizard = Setup(Attachment(kinds=("serial_stream",)), ("connection", "detect", "name"))
    form = Form(
        steps=(
            FormStep(key="meter", title_key="form.meter.title", fields=("format", "server_id")),
            FormStep(
                key="timing",
                title_key="form.timing.title",
                fields=("min_interval_seconds", "intervals", "silence_seconds"),
            ),
        )
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context
        settings = context.settings
        self._format = str(settings.get("format") or "auto")
        self._expected = str(settings.get("server_id") or "")
        self._min_interval = _seconds(settings.get("min_interval_seconds", 10)) or 0.0
        self._silence = _seconds(settings.get("silence_seconds", 30)) or 30.0
        self._intervals = self._read_intervals(settings.get("intervals"))
        self._throttle = self._new_throttle()
        self._entities = EntitySet()
        self._key: str | None = None  # the device of the stream: the id of its last telegram
        self._id_known = False  # `_key` is a meter number the meter itself sent
        self._id_ident = ""  # the ident line of the telegrams that carried that number
        self._known: OrderedDict[str, EntitySet] = OrderedDict()  # last `_MAX_IDS` devices
        self._registered: set[str] = set()
        self._last_valid: float | None = None
        self._silent = False
        self._last: Telegram | None = None
        self._last_frame: tuple[bytes, Telegram, datetime] | None = None  # for a feedback report
        self._dropped_total = 0  # telegrams lost so far, over all attachments
        self._dropped_logged = 0
        self._last_drop_log: float | None = None
        self._failed_total = 0  # telegrams the processing chain failed on
        self._failed_logged = 0
        self._last_failed_log: float | None = None
        self._busy = False  # the stream is claimed elsewhere (logged once per outage)
        self._backoff = _RETRY_FIRST  # the pause before the next claim after a failure
        self._stream = StreamFramer(self._format)
        self._error_type = ""  # type name of the last unexpected error, for the drop log
        self._invalid: dict[str, tuple[Quality, str | None]] = {}  # last non-valid published

    async def discover(self) -> Discovery:
        # the device is known only from its first telegram (see `run()`): nothing to register yet
        raise NotImplementedError

    @staticmethod
    def _read_intervals(raw: object) -> dict[str, float]:
        if not isinstance(raw, Mapping):
            return {}
        found: dict[str, float] = {}
        for code, seconds in raw.items():
            value = _seconds(seconds)
            if isinstance(code, str) and value is not None:
                found[point_name(code)] = value
        return found

    def _new_throttle(self) -> Throttle:
        return Throttle(self._min_interval, self._intervals)

    async def check(self, step: str, values: Mapping[str, Any]) -> Sequence[FieldError]:
        intervals = values.get("intervals")
        if intervals in (None, {}):
            return ()
        if not isinstance(intervals, Mapping):
            return (FieldError(("intervals",), "wrong_type", {"expected": "a mapping"}),)
        return tuple(
            FieldError(("intervals", str(code)), "too_small", {"minimum": 0})
            for code, seconds in intervals.items()
            if not isinstance(code, str) or _seconds(seconds) is None
        )

    def describe(self) -> Mapping[str, Any]:
        """What the last valid telegram revealed. For the probe and the API, never for logs."""
        if self._last is None:
            return {}
        props = properties(self._last)
        hints = [_HINT_COARSE] if props.coarse_counters else []
        if not self._id_known:
            hints.append(_HINT_NO_ID)
        return {
            "format": props.format,
            "server_id": props.server_id,
            "manufacturer": props.manufacturer,
            "firmware": props.firmware,
            "known": list(props.known),
            "unknown": list(props.unknown),
            "coarse_counters": props.coarse_counters,
            "hints": hints,
        }

    def feedback_message(self) -> Mapping[str, Any] | None:
        """The last telegram for a feedback report, without the meter number; None before
        the first one."""
        if self._last_frame is None:
            return None
        return message(*self._last_frame, dropped=self._dropped_total, failed=self._failed_total)

    # --- run -------------------------------------------------------------------------------

    async def run(self) -> None:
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
        """Claim the stream and feed its chunks until it ends."""
        context = self.context
        async with context.connection().stream() as chunks:
            async for chunk in chunks:  # a claim that fails raises on the first step
                self._backoff = _RETRY_FIRST
                if self._busy:
                    self._busy = False
                    context.log.info("stream_busy_cleared")
                self._feed(chunk)

    async def _wait_while_busy(self) -> None:
        if not self._busy:  # once per outage, not on every retry
            self._busy = True
            self.context.log.error("stream_busy")
        await self.context.sleep(_BUSY_RETRY)

    async def _attempt(self) -> str:
        """One claim of the stream until it ends, and what follows: "stop", "again" (claim
        it again at once) or "backoff" (after a growing pause)."""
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
            if error.code == "stream_busy":
                await self._wait_while_busy()
                return "again"
            context.log.warning("meter_stream_error %s", error.code)
        except Exception as error:  # noqa: BLE001 - the stream must come back
            context.log.warning("meter_stream_error %s", type(error).__name__)
        else:
            # the iteration ended without an error: claim the stream again after a pause
            await context.sleep(_REATTACH_PAUSE)
            return "again"
        return "backoff"

    async def _receive(self) -> None:
        self._backoff = _RETRY_FIRST
        while True:
            self._stream.reset()
            outcome = await self._attempt()
            if outcome == "stop":
                return
            if outcome == "backoff":
                await self.context.sleep(self._backoff)
                self._backoff = min(self._backoff * 2, _RETRY_MAX)

    def _count_drop(self, error: BaseException | None = None, count: int = 1) -> None:
        self._dropped_total += count
        if error is not None:
            self._error_type = type(error).__name__

    def _feed(self, chunk: bytes) -> None:
        stream = self._stream
        try:
            found = stream.feed(chunk)
        except Exception as error:  # noqa: BLE001 - one bad chunk must not end the stream
            self._count_drop(error)
            stream.reset()
            return
        if found.dropped:
            self._count_drop(count=found.dropped)
        parse = parse_sml if found.format == "sml" else parse_d0
        for frame in found.frames:
            try:
                telegram = parse(frame)
                self._handle(telegram)
                self._last_frame = (frame, telegram, self.context.utc_now())
                stream.succeeded()
            except (SmlError, D0Error):
                self._count_drop()
                stream.failed()
            except PluginError as error:
                if error.code == "closed":
                    raise
                self._count_drop(error)
                stream.failed()
            except Exception as error:  # noqa: BLE001 - one bad telegram must not end run()
                self._count_drop(error)
                stream.failed()
        self._log_dropped(self.context.monotonic())

    # --- telegrams -------------------------------------------------------------------------

    def _device_key(self, telegram: Telegram) -> str:
        """The meter number; without one the known number of the stream, else the ident line
        of the instance (two identical meters on two instances must not share entities)."""
        if telegram.real_id:
            return telegram.server_id
        if self._key is not None and self._id_known and telegram.ident == self._id_ident:
            return self._key  # a short data set that omits the number: still the same meter
        return f"{self.context.instance_id}:{telegram.ident}"

    def _switch(self, key: str, telegram: Telegram) -> None:
        """The stream now carries another device. Only a device not seen lately is news."""
        entities = self._known.pop(key, None)
        if entities is None:
            if self._key is not None or (self._expected and telegram.server_id != self._expected):
                self.context.log.warning("meter_changed")
            entities = EntitySet()
            while len(self._known) >= _MAX_IDS:
                old, _ = self._known.popitem(last=False)
                self._registered.discard(old)
        self._known[key] = entities
        self._entities = entities
        self._key = key
        self._id_known = False  # set again below if this telegram carries the number
        self._invalid.clear()
        self._throttle = self._new_throttle()

    def _handle(self, telegram: Telegram) -> None:
        context = self.context
        now = context.monotonic()
        key = self._device_key(telegram)
        profile = build_profile(telegram)
        if key != self._key:
            self._switch(key, telegram)
        if telegram.real_id:
            self._id_known = True
            self._id_ident = telegram.ident
        self._last = telegram
        self._last_valid = now
        self._silent = False
        present = {
            point: item.entity for point, item in profile.points.items() if item.entity is not None
        }
        changed = self._entities.update(present, now)
        if changed or key not in self._registered:
            self._register(telegram, key)
        try:
            results = context.evaluate(key, profile, raws(telegram))
        except PluginError as error:
            if error.code in ("closed", "unknown_device"):
                raise
            self._failed_total += 1  # logged once per minute with the count
            return
        for point, result in results.items():
            if result.quality is Quality.VALID and isinstance(result.value, Decimal):
                counter = present[point].value_behavior == _COUNTER
                self._publish_valid(key, point, result.value, now, counter)
            else:
                self._publish_invalid(key, point, result)

    def _publish_valid(
        self, key: str, point: str, number: Decimal, now: float, counter: bool
    ) -> None:
        value = self._throttle.offer(point, number, now, counter=counter)
        self._invalid.pop(point, None)
        if value is not None:
            self.context.publish(key, point, value)

    def _publish_invalid(self, key: str, point: str, result: Any) -> None:
        # a lasting problem is reported once, not on every telegram
        state = (result.quality, result.reason)
        if self._invalid.get(point) != state:
            self._invalid[point] = state
            self.context.publish(key, point, result.value, quality=result.quality)

    def _register(self, telegram: Telegram, key: str) -> None:
        props = properties(telegram)
        entities = tuple(self._entities.entities.values())
        known = {description.point for description in entities}
        groups = tuple(
            ReadGroup(name=point, points=(point,), interval_seconds=seconds)
            for point, seconds in self._intervals.items()
            if point in known and seconds > 0
        )
        self.context.register_device(
            Discovery(
                device_key=key,
                name=f"{props.manufacturer} {key[-8:]}".strip(),
                manufacturer=props.manufacturer,
                firmware=props.firmware,
                entities=entities,
                read_groups=groups,
                push_interval_seconds=self._min_interval or None,
            )
        )
        self._registered.add(key)

    # --- watchdog and logging --------------------------------------------------------------

    async def _watch(self) -> None:
        context = self.context
        while True:
            await context.sleep(1.0)
            now = context.monotonic()
            self._log_dropped(now)
            if self._silent or self._last_valid is None or self._key is None:
                continue
            if now - self._last_valid < self._silence:
                continue
            self._silent = True  # once per outage
            self._stream.redetect()  # an `auto` stream may carry another meter afterwards
            self._throttle = self._new_throttle()  # the first value after it passes at once
            self._invalid.clear()
            context.log.warning("meter_silent")
            for point in self._entities.entities:
                with contextlib.suppress(PluginError):
                    context.publish(self._key, point, None, quality=Quality.UNAVAILABLE)

    def _log_dropped(self, now: float) -> None:
        count = self._dropped_total - self._dropped_logged
        if count > 0 and (
            self._last_drop_log is None or now - self._last_drop_log >= _DROP_LOG_INTERVAL
        ):
            self._last_drop_log = now
            self._dropped_logged = self._dropped_total
            if self._error_type:
                self.context.log.warning("meter_dropped count=%d error=%s", count, self._error_type)
                self._error_type = ""
            else:
                self.context.log.warning("meter_dropped count=%d", count)
        failed = self._failed_total - self._failed_logged
        if failed > 0 and (
            self._last_failed_log is None or now - self._last_failed_log >= _DROP_LOG_INTERVAL
        ):
            self._last_failed_log = now
            self._failed_logged = self._failed_total
            self.context.log.warning("meter_processing_failed count=%d", failed)

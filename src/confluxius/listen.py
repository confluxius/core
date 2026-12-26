"""Passive listening on a serial port (`--listen DEVICE`): try the usual serial settings one
after another and read until a valid SML or D0 telegram shows up.

Strictly read-only: the transport is only opened, read and closed, nothing is ever written.
A device that a configured resource uses is refused, so a running setup is never disturbed."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from confluxius.core.clock import Clock
from confluxius.core.streams import READ_COALESCE_SECONDS
from confluxius.core.transport import Transport
from confluxius.integrations.meter.catalog import MeterProperties
from confluxius.integrations.meter.detect import Detector
from confluxius.platform.ports import configured_resource, list_system_ports, port_denied
from confluxius.transports.serial import SerialTransport

_IDLE_SLICE = 0.05  # pause after a read that returned at once without data
_POLL_SECONDS = 0.5
_CLOSE_SECONDS = 1.0


@dataclass(frozen=True, slots=True)
class SerialSettings:
    baudrate: int
    bytesize: int
    parity: str
    stopbits: int


PROBE_ORDER: tuple[SerialSettings, ...] = (
    SerialSettings(9600, 8, "N", 1),
    SerialSettings(9600, 7, "E", 1),
    SerialSettings(2400, 8, "N", 1),
    SerialSettings(4800, 7, "E", 1),
    SerialSettings(19200, 8, "N", 1),
    SerialSettings(300, 7, "E", 1),
)


class ListenError(Exception):
    """`code` is `port_configured` (a configuration problem), `port_denied`
    (no permission) or `resource_unavailable`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _default_factory(device: str, settings: SerialSettings) -> Transport:
    return SerialTransport(device, **asdict(settings))


def configured_user(device: str, configured: Mapping[str, str]) -> str | None:
    """The resource that uses `device`: by its name, its resolved path, or as the stable name
    of the same port."""
    if not configured:
        return None
    found = configured_resource(device, configured)
    if found is not None:
        return found
    for port in list_system_ports(configured):
        if device in (port.device, port.path) and port.busy and port.busy.startswith("resource:"):
            return port.busy.removeprefix("resource:")
    return None


async def _read(
    transport: Transport, seconds: float, clock: Clock
) -> tuple[MeterProperties | None, str]:
    detector = Detector()
    start = clock.monotonic()
    deadline = start + seconds
    received = False
    try:
        while True:
            now = clock.monotonic()
            remaining = deadline - now
            if remaining <= 0:
                break
            wait = min(remaining, _POLL_SECONDS)
            chunk = await transport.read_some(wait)
            if not chunk:
                spent = clock.monotonic() - now
                if spent < wait / 2:  # returned early with nothing: do not spin
                    await clock.sleep(min(max(_IDLE_SLICE - spent, 0.0), remaining))
                continue
            received = True
            found = detector.feed(chunk)
            if found is not None:
                return found, "found"
            await clock.sleep(min(READ_COALESCE_SECONDS, max(deadline - clock.monotonic(), 0.0)))
    except OSError:
        return None, "read_error" if received else "no_data"
    return None, "no_telegram" if received else "no_data"


async def listen(
    device: str,
    *,
    settings: Sequence[SerialSettings] = PROBE_ORDER,
    seconds: float = 4.0,
    clock: Clock,
    configured: Mapping[str, str] | None = None,
    transport_factory: Callable[[str, SerialSettings], Transport] = _default_factory,
) -> dict[str, Any]:
    """Listen on `device` with each setting for `seconds`, stop at the first valid telegram."""
    if configured_user(device, configured or {}) is not None:
        raise ListenError("port_configured")
    tried: list[dict[str, Any]] = []
    found: dict[str, Any] | None = None
    for setting in settings:
        transport = transport_factory(device, setting)
        try:
            try:
                await transport.open()
            except OSError:
                code = "port_denied" if port_denied(device) else "resource_unavailable"
                raise ListenError(code) from None
            properties, outcome = await _read(transport, seconds, clock)
        finally:
            await transport.close(timeout=_CLOSE_SECONDS)
        tried.append({**asdict(setting), "outcome": outcome})
        if properties is not None:
            found = {
                **asdict(setting),
                "format": properties.format,
                "server_id": properties.server_id,
                "manufacturer": properties.manufacturer,
                "known": list(properties.known),
                "unknown": list(properties.unknown),
                "coarse_counters": properties.coarse_counters,
            }
            break
        if outcome == "read_error":
            break  # the port failed under us: further settings would not tell more
    return {"device": device, "found": found, "tried": tried}

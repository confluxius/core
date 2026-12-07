"""Listens on a serial port and keeps the raw bytes. Nothing is ever written to the port."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict

from confluxius.core.clock import Clock
from confluxius.core.streams import READ_COALESCE_SECONDS
from confluxius.core.transport import Transport
from confluxius.integrations.meter.d0 import D0Error, parse_d0
from confluxius.integrations.meter.detect import StreamFramer
from confluxius.integrations.meter.sml import SmlError, parse_sml
from confluxius.listen import PROBE_ORDER, ListenError, SerialSettings, configured_user
from confluxius.submission.anonymize_meter import anonymize_d0_frame, anonymize_sml_frame
from confluxius.submission.link import CaptureError
from confluxius.transports.serial import SerialTransport

MAX_SECONDS = 60.0
MAX_BYTES = 64 * 1024
MAX_UNKNOWN_BYTES = 4096
FRAMES = 3
_POLL_SECONDS = 0.5
_CLOSE_SECONDS = 1.0
_IDLE_SECONDS = 0.05  # pause after a read that returned at once without data


def _serial(device: str, settings: SerialSettings) -> Transport:
    return SerialTransport(device, **asdict(settings))


def _anonymized(kind: str | None, frame: bytes) -> bytes | None:
    """The frame without the meter number; None if it is not a valid telegram."""
    try:
        if kind == "sml":
            parse_sml(frame)
            return anonymize_sml_frame(frame)
        parse_d0(frame)
        return anonymize_d0_frame(frame)
    except (SmlError, D0Error, ValueError, IndexError):
        return None  # hostile or broken bytes are simply not a telegram


def _keep(framer: StreamFramer, chunk: bytes, frames: list[bytes]) -> str | None:
    """Add the valid telegrams that `chunk` completes; their format, None if none was added."""
    found = framer.feed(chunk)
    kind: str | None = None
    for frame in found.frames:
        clean = _anonymized(found.format, frame)
        if clean is None:
            framer.failed()
        elif len(frames) < FRAMES:
            framer.succeeded()
            kind = found.format
            frames.append(clean)
    return kind


async def _listen(
    transport: Transport, seconds: float, clock: Clock
) -> tuple[bytes, str | None, list[bytes]]:
    """What arrived, and the first valid telegrams (anonymised) with their format."""
    framer = StreamFramer("auto")
    raw = bytearray()
    kind: str | None = None
    frames: list[bytes] = []
    deadline = clock.monotonic() + seconds
    while len(frames) < FRAMES and len(raw) < MAX_BYTES:
        now = clock.monotonic()
        if now >= deadline:
            break
        wait = min(deadline - now, _POLL_SECONDS)
        try:
            chunk = await transport.read_some(wait)
        except OSError:
            break
        if not chunk:
            if clock.monotonic() - now < wait / 2:  # returned early: do not spin
                await clock.sleep(_IDLE_SECONDS)
            continue
        raw += chunk[: MAX_BYTES - len(raw)]
        kind = _keep(framer, chunk, frames) or kind
        await clock.sleep(min(READ_COALESCE_SECONDS, max(deadline - clock.monotonic(), 0.0)))
    return bytes(raw), kind, frames


def _entry(settings: SerialSettings, kind: str | None, data: bytes) -> dict:
    return {**asdict(settings), "format": kind, "hex": data.hex()}


async def capture_serial(
    device: str,
    *,
    clock: Clock,
    seconds: float = 10.0,
    settings: Sequence[SerialSettings] = PROBE_ORDER,
    configured: Mapping[str, str] | None = None,
    transport_factory: Callable[[str, SerialSettings], Transport] = _serial,
) -> tuple[dict, str, list[str]]:
    """The data of a snapshot, its anonymisation state and what was replaced.

    At the first setting with a valid telegram only the telegrams are kept. Otherwise the
    beginning of what each setting delivered is kept, and nobody can vouch for its content."""
    if configured_user(device, configured or {}) is not None:
        raise ListenError("port_configured")
    each = min(seconds, MAX_SECONDS / len(settings))
    unknown: list[dict] = []
    for setting in settings:
        transport = transport_factory(device, setting)
        try:
            try:
                await transport.open()
            except OSError:
                raise ListenError("resource_unavailable") from None
            raw, kind, frames = await _listen(transport, each, clock)
        finally:
            await transport.close(timeout=_CLOSE_SECONDS)
        if frames:
            data = {"captures": [_entry(setting, kind, b"".join(frames))]}
            return data, "checked", ["meter number"]
        if raw:
            unknown.append(_entry(setting, None, raw[:MAX_UNKNOWN_BYTES]))
    if not unknown:
        raise CaptureError("no_answer")
    return {"captures": unknown}, "unchecked", []

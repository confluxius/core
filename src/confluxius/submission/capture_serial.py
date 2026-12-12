"""Listens on a serial port and keeps the raw bytes. Nothing is ever written to the port."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict

from confluxius.core.clock import Clock
from confluxius.core.streams import READ_COALESCE_SECONDS
from confluxius.core.transport import Transport
from confluxius.integrations.meter.anonymize import anonymize_d0_frame, anonymize_sml_frame
from confluxius.integrations.meter.d0 import D0Error, parse_d0
from confluxius.integrations.meter.detect import StreamFramer
from confluxius.integrations.meter.sml import SmlError, parse_sml
from confluxius.listen import PROBE_ORDER, ListenError, SerialSettings, configured_user
from confluxius.submission.link import CaptureError
from confluxius.transports.serial import SerialTransport

MAX_SECONDS = 60.0
MAX_BYTES = 64 * 1024
MAX_UNKNOWN_BYTES = 4096
FRAMES = 3
_POLL_SECONDS = 0.5
_CLOSE_SECONDS = 1.0
_IDLE_SECONDS = 0.05  # pause after a read that returned at once without data
# a pause that ends a piece of a timed capture: 3.5 characters, as Modbus RTU counts, but no
# less than what a computer can tell apart from the delay of its own reading
_PAUSE_CHARACTERS = 3.5
_LEAST_PAUSE_SECONDS = 0.005
_SUSPECT_SHARE = 0.5  # more of one byte value than this hints at wrong line settings
_SUSPECT_LEAST = 32  # too few bytes say nothing
_ERRORS_LEAST = 3  # line errors that hint at wrong settings: at least these many
_ERRORS_SHARE = 0.02  # and at least this share of the bytes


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
    transport: Transport, seconds: float, clock: Clock, *, timed: bool = False
) -> tuple[bytes, str | None, list[bytes], list[tuple[float, int]]]:
    """What arrived, the first valid telegrams (anonymised) with their format, and when each
    read returned how many of the bytes kept. `timed` reads without a pause after a read, so
    that the times tell where the line was quiet."""
    framer = StreamFramer("auto")
    raw = bytearray()
    kind: str | None = None
    frames: list[bytes] = []
    arrivals: list[tuple[float, int]] = []
    start = clock.monotonic()
    deadline = start + seconds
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
        kept = chunk[: MAX_BYTES - len(raw)]
        raw += kept
        arrivals.append((clock.monotonic() - start, len(kept)))
        kind = _keep(framer, chunk, frames) or kind
        if not timed:
            await clock.sleep(min(READ_COALESCE_SECONDS, max(deadline - clock.monotonic(), 0.0)))
    return bytes(raw), kind, frames, arrivals


def _entry(settings: SerialSettings, kind: str | None, data: bytes) -> dict:
    return {**asdict(settings), "format": kind, "hex": data.hex()}


def _pieces(raw: bytes, arrivals: list[tuple[float, int]], settings: SerialSettings) -> list[str]:
    """The bytes cut where the line was quiet, each piece as `seconds: hex` with the time its
    first read returned, counted from the start of listening."""
    # start bit, data bits, parity bit if any, stop bits
    bits = 1 + settings.bytesize + (settings.parity != "N") + settings.stopbits
    character = bits / settings.baudrate
    pause = max(_PAUSE_CHARACTERS * character, _LEAST_PAUSE_SECONDS)
    pieces: list[tuple[float, bytearray]] = []
    at, last = 0, 0.0
    for returned, count in arrivals:
        chunk = raw[at : at + count]
        at += count
        began = returned - count * character  # the first byte of the read, estimated
        if pieces and began - last < pause:
            pieces[-1][1].extend(chunk)
        else:
            pieces.append((returned, bytearray(chunk)))
        last = returned
    return [f"{returned:.3f}: {chunk.hex(' ')}" for returned, chunk in pieces]


def _counts(transport: Transport) -> dict[str, int] | None:
    """The line errors the port counted so far, where it can tell them."""
    counted = getattr(transport, "line_errors", None)
    return counted() if callable(counted) else None


def _errors(before: dict[str, int] | None, after: dict[str, int] | None) -> dict[str, int] | None:
    if before is None or after is None:
        return None
    return {name: after[name] - before[name] for name in after}


def _suspect(raw: bytes, errors: dict[str, int] | None = None) -> str | None:
    """Many frame or parity errors, or mostly 0x00 or 0xFF: what a line read with the wrong
    baud rate or parity looks like."""
    if errors is not None:
        wrong = errors["frame"] + errors["parity"]
        if wrong >= max(_ERRORS_LEAST, _ERRORS_SHARE * len(raw)):
            return "line_errors"
    if len(raw) < _SUSPECT_LEAST:
        return None
    for value, name in ((0x00, "zero_bytes"), (0xFF, "ff_bytes")):
        if raw.count(value) > _SUSPECT_SHARE * len(raw):
            return name
    return None


def _timed_entry(
    settings: SerialSettings,
    raw: bytes,
    arrivals: list[tuple[float, int]],
    errors: dict[str, int] | None,
) -> dict:
    entry = {**asdict(settings), "format": None, "pieces": _pieces(raw, arrivals, settings)}
    if errors is not None:
        entry["line_errors"] = errors
    suspect = _suspect(raw, errors)
    return entry if suspect is None else {**entry, "suspect": suspect}


async def capture_serial(
    device: str,
    *,
    clock: Clock,
    seconds: float = 10.0,
    settings: Sequence[SerialSettings] = PROBE_ORDER,
    configured: Mapping[str, str] | None = None,
    transport_factory: Callable[[str, SerialSettings], Transport] = _serial,
    timed: bool = False,
) -> tuple[dict, str, list[str]]:
    """The data of a snapshot, its anonymisation state and what was replaced.

    At the first setting with a valid telegram only the telegrams are kept. Otherwise the
    beginning of what each setting delivered is kept, and nobody can vouch for its content;
    `timed` (one setting, a device that answers others) keeps all of it, in pieces with times."""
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
            before = _counts(transport)
            raw, kind, frames, arrivals = await _listen(transport, each, clock, timed=timed)
            errors = _errors(before, _counts(transport))
        finally:
            await transport.close(timeout=_CLOSE_SECONDS)
        if frames:
            data = {"captures": [_entry(setting, kind, b"".join(frames))]}
            return data, "checked", ["meter number"]
        if raw and timed:
            unknown.append(_timed_entry(setting, raw, arrivals, errors))
        elif raw:
            unknown.append(_entry(setting, None, raw[:MAX_UNKNOWN_BYTES]))
    if not unknown:
        raise CaptureError("no_answer")
    return {"captures": unknown}, "unchecked", []

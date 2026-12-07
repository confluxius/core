"""Format detection and one-shot analysis of a captured byte stream.

`locate` is the rule the plugin uses for `auto`: the SML start escape decides SML, a plausible
D0 ident line decides D0. A lone "/" is not enough, it occurs in SML binary data."""

from __future__ import annotations

import re
from typing import NamedTuple

from confluxius.integrations.meter.catalog import MeterProperties, properties
from confluxius.integrations.meter.d0 import D0Error, D0Framer, parse_d0
from confluxius.integrations.meter.sml import SmlError, SmlFramer, parse_sml

SML_START = b"\x1b\x1b\x1b\x1b\x01\x01\x01\x01"
D0_IDENT = re.compile(rb"/[A-Za-z]{3}[0-9A-Z][\x20-\x7e]{0,123}\r\n")  # at most 128 characters


def locate(data: bytes, fmt: str = "auto") -> tuple[str, int] | None:
    """The format and the offset where its telegram starts; None while undecided."""
    sml = data.find(SML_START) if fmt in ("auto", "sml") else -1
    d0 = D0_IDENT.search(data) if fmt in ("auto", "d0") else None
    if sml >= 0 and (d0 is None or sml < d0.start()):
        return "sml", sml
    if d0 is not None:
        return "d0", d0.start()
    return None


_WINDOW = 256  # undecided bytes kept: a partial start or ident line fits
_FUTILE_FRAMES = 5  # dropped frames in a row before the first valid telegram: detect anew


class StreamFrames(NamedTuple):
    format: str | None  # "sml" or "d0" for the frames; None while the format is undecided
    frames: list[bytes]
    dropped: int  # frames the framer gave up in this call


class StreamFramer:
    """The framing of one byte stream, shared by the plugin and the `Detector`.

    With a fixed format one framer is used from the start. With `auto` the format is decided
    from the stream and one framer keeps its state, so no byte is parsed twice. A wrong guess
    is given up by two rules: the SML start escape beats a D0 guess (a D0 framer would swallow
    the SML bytes and, without a "/" in them, stay silent for ever), and `_FUTILE_FRAMES`
    dropped or unparsable frames before the first valid telegram start the detection anew.
    The caller reports what it made of the frames: `failed()` and `succeeded()`."""

    def __init__(self, fmt: str = "auto") -> None:
        self._fmt = fmt
        self.reset()

    def reset(self) -> None:
        """Forget everything: a new attachment, or a stream that went quiet."""
        self._pending = b""
        self._futile = 0
        self._seen_dropped = 0
        self._proven = False
        self._framer: SmlFramer | D0Framer | None = None
        if self._fmt != "auto":
            self._framer = SmlFramer() if self._fmt == "sml" else D0Framer()

    def redetect(self) -> None:
        """After a silence an `auto` stream may carry another meter: decide the format anew."""
        if self._fmt == "auto":
            self.reset()

    @property
    def format(self) -> str | None:
        framer = self._framer
        if framer is None:
            return None
        return "sml" if isinstance(framer, SmlFramer) else "d0"

    def feed(self, chunk: bytes) -> StreamFrames:
        framer = self._framer
        dropped = 0
        if framer is None:
            data = self._pending + chunk
            found = locate(data)
            if found is None:
                self._pending = data[-_WINDOW:]
                return StreamFrames(None, [], 0)
            kind, start = found
            if kind == "d0" and SML_START in data[start:]:
                kind, start = "sml", data.index(SML_START, start)  # more specific than a "/" line
            framer = self._framer = SmlFramer() if kind == "sml" else D0Framer()
            self._seen_dropped = 0
            data = data[start:]
        elif isinstance(framer, D0Framer) and self._fmt == "auto":
            window = self._pending + chunk
            sml = window.find(SML_START)
            if sml >= 0:
                dropped += framer.dropped - self._seen_dropped
                framer = self._framer = SmlFramer()
                self._seen_dropped = 0
                self._futile = 0
                data = window[sml:]
            else:
                data = chunk
        else:
            data = chunk
        # a split SML escape for the D0 check (an SML framer finds its start itself)
        self._pending = (
            (self._pending + chunk)[-(len(SML_START) - 1) :]
            if isinstance(framer, D0Framer)
            else b""
        )
        frames = framer.feed(data)
        new = framer.dropped - self._seen_dropped
        self._seen_dropped = framer.dropped
        dropped += new
        self._futile += new
        kind = self.format
        self._give_up_a_wrong_guess()
        return StreamFrames(kind, frames, dropped)

    def failed(self, count: int = 1) -> None:
        """A frame could not be parsed or handled."""
        self._futile += count
        self._give_up_a_wrong_guess()

    def succeeded(self) -> None:
        """A frame was a valid telegram: the format is right."""
        self._proven = True
        self._futile = 0

    def _give_up_a_wrong_guess(self) -> None:
        if self._fmt == "auto" and not self._proven and self._futile >= _FUTILE_FRAMES:
            self.reset()


class Detector:
    """Feed chunks of a stream; returns the properties of the first valid telegram."""

    def __init__(self, fmt: str = "auto") -> None:
        self._stream = StreamFramer(fmt)

    def feed(self, chunk: bytes) -> MeterProperties | None:
        try:
            found = self._stream.feed(chunk)
            parse = parse_sml if found.format == "sml" else parse_d0
            for frame in found.frames:
                try:
                    return properties(parse(frame))
                except (SmlError, D0Error):
                    self._stream.failed()  # a bad telegram does not end the search
        except Exception:  # noqa: BLE001 - hostile bytes are simply not a telegram
            self._stream.reset()
        return None


def detect(data: bytes, fmt: str = "auto") -> MeterProperties | None:
    """The properties of the first valid telegram in `data`, or None. Never raises."""
    return Detector(fmt).feed(data)

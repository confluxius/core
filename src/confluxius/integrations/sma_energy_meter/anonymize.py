"""The serial number of an SMA meter, hidden for anything that leaves the home."""

from __future__ import annotations

_KEEP = 4


def anonymize_serial(serial: str | int) -> str:
    """All digits but the last four replaced by `X`: `1900000001` -> `XXXXXX0001`."""
    text = str(serial)
    return "X" * max(len(text) - _KEEP, 0) + text[-_KEEP:]


_SERIAL_AT = slice(
    20, 24
)  # the serial number in a meter packet: after the header, protocol id and SUSy-ID


def anonymize_packet(datagram: bytes) -> bytes | None:
    """The packet with its serial number zeroed (same length); None if it is too short to hold
    one."""
    if len(datagram) < _SERIAL_AT.stop:
        return None
    return (
        datagram[: _SERIAL_AT.start]
        + bytes(_SERIAL_AT.stop - _SERIAL_AT.start)
        + datagram[_SERIAL_AT.stop :]
    )

"""The status requests of batteries with Bluetooth: one fixed request for each model and the check
of its answer. These requests are all this adapter can send; none of them changes a setting."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from confluxius.plugin_api import CRC16_MODBUS


class FrameError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Status:
    """`size` is the length of the whole answer, `data` that of what `check` returns."""

    request: bytes
    notify: tuple[str, ...]
    write_to: str
    response: bool  # whether the device confirms the request
    settle: float  # seconds between subscribing and asking
    size: int
    data: int
    check: Callable[[bytes], bytes]


_SUM_HEAD = bytes.fromhex("000065019355aa")
_REGISTER_HEAD = bytes.fromhex("d2037c")
_CELL_COUNT = 49  # the register with the number of cells
_CELLS = 8


def _check_sum(frame: bytes) -> bytes:
    """The whole frame: the description counts its bytes from the start of the answer."""
    if not frame.startswith(_SUM_HEAD):
        raise FrameError("head")
    if sum(frame[:-1]) & 0xFF != frame[-1]:
        raise FrameError("checksum")
    return frame


def _check_registers(frame: bytes) -> bytes:
    """The registers without head and check sum. The places of the values are known only for
    packs of eight cells: another number is refused instead of guessed."""
    if not frame.startswith(_REGISTER_HEAD):
        raise FrameError("head")
    if CRC16_MODBUS.compute(frame[:-2]).to_bytes(2, "little") != frame[-2:]:
        raise FrameError("checksum")
    data = frame[len(_REGISTER_HEAD) : -2]
    if int.from_bytes(data[2 * _CELL_COUNT : 2 * _CELL_COUNT + 2], "big") != _CELLS:
        raise FrameError("cells")
    return data


STATUS: Mapping[str, Status] = MappingProxyType(
    {
        "power_queen": Status(
            request=bytes.fromhex("000004011355aa17"),
            notify=("ffe1",),
            write_to="ffe1",
            response=False,
            settle=0.0,
            size=105,
            data=105,
            check=_check_sum,
        ),
        "hysincere": Status(
            request=bytes.fromhex("d2030000003ed7b9"),
            notify=("fff1", "fff4"),
            write_to="fff2",
            response=True,
            settle=1.0,
            size=129,
            data=124,
            check=_check_registers,
        ),
    }
)

"""Reading contract between the core and protocol adapters."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

from confluxius.plugin_api.vocabulary import Quality

# Raw data of one point as the adapter delivers it, per addressing kind:
# registers (or bits), bytes, text, or an already parsed scalar.
Raw = tuple[int, ...] | tuple[bool, ...] | bytes | str | Decimal | bool


class StageFailure(Exception):
    """A stage could not produce a valid value; `reason` says why (never plugin text)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class PointResult:
    """The processed value of one point (`PluginContext.evaluate`): final value, its quality
    and the reason behind a quality other than valid."""

    value: Decimal | bool | str | None
    quality: Quality
    reason: str | None


@dataclass(frozen=True, slots=True)
class PointAddress:
    """Where one point lives on the device, with its already computed width."""

    point: str
    address: Mapping[str, Any]
    width: int
    decode_type: str


@dataclass(frozen=True, slots=True)
class ReadRequest:
    """One read operation planned by a reader; `data` is meant for that reader only."""

    key: str
    points: tuple[str, ...]
    data: Mapping[str, Any]


class ReadSplit(Exception):
    """Raised by `PointReader.read` when the request should be read as smaller ones.

    `requests` are the follow-up requests, in the order to run them (for example one request
    per point after a block was refused). The core runs them, each in a transaction of its own
    unless the group is contiguous. Only one level: a follow-up request that raises `ReadSplit`
    again fails the run as `reader_failed`. Protocol-free; it is not a communication error and
    does not count against the device."""

    def __init__(self, requests: Sequence[ReadRequest]) -> None:
        super().__init__("read split")
        self.requests: tuple[ReadRequest, ...] = tuple(requests)


class PointReader(Protocol):
    """Generic read operations of a protocol adapter for one addressing kind."""

    addressing: str

    def plan(
        self, addresses: Sequence[PointAddress], options: Mapping[str, Any]
    ) -> list[ReadRequest]:
        """Group the points into requests; raises `ValueError` if the options cannot be met."""
        ...

    async def read(self, client: Any, request: ReadRequest) -> Mapping[str, Raw]:
        """Run one request. A point the device refuses is missing from the result;
        `CommunicationError` aborts this request only."""
        ...


class PointWriter(Protocol):
    """Generic write operation of a protocol adapter for one addressing kind (plugin API
    addition, like `PointReader`)."""

    addressing: str

    async def write(
        self, client: Any, address: Mapping[str, Any], data: tuple[int, ...] | bool
    ) -> None:
        """Write the encoded `data` (register words, or a bit) at `address`.

        Raises `ValueError` before anything is sent if the address cannot take that data,
        `WriteRefused` if the device surely did not act on it; any other error leaves the
        outcome unknown."""
        ...

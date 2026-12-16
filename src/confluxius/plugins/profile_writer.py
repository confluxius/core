"""Writing a point of a verified profile through the point writer of the connection's adapter.

The host hands a `ProfileWriter` to the command execution for a device whose plugin has no
`write` of its own (`PluginHost.writer`). It takes one CONTROL transaction per command: the
read-back point is read fresh first (a value the device already holds is not written again,
the register may be flash), then the encoded value is written and read back."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Protocol

from confluxius.core.processing import evaluate_group, references
from confluxius.core.processing.encode import NotRepresentable, encode
from confluxius.core.scheduler import point_addresses, reader_options
from confluxius.plugin_api import (
    CommunicationError,
    Connection,
    Priority,
    WriteRefused,
    WriteResult,
)
from confluxius.plugin_api.profile import DeviceProfile, ProfilePoint, ProfileVariant
from confluxius.plugin_api.reading import PointReader, PointWriter, Raw, ReadSplit
from confluxius.plugin_api.vocabulary import Quality


class Writer(Protocol):
    """What the command execution calls: `DeviceIntegration.write` or a `ProfileWriter`."""

    async def write(self, point: str, value: Decimal) -> WriteResult: ...


class ProfileWriter:
    def __init__(
        self,
        *,
        profile: DeviceProfile,
        variant: ProfileVariant,
        connection: Connection,
        reader: PointReader,
        writer: PointWriter,
    ) -> None:
        self._profile = profile
        self._variant = variant
        self._connection = connection
        self._reader = reader
        self._writer = writer

    async def write(self, point: str, value: Decimal) -> WriteResult:
        # defence in depth: only what the profile itself releases is ever written
        if point not in self._profile.write_points():
            raise WriteRefused("point_not_writable")
        profile_point = self._profile.points[point]
        spec = profile_point.write_spec
        if spec is None or profile_point.write is None:
            raise WriteRefused("point_not_writable")
        address = spec.address if spec.address is not None else self._variant.points.get(point)
        if address is None:
            raise WriteRefused("point_not_writable")
        data = self._encoded(point, value)
        readback = spec.readback or (point if spec.address is None else None)
        try:
            async with self._connection.transaction(
                Priority.CONTROL, respect_health=True
            ) as client:
                return await self._transact(
                    client, address, data, value, readback, profile_point.write.tolerance
                )
        except CommunicationError as error:
            # only entering the transaction can say this (session `_refuse_transaction`)
            if error.code == "device_blocked":
                raise WriteRefused("device_unhealthy") from None
            raise

    def _encoded(self, point: str, value: Decimal) -> tuple[int, ...] | bool:
        try:
            return encode(
                value,
                self._profile.points[point].stages,
                self._variant.addressing,
                self._profile.defaults,
            )
        except NotRepresentable:
            raise WriteRefused("value_not_representable") from None

    async def _transact(
        self,
        client: Any,
        address: Mapping[str, Any],
        data: tuple[int, ...] | bool,
        value: Decimal,
        readback: str | None,
        tolerance: Decimal,
    ) -> WriteResult:
        if readback is not None:
            current = await self._read(client, readback)
            if current is not None and abs(current - value) <= tolerance:
                return WriteResult(current, unchanged=True)
        try:
            await self._writer.write(client, address, data)
        except ValueError:  # the address cannot take this data; nothing was sent
            raise WriteRefused("write_target_mismatch") from None
        if readback is None:
            return WriteResult(None)
        return WriteResult(await self._read(client, readback))

    async def _read(self, client: Any, name: str) -> Decimal | None:
        """The value of a point as the normal stages make it, read now; None if it cannot be
        read or is not a valid number."""
        raws = await self._raws(client, self._needed(name))
        outcome = evaluate_group(self._profile, self._variant, raws, last_valid={}).get(name)
        if outcome is None or outcome.quality is not Quality.VALID:
            return None
        found = outcome.value
        if isinstance(found, bool):
            return Decimal(int(found))
        return found if isinstance(found, Decimal) and found.is_finite() else None

    def _needed(self, name: str) -> list[str]:
        """The point and, transitively, the points its stages refer to."""
        found: list[str] = []
        pending = [name]
        while pending:
            current = pending.pop()
            point: ProfilePoint | None = self._profile.points.get(current)
            if current in found or point is None:
                continue
            found.append(current)
            pending.extend(references(point.stages))
        return found

    async def _raws(self, client: Any, names: list[str]) -> dict[str, Raw]:
        addresses = point_addresses(self._profile, self._variant, names)
        raws: dict[str, Raw] = {}
        for request in self._reader.plan(addresses, reader_options(self._variant)):
            try:
                raws.update(await self._reader.read(client, request))
            except ReadSplit as split:  # the parts are read in the same transaction
                for part in split.requests:
                    raws.update(await self._reader.read(client, part))
        return raws

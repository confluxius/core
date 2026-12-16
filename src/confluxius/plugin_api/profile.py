"""Data model of a device profile: points, transport variants, test cases and the
write lock for profiles whose registers have not been verified."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from confluxius.plugin_api.contracts import WritePoint
from confluxius.plugin_api.vocabulary import EntityDescription


class Verification(StrEnum):
    VERIFIED_DOCUMENT = "verified_document"
    FIELD_TESTED = "field_tested"
    UNVERIFIED = "unverified"
    # built in code from what the device itself reports (the Shelly); never read from a file,
    # so no profile document can open the write protection by claiming it
    DEVICE_REPORTED = "device_reported"


STAGES = (
    "decode",
    "invalid",
    "scale",
    "combine",
    "formula",
    "map",
    "plausible",
    "normalize",
    "postprocess",
)


ADDRESSING = ("register", "path", "field", "offset")


def _empty() -> Mapping[str, Any]:
    return MappingProxyType({})


@dataclass(frozen=True, slots=True, kw_only=True)
class VariantSetup:
    """Setup hints of a variant: translation keys and connection defaults."""

    hints: tuple[str, ...] = ()
    quirks: tuple[str, ...] = ()
    defaults: Mapping[str, Any] = field(default_factory=_empty)
    # the pause the device needs between two requests (since 0.27.0); None: the profile names none
    min_pause_seconds: float | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfileWrite:
    """What the `write:` block of a point says beyond the limits of `WritePoint`."""

    address: Mapping[str, Any] | None = None  # None: the read address (holding register or coil)
    readback: str | None = None  # the point that shows what the device took over
    persistent: bool = False  # the register is stored in flash: write it rarely


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfilePoint:
    name: str
    entity: EntityDescription | None  # None for helper points
    stages: Mapping[str, Any]  # keys from STAGES, content checked for shape only
    write: WritePoint | None = None
    write_spec: ProfileWrite | None = None  # set exactly when `write` is set
    firmware_from: str | None = None  # the point exists from this firmware on (inclusive)
    firmware_to: str | None = None  # ... up to this firmware (inclusive)


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfileVariant:
    name: str
    transport: str  # "modbus", "http", "meter", ...
    points: Mapping[str, Mapping[str, Any]]  # point -> address data of this transport
    unsupported: frozenset[str] = frozenset()
    read_together: tuple[tuple[str, ...], ...] = ()
    no_read_together: tuple[tuple[str, ...], ...] = ()  # block list
    addressing: str = "register"  # one of ADDRESSING
    options: Mapping[str, Any] = field(default_factory=_empty)  # reader options, e.g. max_gap
    setup: VariantSetup = field(default_factory=VariantSetup)


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfileTestCase:
    variant: str
    point: str
    raw: Mapping[str, Any]  # point -> raw data
    expected: str  # decimal text, "true"/"false" or option text


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfileIdentify:
    """Helper points that tell which device is connected: model, firmware and serial number.
    A pattern must match the whole model text (`re.fullmatch`); the firmware pattern is
    searched in the firmware text and its groups are the version numbers."""

    model_point: str | None = None
    model_pattern: str | None = None
    firmware_point: str | None = None
    firmware_pattern: str | None = None
    serial_point: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class DeviceProfile:
    key: str  # file name without .yaml
    manufacturer: str
    model: str
    firmware_from: str | None
    firmware_to: str | None
    verification: Verification
    points: Mapping[str, ProfilePoint]
    variants: Mapping[str, ProfileVariant]
    test_cases: tuple[ProfileTestCase, ...]
    defaults: Mapping[str, str] = field(default_factory=_empty)  # byte_order, word_order
    identify: ProfileIdentify | None = None

    @property
    def writable(self) -> bool:
        return self.verification is not Verification.UNVERIFIED

    def write_points(self) -> dict[str, WritePoint]:
        """The writable points; empty for an unverified profile."""
        if not self.writable:
            return {}
        return {name: p.write for name, p in self.points.items() if p.write is not None}

    def entity_points(self) -> frozenset[str]:
        return frozenset(name for name, p in self.points.items() if p.entity is not None)

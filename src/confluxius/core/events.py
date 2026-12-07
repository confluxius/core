"""Typed events of the in-process event bus.

Phase 1 defines the base type and the lifecycle events. The domain events from
section 14 of the specification are added by the phases that emit them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from confluxius.core.state import State


@dataclass(frozen=True, slots=True)
class Event:
    """Base type. Subscribing to Event receives every event."""


@dataclass(frozen=True, slots=True)
class PlatformStarted(Event):
    mode: str  # "normal" or "diagnose"


@dataclass(frozen=True, slots=True)
class PlatformStopping(Event):
    pass


@dataclass(frozen=True, slots=True)
class GroupFailed(Event):
    group: str
    error: str


@dataclass(frozen=True, slots=True)
class StateChanged(Event):
    state: State


@dataclass(frozen=True, slots=True)
class ActiveSourceChanged(Event):
    role: str
    entity_uid: str | None


@dataclass(frozen=True, slots=True)
class PluginStateChanged(Event):
    instance: str
    plugin: str
    state: str
    code: str | None


@dataclass(frozen=True, slots=True)
class DeviceAvailabilityChanged(Event):
    resource: str
    device: str  # "" when the resource stands for the device (streams)
    availability: str


@dataclass(frozen=True, slots=True)
class ResourceStateChanged(Event):
    resource: str
    state: str  # "open", "failed", "closed"

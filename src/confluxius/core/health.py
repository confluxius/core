"""Per-device block with growing delay and the availability of a device (D8)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from confluxius.core.bus import EventBus
from confluxius.core.clock import Clock
from confluxius.core.events import DeviceAvailabilityChanged

log = logging.getLogger(__name__)


class Availability(StrEnum):
    UNKNOWN = "unknown"
    ONLINE = "online"
    EXPECTED_OFFLINE = "expected_offline"
    OFFLINE = "offline"


@dataclass(frozen=True, slots=True, kw_only=True)
class BackoffPolicy:
    failures_before_block: int = 3
    initial: float = 10.0
    maximum: float = 600.0


class _Device:
    __slots__ = ("answered", "availability", "blocked_until", "failures", "next_delay")

    def __init__(self, initial: float) -> None:
        self.availability = Availability.UNKNOWN
        self.answered: float | None = None  # when it answered last
        self.blocked_until = 0.0
        self.failures = 0
        self.next_delay = initial


class DeviceHealth:
    """Implements `HealthHook`. Not thread-safe; used from the event loop only."""

    def __init__(
        self,
        clock: Clock,
        bus: EventBus,
        resource: str,
        policy: BackoffPolicy,
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._resource = resource
        self._policy = policy
        self._rules: dict[str, Callable[[datetime], bool]] = {}
        self._rule_failed: set[str] = set()
        self._devices: dict[str, _Device] = {}

    def _device(self, device: str) -> _Device:
        state = self._devices.get(device)
        if state is None:
            state = self._devices[device] = _Device(self._policy.initial)
        return state

    def expect_offline(self, device: str, rule: Callable[[datetime], bool] | None) -> None:
        """Set the rule that says when a device is expected to be silent (night); None removes it."""
        self._rule_failed.discard(device)
        if rule is None:
            self._rules.pop(device, None)
        else:
            self._rules[device] = rule

    def offline_expected(self, device: str) -> bool:
        """True if the device has a rule and the rule holds now. A rule that raises counts as
        not expected and is reported once per device."""
        rule = self._rules.get(device)
        if rule is None:
            return False
        try:
            return bool(rule(self._clock.utc_now()))
        except Exception as error:  # noqa: BLE001 - the rule is not ours
            if device not in self._rule_failed:
                self._rule_failed.add(device)
                log.error(
                    "night rule of a device on %s failed: %s", self._resource, type(error).__name__
                )
            return False

    def record(self, device: str, success: bool) -> None:
        state = self._device(device)
        if success:
            state.failures = 0
            state.blocked_until = 0.0
            state.next_delay = self._policy.initial
            state.answered = self._clock.monotonic()
            self._change(device, state, Availability.ONLINE)
            return
        state.failures += 1
        if state.failures < self._policy.failures_before_block:
            return
        state.blocked_until = self._clock.monotonic() + state.next_delay
        state.next_delay = min(state.next_delay * 2, self._policy.maximum)
        if self.offline_expected(device):
            self._change(device, state, Availability.EXPECTED_OFFLINE)
        else:
            self._change(device, state, Availability.OFFLINE)

    def blocked_for(self, device: str) -> float:
        state = self._devices.get(device)
        if state is None:
            return 0.0
        if state.availability is Availability.EXPECTED_OFFLINE and not self.offline_expected(
            device
        ):
            # the night is over: do not wait out the backoff that grew while the device was
            # silent; the failures start over, so a device that stays silent needs the normal
            # number of failures before it counts as offline
            state.failures = 0
            state.blocked_until = 0.0
            state.next_delay = self._policy.initial
            # once only: the device is no longer expected offline, so this does not fire again
            self._change(device, state, Availability.UNKNOWN)
            return 0.0
        return max(0.0, state.blocked_until - self._clock.monotonic())

    def availability(self, device: str) -> Availability:
        state = self._devices.get(device)
        return Availability.UNKNOWN if state is None else state.availability

    def answered(self, device: str) -> float | None:
        """When the device answered last (monotonic). `ONLINE` alone may be old: a connection
        that fails as a whole says nothing about the devices behind it."""
        state = self._devices.get(device)
        return None if state is None else state.answered

    def set_availability(self, device: str, availability: Availability) -> None:
        state = self._device(device)
        if availability is Availability.ONLINE:
            state.answered = self._clock.monotonic()
        self._change(device, state, availability)

    def _change(self, device: str, state: _Device, availability: Availability) -> None:
        if state.availability is availability:
            return
        state.availability = availability
        if availability is Availability.OFFLINE:
            log.warning("a device on %s is offline", self._resource)
        self._bus.publish(DeviceAvailabilityChanged(self._resource, device, availability.value))

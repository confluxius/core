"""Which states reach the raw history: the storage strategies, as plain functions of state and time."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from confluxius.core.registry import Registry, RegistryError
from confluxius.core.state import State, Value
from confluxius.plugin_api.vocabulary import Quality
from confluxius.storage.history_settings import (
    DEFAULT_MIN_INTERVAL_SECONDS,
    DEFAULT_SUPPORT_MINUTES,
    HistorySettings,
    Policy,
)


def _changed(old: Value, new: Value, threshold: Decimal) -> bool:
    """True if `new` differs from `old`; numbers must also differ by at least `threshold`."""
    if type(old) is not type(new):  # a bool is not the number 1
        return True
    if isinstance(new, Decimal) and threshold > 0:
        assert isinstance(old, Decimal)
        try:
            return abs(new - old) >= threshold
        except ArithmeticError:  # numbers at the limit of the decimal range
            return True
    return old != new


class StrategyFilter:
    """Decides for one entity whether a state is stored. `now` is a monotonic time in seconds."""

    def __init__(self, policy: Policy) -> None:
        self._policy = policy
        self._stored = False
        self._value: Value = None
        self._quality = Quality.VALID
        self._time = 0.0

    def accept(self, state: State, now: float) -> bool:
        strategy = self._policy.strategy
        if strategy == "never":
            return False
        if strategy == "every" or self._due(state, now):
            self._stored = True
            self._value = state.value
            self._quality = state.quality
            self._time = now
            return True
        return False

    def _due(self, state: State, now: float) -> bool:
        if not self._stored or state.quality is not self._quality:
            return True
        policy = self._policy
        if policy.strategy == "interval":
            return now - self._time >= policy.min_interval_seconds
        if now - self._time >= policy.support_minutes * 60:
            return True
        return _changed(self._value, state.value, policy.threshold)


@dataclass(frozen=True, slots=True)
class Subject:
    """What a rule looks at; satisfies `Selectable` of the export kit."""

    entity_id: str
    integration: str
    device_key: str
    measurement_class: str


@dataclass(frozen=True, slots=True)
class Resolved:
    policy: Policy
    keep_days: int


class PolicyResolver:
    def __init__(self, settings: HistorySettings, is_counter: Callable[[str], bool]) -> None:
        self._settings = settings
        self._is_counter = is_counter

    def resolve(self, subject: Subject) -> Resolved:
        for rule in self._settings.rules:
            if not (rule.match.empty or rule.match.matches(subject)):
                continue
            if (
                rule.measurement_classes
                and subject.measurement_class not in rule.measurement_classes
            ):
                continue
            policy = rule.policy or self._default(subject.measurement_class)
            return Resolved(policy, rule.keep_days or self._settings.raw_days)
        return Resolved(self._default(subject.measurement_class), self._settings.raw_days)

    def _default(self, measurement_class: str) -> Policy:
        strategy = "on_change" if self._is_counter(measurement_class) else "interval"
        return Policy(strategy, Decimal(0), DEFAULT_MIN_INTERVAL_SECONDS, DEFAULT_SUPPORT_MINUTES)


def subject_for(registry: Registry, entity_uid: str) -> Subject | None:
    """What a rule looks at for a registered entity; None if the registry does not know it."""
    try:
        record = registry.entity(entity_uid)
        device = registry.device(record.device_uid)
    except RegistryError:
        return None
    return Subject(
        record.entity_id,
        device.integration,
        device.device_key,
        record.description.measurement_class,
    )

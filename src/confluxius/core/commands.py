"""Pure rules of the command core: states, transitions, setpoint checks, the verdict on what an
executor reported. No clock, no storage, no I/O."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, Inexact, Rounded, localcontext
from enum import StrEnum

from confluxius.core.credentials import Role
from confluxius.plugin_api import EntityType, OutputAction, WritePoint


class CommandState(StrEnum):
    REQUESTED = "requested"
    VALIDATED = "validated"
    QUEUED = "queued"
    SENT = "sent"
    PENDING_CONFIRMATION = "pending_confirmation"
    CONFIRMED = "confirmed"
    UNCONFIRMED = "unconfirmed"
    FAILED = "failed"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


class Origin(StrEnum):
    USER = "user"
    AUTOMATION = "automation"
    OPTIMIZATION = "optimization"


_S = CommandState

TRANSITIONS: Mapping[CommandState, frozenset[CommandState]] = {
    _S.REQUESTED: frozenset({_S.VALIDATED, _S.REJECTED}),
    _S.VALIDATED: frozenset({_S.QUEUED}),
    _S.QUEUED: frozenset({_S.SENT, _S.FAILED}),
    _S.SENT: frozenset({_S.CONFIRMED, _S.PENDING_CONFIRMATION, _S.UNCONFIRMED, _S.FAILED}),
    _S.PENDING_CONFIRMATION: frozenset({_S.CONFIRMED, _S.UNCONFIRMED, _S.FAILED}),
    _S.CONFIRMED: frozenset(),
    _S.UNCONFIRMED: frozenset(),
    _S.FAILED: frozenset(),
    _S.REJECTED: frozenset(),
    _S.UNKNOWN: frozenset(),
}

# only at start: what was never sent cannot have happened; what was sent may have
RECOVERY_TRANSITIONS: Mapping[CommandState, CommandState] = {
    _S.REQUESTED: _S.FAILED,
    _S.VALIDATED: _S.FAILED,
    _S.QUEUED: _S.FAILED,
    _S.SENT: _S.UNKNOWN,
    _S.PENDING_CONFIRMATION: _S.UNKNOWN,
    _S.UNCONFIRMED: _S.UNKNOWN,
}


class InvalidTransition(Exception):
    """A state change the automaton does not know: a programming error, never swallowed."""

    def __init__(self, old: CommandState, new: CommandState) -> None:
        super().__init__(f"command cannot go from {old.value} to {new.value}")
        self.old = old
        self.new = new


def transition(current: CommandState, new: CommandState, *, recovery: bool = False) -> CommandState:
    """`new` if the step is allowed, else InvalidTransition. With `recovery` only the two
    start-up steps count."""
    allowed = RECOVERY_TRANSITIONS.get(current) is new if recovery else new in TRANSITIONS[current]
    if not allowed:
        raise InvalidTransition(current, new)
    return new


@dataclass(frozen=True, slots=True)
class WriteTarget:
    entity_id: str
    integration: str
    device_key: str
    entity_type: EntityType
    write_point: WritePoint
    instance: str = ""  # the instance that owns the device
    # the points of the same output without its stop; () = only this one
    output_points: tuple[str, ...] = ()
    stop_points: frozenset[str] = frozenset()  # all stop points of the device

    @property
    def output(self) -> str:
        return self.write_point.output or self.write_point.point

    @property
    def is_stop(self) -> bool:
        return self.write_point.action is OutputAction.STOP

    @property
    def device(self) -> tuple[str, str]:
        return (self.integration, self.device_key)

    @property
    def point(self) -> tuple[str, str, str]:
        return (self.integration, self.device_key, self.write_point.point)


class CommandsUnavailable(Exception):
    """The command log could not be read (a database or disk error at run time)."""


@dataclass(frozen=True, slots=True)
class Caller:
    """Who asks through the API: the token and its role. Internal callers pass none."""

    token_id: int
    role: Role


@dataclass(frozen=True, slots=True)
class CommandEventRecord:
    at: str
    state: CommandState
    reason: str | None


@dataclass(frozen=True, slots=True)
class Submission:
    """What `submit` answers at once. `id` is 0 only when the core is unavailable."""

    id: int
    state: CommandState
    duplicate_of: int | None = None
    reason: str | None = None
    retry_after: float | None = None


@dataclass(frozen=True, slots=True)
class CommandRecord:
    id: int
    key: str | None
    entity_id: str
    setpoint: Decimal
    origin: Origin
    state: CommandState
    reason: str | None
    readback: Decimal | None
    duplicates: int
    created_at: str
    actor: int | None = None


@dataclass(frozen=True, slots=True)
class CommandView:
    """What an executor sees of a command."""

    id: int
    entity_id: str
    setpoint: Decimal
    target: WriteTarget
    origin: Origin


@dataclass(frozen=True, slots=True)
class Written:
    """The executor wrote the value; `readback` is what it read back, if it could."""

    readback: Decimal | None
    unchanged: bool = False


@dataclass(frozen=True, slots=True)
class Failed:
    """The executor states that nothing was written. Unsure? Do not report this."""

    reason: str


ExecutionResult = Written | Failed


def validate_setpoint(setpoint: Decimal, target: WriteTarget) -> str | None:
    """The rejection code of a setpoint, or None. Never rounds: a wrong setpoint is an error of
    the caller."""
    if not setpoint.is_finite():
        return "invalid_setpoint"
    point = target.write_point
    if setpoint < point.minimum or setpoint > point.maximum:
        return "out_of_range"
    if target.entity_type is EntityType.SWITCH and setpoint not in (0, 1):
        return "bad_step"
    if point.values and setpoint not in point.values:
        return "bad_value"
    if point.step is not None:
        # exact arithmetic: a result that would have to be rounded is not a multiple of the step
        with localcontext() as context:
            context.traps[Inexact] = True
            context.traps[Rounded] = True
            try:
                if (setpoint - point.minimum) % point.step != 0:
                    return "bad_step"
            except ArithmeticError:
                return "bad_step"
    return None


def within_tolerance(value: Decimal, setpoint: Decimal, tolerance: Decimal) -> bool:
    return abs(value - setpoint) <= tolerance


def judge(
    result: ExecutionResult, setpoint: Decimal, write_point: WritePoint, *, button: bool = False
) -> tuple[CommandState, str | None, Decimal | None]:
    """The state after an executor's answer: (state, reason, value read back). A button has
    nothing to read back: written means the device took it, which is all that is claimed."""
    if isinstance(result, Failed):
        return _S.FAILED, result.reason, None
    if button:
        return _S.CONFIRMED, None, None
    if result.unchanged:
        return _S.CONFIRMED, "unchanged", result.readback
    if result.readback is None or not result.readback.is_finite():
        return _S.UNCONFIRMED, "no_readback", None
    if within_tolerance(result.readback, setpoint, write_point.tolerance):
        return _S.CONFIRMED, None, result.readback
    return _S.PENDING_CONFIRMATION, None, result.readback

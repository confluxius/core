"""The engine that runs automations (Automationen 2a).

It listens to the state events and keeps one clock for the time and sun triggers and the
`for_minutes` deadlines. When a trigger fires, the rule is checked (switched on, control on,
complete, not too soon, not running, condition true) and its actions go to the command core
one after another, without waiting for the devices. Everything the engine says about a rule
is kept in memory only; the command log has the details of the commands.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

from confluxius.core.automation_eval import evaluate
from confluxius.core.automation_rules import (
    All,
    AnyOf,
    MqttAction,
    Not,
    NotifyAction,
    OutputAction,
    Rule,
    Scalar,
    SunTrigger,
    TimeTrigger,
    ValueCond,
    ValueTrigger,
    needs_control,
)
from confluxius.core.automation_text import fill, plain, shown
from confluxius.core.automation_triggers import ValueTracker, next_occurrence
from confluxius.core.bus import EventBus, SubscriptionClosed
from confluxius.core.clock import Clock
from confluxius.core.commands import CommandState
from confluxius.core.events import StateChanged
from confluxius.core.suncalendar import SunCalendar

if TYPE_CHECKING:
    from confluxius.core.scheduler import TimeSource

log = logging.getLogger(__name__)

MAX_SLEEP = 30.0  # seconds; the wall clock may jump, so the timers are looked at again
LATE_GRACE = 120.0  # seconds; a time missed by more (a clock jump) is dropped, not made up
MESSAGE_GAP = 60.0  # seconds; a rule sends at most one message to a person in this time


LAST_RUN_SLACK = timedelta(hours=12)  # a clock set back beyond this forgets the last run


class Readings(Protocol):
    def value(self, entity_id: str) -> Scalar | None:
        """The current value of an entity, only if it is valid."""

    def entity_id(self, entity_uid: str) -> str | None:
        """The id of the entity with this uid, if the registry knows it."""


class Resolver(Protocol):
    def resolve(
        self, device: str, output: str, do: str, value: int | None
    ) -> tuple[str, Decimal] | None:
        """Entity and setpoint of an action, or None if the device, the output or the
        action does not exist."""

    def entity_known(self, entity_id: str) -> bool: ...


class Submitter(Protocol):
    async def submit(self, entity_id: str, setpoint: Decimal, *, key: str): ...


class Messenger(Protocol):
    """Messages of the rules: to a person, and to an MQTT broker. Each answers None when the
    message was taken, else the reason."""

    async def notify(self, title: str, text: str) -> str | None: ...

    async def publish(
        self, resource: str, topic: str, payload: bytes, *, qos: int, retain: bool
    ) -> str | None: ...

    def broker_known(self, resource: str) -> bool: ...

    def unit(self, entity_id: str) -> str: ...


@dataclass(frozen=True, slots=True)
class RuleStatus:
    id: str
    enabled: bool
    last_fired: datetime | None
    result: str | None  # ok | partial | failed | skipped
    reason: str | None
    fired: int
    incomplete: tuple[str, ...]  # entity_unknown | output_unknown


class _Stats:
    """What happened to a rule. It is shared by the states of a rule over a `load()`, so a
    firing that is still running when the rules are replaced ends on the same object."""

    def __init__(self) -> None:
        self.last_fired: datetime | None = None
        self.result: str | None = None
        self.reason: str | None = None
        self.fired = 0
        self.last_started: float | None = None
        self.running = False


@dataclass(slots=True)
class _Timer:
    """A time or sun trigger of a rule, in UTC."""

    trigger: TimeTrigger | SunTrigger
    due: datetime | None
    last: datetime | None = None  # the time it fired for: not repeated after a small step back


class _State:
    """What the engine keeps of one rule."""

    def __init__(self, rule: Rule, stats: _Stats | None = None) -> None:
        self.rule = rule
        self.stats = stats or _Stats()
        self.trackers: list[ValueTracker] = []
        self.timers: list[_Timer] = []


def _in_time(due: datetime, now: datetime) -> bool:
    """Whether a time that is due is not yet missed."""
    return 0 <= (now - due).total_seconds() <= LATE_GRACE


def _entities(node: object | None) -> list[str]:
    """Every entity a condition looks at."""
    if node is None:
        return []
    if isinstance(node, ValueCond):
        return [node.entity]
    if isinstance(node, (All, AnyOf)):
        return [entity for item in node.items for entity in _entities(item)]
    if isinstance(node, Not):
        return _entities(node.item)
    return []


class _Context:
    def __init__(self, engine: AutomationEngine) -> None:
        self._engine = engine

    def value(self, entity_id: str) -> Scalar | None:
        return self._engine._readings.value(entity_id)

    def local_now(self) -> datetime:
        return self._engine._clock.utc_now().astimezone(self._engine._zone())

    def is_night(self) -> bool | None:
        return self._engine._night()


class AutomationEngine:
    def __init__(
        self,
        *,
        clock: Clock,
        bus: EventBus,
        readings: Readings,
        resolver: Resolver,
        submitter: Submitter,
        calendar: Callable[[], SunCalendar | None],
        zone: Callable[[], tzinfo],
        control_active: Callable[[], bool],
        night: Callable[[], bool | None],
        run_id: str | None = None,
        messenger: Messenger | None = None,
        time: TimeSource | None = None,
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._readings = readings
        self._resolver = resolver
        self._submitter = submitter
        self._calendar = calendar
        self._zone = zone
        self._control_active = control_active
        self._night = night
        self._messenger = messenger
        # rule id: the firing that last sent a message and when it began
        self._messaged: dict[str, tuple[str, float]] = {}
        self._states: dict[str, _State] = {}
        self._by_entity: dict[str, list[tuple[_State, ValueTracker]]] = {}
        self._changed = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()
        # The command identifiers of the firings: the command log keeps them over a restart,
        # so they carry a mark of this engine and a number no rule of it repeats
        self._run_id = run_id if run_id is not None else secrets.token_hex(4)
        self._firings = 0
        self._time = time
        if time is not None:
            time.subscribe(self._time_changed)

    # -- the rules --------------------------------------------------------------------

    def load(self, rules: Sequence[Rule]) -> None:
        """Replace all rules at once. Counters of a rule with the same id stay; so do the
        baseline and running deadlines of its value triggers when its triggers are the
        same. Timers are worked out again (the place or the zone may have changed)."""
        old = self._states
        self._states = {}
        self._by_entity = {}
        now = self._clock.monotonic()
        for rule in rules:
            before = old.get(rule.id)
            state = _State(rule, None if before is None else before.stats)
            self._states[rule.id] = state
            # a rule whose triggers are the same keeps its baseline and running deadlines
            kept = (
                iter(before.trackers) if before and before.rule.triggers == rule.triggers else None
            )
            for trigger in rule.triggers:
                if isinstance(trigger, ValueTrigger):
                    tracker = self._tracker(trigger, kept, now)
                    state.trackers.append(tracker)
                    self._by_entity.setdefault(trigger.entity, []).append((state, tracker))
                else:
                    state.timers.append(_Timer(trigger, self._next(trigger)))
        self._changed.set()

    def replan(self) -> None:
        """Work out the timers again: the place or the zone has changed."""
        self.load([state.rule for state in self._states.values()])

    def _tracker(
        self, trigger: ValueTrigger, kept: Iterator[ValueTracker] | None, now: float
    ) -> ValueTracker:
        """The next kept tracker, or a new one seeded with the value now."""
        if kept is not None:
            return next(kept)
        tracker = ValueTracker(trigger)
        self._seed(tracker, trigger, now)
        return tracker

    def _seed(self, tracker: ValueTracker, trigger: ValueTrigger, now: float) -> None:
        """The value at load time is the baseline: a satisfied value does not fire."""
        try:
            tracker.update(now, self._readings.value(trigger.entity))
        except Exception as error:  # noqa: BLE001 - one bad reading must not stop the load
            log.warning("automation: reading failed at load: %s", type(error).__name__)

    @property
    def _time_trusted(self) -> bool:
        return self._time is None or self._time.trusted

    def _time_changed(self, _delta: float) -> None:
        """The wall clock jumped or became trusted: work out every timer again. One that has
        just become due stays, `_tick` fires it."""
        now = self._clock.utc_now()
        for state in self._states.values():
            for timer in state.timers:
                if timer.last is not None and timer.last > now + LAST_RUN_SLACK:
                    timer.last = None
                if timer.due is None or not _in_time(timer.due, now):
                    timer.due = self._next(timer.trigger, timer.last)
        self._changed.set()

    def _next(
        self, trigger: TimeTrigger | SunTrigger, last: datetime | None = None
    ) -> datetime | None:
        """The next time of a trigger after now and after `last`."""
        try:
            now = self._clock.utc_now()
            after = now if last is None else max(now, last)
            return next_occurrence(trigger, after, self._zone(), self._calendar())
        except Exception as error:  # noqa: BLE001
            log.warning("automation: next time failed: %s", type(error).__name__)
            return None

    def status(self) -> list[RuleStatus]:
        return [
            RuleStatus(
                state.rule.id,
                state.rule.enabled,
                state.stats.last_fired,
                state.stats.result,
                state.stats.reason,
                state.stats.fired,
                self._incomplete(state.rule),
            )
            for state in self._states.values()
        ]

    def _incomplete(self, rule: Rule) -> tuple[str, ...]:
        found: list[str] = []
        try:
            entities = [t.entity for t in rule.triggers if isinstance(t, ValueTrigger)]
            entities += _entities(rule.condition)
            if any(not self._resolver.entity_known(entity) for entity in entities):
                found.append("entity_unknown")
            outputs = [a for a in rule.actions if isinstance(a, OutputAction)]
            if any(
                self._resolver.resolve(a.device, a.output, a.do, a.value) is None for a in outputs
            ):
                found.append("output_unknown")
            brokers = [a.resource for a in rule.actions if isinstance(a, MqttAction)]
            if brokers and (
                self._messenger is None
                or not all(self._messenger.broker_known(name) for name in brokers)
            ):
                found.append("broker_unknown")
        except Exception as error:  # noqa: BLE001
            log.warning("automation: completeness check failed: %s", type(error).__name__)
            found.append("output_unknown")
        return tuple(found)

    # -- running ----------------------------------------------------------------------

    async def run(self) -> None:
        events = asyncio.create_task(self._listen(), name="automation-events")
        try:
            await self._clock_loop()
        finally:
            events.cancel()
            for task in self._tasks:
                task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await events

    async def _listen(self) -> None:
        subscription = self._bus.subscribe(StateChanged, name="automation", maxsize=500)
        try:
            while True:
                try:
                    event = await subscription.get()
                except SubscriptionClosed:
                    return
                try:
                    self._on_state(event.state.entity_uid)
                except Exception as error:  # noqa: BLE001 - the engine outlives one event
                    log.warning("automation: event failed: %s", type(error).__name__)
        finally:
            subscription.close()

    def _on_state(self, entity_uid: str) -> None:
        entity_id = self._readings.entity_id(entity_uid)
        entries = self._by_entity.get(entity_id) if entity_id else None
        if not entries:
            return
        value = self._readings.value(entity_id)
        now = self._clock.monotonic()
        for state, tracker in entries:
            if tracker.update(now, value):
                self._spawn(state)
            elif tracker.deadline() is not None:
                self._changed.set()

    async def _clock_loop(self) -> None:
        while True:
            self._changed.clear()
            self._tick()
            wait = self._seconds_to_next()
            sleeper = asyncio.create_task(self._clock.sleep(wait))
            woken = asyncio.create_task(self._changed.wait())
            try:
                await asyncio.wait({sleeper, woken}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                sleeper.cancel()
                woken.cancel()
                await asyncio.gather(sleeper, woken, return_exceptions=True)

    def _tick(self) -> None:
        """Fire everything that is due now."""
        utc = self._clock.utc_now()
        mono = self._clock.monotonic()
        for state in self._states.values():
            self._tick_timers(state, utc)
            for tracker in state.trackers:
                if tracker.due(mono):
                    self._spawn(state)

    def _tick_timers(self, state: _State, utc: datetime) -> None:
        """Fire the timers of one rule that are due; a time missed by more than the grace is
        skipped. Without a trusted clock none fires: it may be days off."""
        if not self._time_trusted:
            return
        for timer in state.timers:
            due = timer.due
            if due is not None and due > utc:
                continue
            if due is not None and _in_time(due, utc):
                timer.last = due
                self._spawn(state)
            timer.due = self._next(timer.trigger, timer.last)

    def _seconds_to_next(self) -> float:
        utc = self._clock.utc_now()
        mono = self._clock.monotonic()
        wait = MAX_SLEEP
        for state in self._states.values():
            for timer in state.timers if self._time_trusted else ():
                if timer.due is not None:
                    wait = min(wait, (timer.due - utc).total_seconds())
            for tracker in state.trackers:
                deadline = tracker.deadline()
                if deadline is not None:
                    wait = min(wait, deadline - mono)
        return max(wait, 0.001)

    def _spawn(self, state: _State) -> None:
        task = asyncio.create_task(self._fire(state), name=f"automation-{state.rule.id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # -- one firing -------------------------------------------------------------------

    @staticmethod
    def _skip(state: _State, reason: str) -> None:
        state.stats.result, state.stats.reason = "skipped", reason

    async def _fire(self, state: _State) -> None:
        try:
            await self._fire_checked(state)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - never stop the engine for one rule
            log.warning("automation %s failed: %s", state.rule.id, type(error).__name__)
            state.stats.result, state.stats.reason = "failed", "internal_error"

    async def _fire_checked(self, state: _State) -> None:
        rule = state.rule
        if not rule.enabled:
            return self._skip(state, "disabled")
        if not self._control_active() and all(needs_control(a) for a in rule.actions):
            return self._skip(state, "control_off")
        if self._incomplete(rule):
            return self._skip(state, "incomplete")
        if state.stats.running:
            return self._skip(state, "running")
        now = self._clock.monotonic()
        if (
            state.stats.last_started is not None
            and now - state.stats.last_started < rule.min_interval_seconds
        ):
            return self._skip(state, "too_soon")
        truth = evaluate(rule.condition, _Context(self))
        if truth is None:
            return self._skip(state, "value_unavailable")
        if not truth:
            return self._skip(state, "condition_false")
        state.stats.running = True
        state.stats.last_started = now
        state.stats.last_fired = self._clock.utc_now()
        state.stats.fired += 1
        self._firings += 1
        firing = f"{self._run_id}-{self._firings}"
        try:
            await self._run_actions(state, firing)
        finally:
            state.stats.running = False

    async def _run_actions(self, state: _State, firing: str) -> None:
        rule = state.rule
        rejected: list[str] = []
        for number, action in enumerate(rule.actions, start=1):
            reason = await self._one_action(rule, firing, number, action)
            if reason is not None:
                rejected.append(reason)
        if not rejected:
            state.stats.result, state.stats.reason = "ok", None
        elif len(rejected) < len(rule.actions):
            state.stats.result, state.stats.reason = "partial", rejected[0]
        else:
            state.stats.result, state.stats.reason = "failed", rejected[0]

    async def _one_action(self, rule: Rule, firing: str, number: int, action) -> str | None:
        """None if the action was taken, else the reason it was not."""
        if needs_control(action) and not self._control_active():
            return "control_off"  # a message to a person goes out with the control off
        try:
            if isinstance(action, NotifyAction):
                return await self._notify(rule, firing, action)
            if isinstance(action, MqttAction):
                return await self._publish(rule, action)
        except Exception as error:  # noqa: BLE001 - one action must not stop the others
            log.warning("automation %s: message failed: %s", rule.id, type(error).__name__)
            return "message_failed"
        return await self._command(rule.id, firing, number, action)

    def _text(self, rule: Rule, template: str, *, units: bool) -> str:
        """A text with its placeholders filled; the values with their units for a person,
        as they are for a machine."""

        def value(entity_id: str) -> str | None:
            found = self._readings.value(entity_id)
            if found is None:
                return None
            unit = self._messenger.unit(entity_id) if units and self._messenger else ""
            return shown(found, unit) if units else plain(found)

        now = self._clock.utc_now().astimezone(self._zone())
        return fill(template, rule=rule.name, now=now, value=value, missing="–" if units else "")

    async def _notify(self, rule: Rule, firing: str, action: NotifyAction) -> str | None:
        """The cap counts firings: all messages of one firing go out together."""
        if self._messenger is None:
            return "notifications_off"
        now = self._clock.monotonic()
        last = self._messaged.get(rule.id)
        if last is not None and last[0] != firing and now - last[1] < MESSAGE_GAP:
            return "message_too_soon"
        if last is None or last[0] != firing:
            self._messaged[rule.id] = (firing, now)
        title = self._text(rule, action.title, units=True) or rule.name
        return await self._messenger.notify(title, self._text(rule, action.text, units=True))

    async def _publish(self, rule: Rule, action: MqttAction) -> str | None:
        if self._messenger is None:
            return "broker_unknown"
        payload = self._text(rule, action.payload, units=False).encode("utf-8")
        return await self._messenger.publish(
            action.resource, action.topic, payload, qos=action.qos, retain=action.retain
        )

    async def _command(self, rule_id: str, firing: str, number: int, action) -> str | None:
        """None if the command was accepted, else the reason it was not."""
        target = self._resolver.resolve(action.device, action.output, action.do, action.value)
        if target is None:
            return "output_unknown"
        entity_id, setpoint = target
        try:
            submission = await self._submitter.submit(
                entity_id, setpoint, key=f"auto:{rule_id}:{firing}:{number}"
            )
        except Exception as error:  # noqa: BLE001
            log.warning("automation %s: submit failed: %s", rule_id, type(error).__name__)
            return "submit_failed"
        if submission.state is CommandState.REJECTED:
            return submission.reason or "rejected"
        return None

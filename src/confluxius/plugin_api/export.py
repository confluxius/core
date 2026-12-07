"""Building blocks of export plugins: which entities go out (include and exclude), the newest
pending value per entity, a growing pause between failed attempts and the send loop that ties
them to a broker connection. Memory grows with the number of entities only, however long the
target is away."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal
from fnmatch import fnmatchcase
from typing import Protocol

from confluxius.plugin_api.communication import CommunicationError, Connection
from confluxius.plugin_api.contracts import PluginContext, StateFeed, StateView, Value
from confluxius.plugin_api.messages import Message
from confluxius.plugin_api.schema import Field

_TEXT_LIST = Field(kind="list", item=Field(kind="string"), default=[])

# The shape of `include` and `exclude` in the settings of an export plugin.
SELECTION_SCHEMA = Field(
    kind="object",
    fields={"integrations": _TEXT_LIST, "devices": _TEXT_LIST, "entities": _TEXT_LIST},
)


class Selectable(Protocol):
    """What a selection looks at: `StateView` and `EntityInfo` both have it."""

    @property
    def entity_id(self) -> str: ...

    @property
    def integration(self) -> str: ...

    @property
    def device_key(self) -> str: ...


@dataclass(frozen=True, slots=True)
class Matcher:
    """Integrations (instance ids), devices (`<integration>/<device_key>`) and entity id
    patterns with `*` and `?`, compared case-sensitively."""

    integrations: frozenset[str] = frozenset()
    devices: frozenset[str] = frozenset()
    patterns: tuple[str, ...] = ()

    @classmethod
    def from_settings(cls, raw: Mapping[str, Iterable[str]]) -> Matcher:
        return cls(
            frozenset(raw.get("integrations", ())),
            frozenset(raw.get("devices", ())),
            tuple(raw.get("entities", ())),
        )

    @property
    def empty(self) -> bool:
        return not (self.integrations or self.devices or self.patterns)

    @property
    def by_owner(self) -> bool:
        """True if a rule needs to know the instance that registered the device."""
        return bool(self.integrations or self.devices)

    def matches(self, view: Selectable) -> bool:
        if view.integration in self.integrations:
            return True
        if f"{view.integration}/{view.device_key}" in self.devices:
            return True
        return any(fnmatchcase(view.entity_id, pattern) for pattern in self.patterns)


@dataclass(frozen=True, slots=True)
class Selection:
    """Without `include` everything is selected, otherwise what it matches; `exclude` wins."""

    include: Matcher = Matcher()
    exclude: Matcher = Matcher()

    @classmethod
    def from_settings(
        cls, include: Mapping[str, Iterable[str]], exclude: Mapping[str, Iterable[str]]
    ) -> Selection:
        return cls(Matcher.from_settings(include), Matcher.from_settings(exclude))

    def owner_needed(self, view: Selectable) -> bool:
        """True if a rule names integrations or devices and the owner of `view` is unknown
        (its device instance has not registered yet): such a view is held back."""
        return not view.integration and (self.include.by_owner or self.exclude.by_owner)

    def selects(self, view: Selectable) -> bool:
        if self.owner_needed(view):
            return False  # hold back rather than send what may be excluded
        if not self.include.empty and not self.include.matches(view):
            return False
        return not self.exclude.matches(view)


class LatestPending:
    """At most one unsent value per entity, oldest arrival first; a newer value replaces an
    unsent one in its place."""

    def __init__(self) -> None:
        self._items: dict[str, StateView] = {}

    def __len__(self) -> int:
        return len(self._items)

    def put(self, view: StateView) -> bool:
        """Queue a value; True if it replaced an unsent value of the same entity."""
        replaced = view.entity_uid in self._items
        self._items[view.entity_uid] = view
        return replaced

    def take(self) -> StateView | None:
        """The oldest pending value, removed; None if nothing is pending."""
        if not self._items:
            return None
        uid = next(iter(self._items))
        return self._items.pop(uid)

    def put_back(self, view: StateView) -> None:
        """Return a value that could not be sent to the front, unless a newer value of the same
        entity has arrived meanwhile (that one stays)."""
        if view.entity_uid in self._items:
            return
        self._items = {view.entity_uid: view, **self._items}


class Backoff:
    """The pause after a failed attempt: `initial`, doubled each time, at most `maximum`."""

    def __init__(self, initial: float = 1.0, maximum: float = 60.0) -> None:
        self._initial = initial
        self._maximum = maximum
        self._next = initial

    def next(self) -> float:
        pause = self._next
        self._next = min(self._next * 2, self._maximum)
        return pause

    def reset(self) -> None:
        self._next = self._initial


EXPORT_DIGITS = 12  # significant digits of a computed value in an export
_EXACT_DIGITS = 15
_MEASURED_DECIMALS = 9


def export_number(value: Decimal) -> Decimal:
    """A decimal for an export: as it is, unless it has more than 15 significant digits and
    more than 9 decimals (a computed value has, a mean for example; a measured one does not);
    that one is rounded to 12 significant digits."""
    if (
        not value.is_finite()
        or len(value.as_tuple().digits) <= _EXACT_DIGITS
        or -value.as_tuple().exponent <= _MEASURED_DECIMALS
    ):
        return value
    shift = value.adjusted() - EXPORT_DIGITS + 1
    return value.quantize(Decimal(1).scaleb(shift)).normalize()


def json_value(value: Value) -> object:
    """A value for JSON: a whole decimal as integer, another one as number if that loses
    nothing, else as text."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            return format(value, "f")
        value = export_number(value)
        if value == value.to_integral_value():
            return int(value)
        number = float(value)
        if Decimal(repr(number)) == value:
            return number
        return format(value, "f")
    return value


# a send that fails for these codes waits for the next connection instead of retrying
_LOST = frozenset({"connection_closed", "resource_unavailable"})


class ExportRunner:
    """The send loop of an export plugin on a broker connection.

    Per connection, in this order: the messages of `on_connected()` (drawn one at a time), the
    messages given to `push` (the newest per topic), then the values: the current state of all
    selected entities after each connection and every new value, at most one waiting per
    entity. `refresh()` acts like a new connection without one. A failed send waits for the
    next connection (connection lost) or for a growing pause (other errors) and is tried
    again first."""

    def __init__(
        self,
        context: PluginContext,
        connection: Connection,
        selection: Selection,
        encode: Callable[[StateView], Message | None],
        *,
        sendable: Callable[[StateView], bool] = lambda view: True,
        on_connected: Callable[[], Iterable[Message]] = lambda: (),
        feed_size: int = 1000,
    ) -> None:
        self._context = context
        self._connection = connection
        self._selection = selection
        self._encode = encode
        self._sendable = sendable
        self._on_connected = on_connected
        self._pending = LatestPending()
        self._queued: dict[str, Message] = {}  # pushed messages by topic, oldest first
        self._burst: Iterator[Message] | None = None
        self._backoff = Backoff()
        self._wake = asyncio.Event()  # something to send arrived or a connection was made
        self._generation = 0  # connections made so far, as the resource counts them
        self._refresh = False
        self._closed = False
        self._held: set[str] = set()  # entity uids held back while their owner is unknown
        self._owners: set[str] = set()  # instances seen as owners
        self._recheck = False  # a new owner appeared: look at the held-back entities again
        self._sent = 0
        self._coalesced = 0
        self._send_errors = 0
        self.messages_sent = 0
        self._feed: StateFeed = context.subscribe_states(maxsize=feed_size)

    def counters(self) -> dict[str, int]:
        return {
            "sent": self._sent,
            "coalesced": self._coalesced,
            "dropped": self._feed.dropped,
            "send_errors": self._send_errors,
            "pending": len(self._pending) + len(self._queued),
        }

    def push(self, messages: Iterable[Message]) -> None:
        for message in messages:
            self._queued[message.topic] = message
        self._wake.set()

    def refresh(self) -> None:
        self._refresh = True
        self._wake.set()

    async def run(self) -> None:
        helpers = [asyncio.create_task(self._read()), asyncio.create_task(self._watch())]
        try:
            await self._send_loop()
        finally:
            for task in helpers:
                task.cancel()
            await asyncio.gather(*helpers, return_exceptions=True)

    # --- input ------------------------------------------------------------------------------

    def _wanted(self, view: StateView) -> bool:
        if self._selection.owner_needed(view):
            self._held.add(view.entity_uid)
            return False
        self._held.discard(view.entity_uid)
        return self._selection.selects(view) and self._sendable(view)

    async def _read(self) -> None:
        async for view in self._feed:
            if view.integration and view.integration not in self._owners:
                self._owners.add(view.integration)
                if self._held:
                    self._recheck = True
                    self._wake.set()
            if self._wanted(view):
                self._coalesced += self._pending.put(view)
                self._wake.set()

    async def _watch(self) -> None:
        generation = 0
        try:
            while True:
                generation = await self._connection.wait_connected(generation)
                self._generation = generation
                self._wake.set()
        except CommunicationError:
            self._closed = True  # the resource has ended
            self._wake.set()

    async def _wait(self) -> None:
        self._wake.clear()
        await self._wake.wait()

    # --- output -----------------------------------------------------------------------------

    def _next(self) -> StateView | Message | None:
        if self._burst is not None:
            message = next(self._burst, None)
            if message is not None:
                self._queued.pop(message.topic, None)  # the burst has the newest of this topic
                return message
            self._burst = None
        if self._queued:
            topic = next(iter(self._queued))
            return self._queued.pop(topic)
        return self._pending.take()

    async def _send_loop(self) -> None:
        sent_for = 0  # the connection whose snapshot is queued
        while not self._closed:
            if self._generation != sent_for or (self._refresh and self._generation):
                sent_for = self._generation
                self._queue_snapshot()
            elif self._recheck:
                self._queue_held()
            item = self._next() if sent_for else None
            if item is None:
                await self._wait()
                continue
            await self._send(item)
            if self._generation == sent_for and not self._closed:
                await asyncio.sleep(0)  # let the event loop breathe between messages

    def _queue_snapshot(self) -> None:
        """After a (re)connect or a refresh: the burst of the connection, then the current
        state of everything wanted."""
        self._refresh = False
        self._backoff.reset()
        self._recheck = False
        self._burst = iter(self._on_connected())
        for view in self._context.snapshot_states():
            if self._wanted(view):
                self._pending.put(view)  # the current state, not counted as coalesced

    def _queue_held(self) -> None:
        """The held states whose owner is known by now, if they are wanted."""
        self._recheck = False
        held = self._held
        for view in self._context.snapshot_states():
            if view.entity_uid in held and view.integration and self._wanted(view):
                self._pending.put(view)

    def _put_back(self, item: StateView | Message) -> None:
        if isinstance(item, Message):
            if item.topic not in self._queued:  # unless a newer one arrived meanwhile
                self._queued = {item.topic: item, **self._queued}
        else:
            self._pending.put_back(item)

    async def _send(self, item: StateView | Message) -> None:
        if isinstance(item, StateView) and not self._context.is_exported(item.entity_uid):
            return  # deselected while it waited
        message = item if isinstance(item, Message) else self._encode(item)
        if message is None:
            return
        try:
            await self._connection.publish(
                message.topic, message.payload, qos=message.qos, retain=message.retain
            )
        except ValueError:
            self._send_errors += 1  # cannot be sent at all (too large): dropped
            name = item.topic if isinstance(item, Message) else item.entity_id
            self._context.log.warning("value of %s cannot be sent", name)
            return
        except CommunicationError as error:
            await self._send_failed(item, error)
            return
        if isinstance(item, Message):
            self.messages_sent += 1
        else:
            self._sent += 1
        self._backoff.reset()

    async def _send_failed(self, item: StateView | Message, error: CommunicationError) -> None:
        """The item goes back; a closed resource ends the loop, a lost connection waits for
        the next one, anything else backs off."""
        self._send_errors += 1
        self._put_back(item)
        if error.code == "closed":
            self._closed = True
        elif error.code in _LOST:
            generation = self._generation
            while self._generation == generation and not self._closed:
                await self._wait()
        else:
            await self._context.sleep(self._backoff.next())

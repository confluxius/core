"""Watching selected source values (plugin API 0.18.0): the graph of who computes what from
what over all instances, and one watch per declaration."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from decimal import Decimal

from confluxius.core.bus import EventBus, Subscription, SubscriptionClosed
from confluxius.core.events import StateChanged
from confluxius.core.outputs import is_value
from confluxius.core.registry import Registry, RegistryError
from confluxius.core.state import StateManager
from confluxius.plugin_api import Flag, PluginError, Quality, SourceValue

QUEUE = 1000  # state events kept between two wakes; a lost one wakes as well


class SourceGraph:
    """The declarations of all running instances. One per host: it tells every watch about
    registry changes and about changes of the graph."""

    def __init__(self, registry: Registry) -> None:
        self._watches: list[Watch] = []
        registry.add_listener(self.poke)

    def add(self, watch: Watch) -> None:
        self._watches.append(watch)
        self.poke()

    def remove(self, watch: Watch) -> None:
        if watch in self._watches:
            self._watches.remove(watch)
            self.poke()

    def poke(self) -> None:
        for watch in self._watches:
            watch.poke()

    def declarations(self) -> dict[str, frozenset[str]]:
        """Target -> the sources it is computed from, over all running instances."""
        edges: dict[str, frozenset[str]] = {}
        for watch in self._watches:
            for name, sources in watch.declared.items():
                edges[name] = edges.get(name, frozenset()) | sources
        return edges

    def origins(self, target: str) -> set[str]:
        return origins_in(self.declarations(), target)

    def cyclic(self, target: str) -> bool:
        return cyclic_in(self.declarations(), target)


def origins_in(edges: Mapping[str, Collection[str]], target: str) -> set[str]:
    """The values `target` comes from that nobody computes, through all targets."""
    found: set[str] = set()
    seen: set[str] = set()
    waiting = list(edges.get(target, ()))
    while waiting:
        current = waiting.pop()
        if current not in edges:
            found.add(current)
        elif current not in seen:
            seen.add(current)
            waiting.extend(edges[current])
    return found


def cyclic_in(edges: Mapping[str, Collection[str]], target: str) -> bool:
    """Is `target` computed from itself, directly or through other targets?"""
    seen: set[str] = set()
    waiting = list(edges.get(target, ()))
    while waiting:
        current = waiting.pop()
        if current == target:
            return True
        if current not in seen:
            seen.add(current)
            waiting.extend(edges.get(current, ()))
    return False


class Reach:
    """`cyclic_in` and `origins_in` for many targets of one unchanging edge map: every target
    is walked once, whoever asks (the strongly connected components of the graph, found
    without recursion).

    `origins` keeps only what a judgement needs: at most two of the origins, so that one
    and several can be told apart, and one `notable` origin if there is any."""

    def __init__(
        self, edges: Mapping[str, Collection[str]], notable: Callable[[str], bool]
    ) -> None:
        self._edges = edges
        self._notable = notable
        # per walked target: in a cycle, up to two origins, a notable origin
        self._found: dict[str, tuple[bool, tuple[str, ...], str | None]] = {}

    def cyclic(self, target: str) -> bool:
        found = self._of(target)
        return found is not None and found[0]

    def origins(self, target: str) -> set[str]:
        found = self._of(target)
        if found is None:
            return set()
        _, some, notable = found
        return set(some) if notable is None else {*some, notable}

    def _of(self, target: str):
        if target not in self._found and target in self._edges:
            self._walk(target)
        return self._found.get(target)

    def _walk(self, start: str) -> None:
        walk = _Walk(self._edges, self._found)
        walk.enter(start)
        while walk.waiting:
            target, remaining = walk.waiting[-1]
            if walk.advance(target, remaining):
                continue
            members = walk.leave(target)
            if members is not None:
                self._complete(members, walk.sources)

    def _complete(self, members: list[str], sources: Mapping[str, Collection[str]]) -> None:
        """All components these read are complete already."""
        own = set(members)
        cyclic = len(members) > 1 or members[0] in sources[members[0]]
        some: dict[str, None] = {}
        notable = None
        for member in members:
            for source in sources[member]:
                if source in own:
                    continue
                found, notable = self._below(source, notable)
                _keep_two(some, found)
        for member in members:
            self._found[member] = (cyclic, tuple(some), notable)

    def _below(self, source: str, notable: str | None) -> tuple[tuple[str, ...], str | None]:
        """The origins a source of a component brings, and the notable origin so far."""
        below = self._found.get(source)
        if below is None:  # nobody computes it: an origin
            if notable is None and self._notable(source):
                notable = source
            return (source,), notable
        return below[1], notable or below[2]


def _keep_two(some: dict[str, None], found: tuple[str, ...]) -> None:
    """Adds of `found` while `some` has fewer than two."""
    for one in found:
        if len(some) < 2:
            some[one] = None


class _Walk:
    """The state of one walk of `Reach` (Tarjan's strongly connected components, with a
    stack of its own instead of recursion)."""

    def __init__(self, edges: Mapping[str, Collection[str]], done: Mapping[str, object]) -> None:
        self._edges = edges
        self._done = done  # the targets of earlier walks, and of components completed now
        self.sources: dict[str, Collection[str]] = {}  # of the targets walked now
        self._order: dict[str, int] = {}
        self._low: dict[str, int] = {}
        self._open: list[str] = []  # walked, their component not yet complete
        self.waiting: list[tuple[str, Iterator[str]]] = []

    def enter(self, target: str) -> None:
        self._order[target] = self._low[target] = len(self._order)
        self._open.append(target)
        self.sources[target] = self._edges[target]
        self.waiting.append((target, iter(self.sources[target])))

    def advance(self, target: str, remaining: Iterator[str]) -> bool:
        """Goes on with the sources of `target`; True if it entered a new one."""
        for source in remaining:
            if source in self._done or source not in self._edges:
                continue
            if source not in self._order:
                self.enter(source)
                return True
            self._low[target] = min(self._low[target], self._order[source])
        return False

    def leave(self, target: str) -> list[str] | None:
        """`target` has no sources left: the members of its component if it is the root."""
        self.waiting.pop()
        if self.waiting:
            above = self.waiting[-1][0]
            self._low[above] = min(self._low[above], self._low[target])
        if self._low[target] != self._order[target]:
            return None
        members = [self._open.pop()]
        while members[-1] != target:
            members.append(self._open.pop())
        return members


def source_value(registry: Registry, states: StateManager, uid: str) -> SourceValue | None:
    """What a computed value gets from a source: None if there is no such active value (a
    button is none), a value of None while it has no usable one. The one rule for runtime and
    review."""
    try:
        record = registry.entity(uid)
    except RegistryError:
        return None
    if not record.active or not is_value(record.description):
        return None
    state = states.get(uid)
    unit = record.description.unit
    if state is None:
        return SourceValue(None, None, unit)
    usable = (
        state.quality is Quality.VALID
        and Flag.RESTORED not in state.flags
        and isinstance(state.value, Decimal)
    )
    return SourceValue(
        state.value if usable else None,
        state.measured_at,
        unit,
        substituted=usable and Flag.SUBSTITUTED in state.flags,
    )


class Watch:
    """Implements plugin_api.SourceWatch for one declaration."""

    def __init__(
        self,
        sources: Mapping[str, Sequence[str]],
        *,
        name: str,
        graph: SourceGraph,
        bus: EventBus,
        registry: Registry,
        states: StateManager,
    ) -> None:
        self.declared = {target: frozenset(used) for target, used in sources.items()}
        self._sources = frozenset().union(*self.declared.values())
        self._graph = graph
        self._registry = registry
        self._states = states
        self._subscription: Subscription[StateChanged] = bus.subscribe(
            StateChanged, name=name, maxsize=QUEUE
        )
        self._dropped = 0
        self._poked = True  # the first call returns at once
        self._closed = False
        graph.add(self)

    def poke(self) -> None:
        self._poked = True
        self._subscription.poke()

    async def changed(self) -> None:
        while True:
            if self._closed:
                raise PluginError("closed")
            # everything queued is taken before returning: what comes later wakes again
            events = self._subscription.drain()
            lost = self._subscription.dropped != self._dropped
            self._dropped = self._subscription.dropped
            relevant = any(event.state.entity_uid in self._sources for event in events)
            if relevant or lost or self._poked:
                self._poked = False
                return
            try:
                await self._subscription.wait()
            except SubscriptionClosed:
                raise PluginError("closed") from None

    def read(self, source_uid: str) -> SourceValue | None:
        if source_uid not in self._sources:
            raise PluginError("not_allowed", reason="source_not_declared")
        return source_value(self._registry, self._states, source_uid)

    def cyclic(self, target_uid: str) -> bool:
        return self._graph.cyclic(target_uid)

    def origins(self, target_uid: str) -> Mapping[str, str]:
        found = {}
        for uid in self._graph.origins(target_uid):
            try:
                found[uid] = self._registry.entity(uid).description.value_behavior
            except RegistryError:
                found[uid] = ""
        return found

    def close(self) -> None:
        """Take the declaration back; the targets are no longer computed."""
        if self._closed:
            return
        self._closed = True
        self._subscription.close()
        self._graph.remove(self)
        for target in self.declared:
            self._states.mark_unavailable(target)

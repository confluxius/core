"""Source ranking: when several entities carry the same role, the best-ranked valid one is
active. A failing source is replaced at once; switching back to a better one waits for a
hold time on the monotonic clock so a flapping source does not cause flapping selection."""

from __future__ import annotations

from collections.abc import Iterable

from confluxius.core.bus import EventBus
from confluxius.core.clock import Clock
from confluxius.core.events import ActiveSourceChanged
from confluxius.core.registry import EntityRecord
from confluxius.core.state import State
from confluxius.plugin_api.vocabulary import NONE, Quality


class SourceSelector:
    def __init__(self, clock: Clock, bus: EventBus, *, hold_seconds: float = 60.0) -> None:
        self._clock = clock
        self._bus = bus
        self._hold = hold_seconds
        self._candidates: dict[str, list[str]] = {}
        self._role_of: dict[str, str] = {}
        self._valid_since: dict[str, float] = {}
        self._active: dict[str, str | None] = {}

    def load(self, entities: Iterable[EntityRecord]) -> None:
        """Rebuild the candidate lists; the previous selection and validity are discarded."""
        self._rebuild(entities)
        self._valid_since = {}
        self._active = {}

    def reload(self, entities: Iterable[EntityRecord], states: Iterable[State]) -> None:
        """Rebuild the candidate lists but keep selection and validity of remaining candidates.

        Ids that are no longer candidates are dropped (a removed active source frees its role,
        and so does one that now carries another role).
        New candidates with a valid state count as valid since now; then every role is
        evaluated once, so the hold time still applies and an unchanged selection is silent.
        """
        known = set(self._role_of)
        self._rebuild(entities)
        self._valid_since = {
            uid: since for uid, since in self._valid_since.items() if uid in self._role_of
        }
        now = self._clock.monotonic()
        for state in states:
            uid = state.entity_uid
            if uid in self._role_of and uid not in known and state.quality is Quality.VALID:
                self._valid_since[uid] = now
        for role in list(self._active):
            active = self._active[role]
            if role not in self._candidates:
                del self._active[role]
                if active is not None:
                    self._bus.publish(ActiveSourceChanged(role=role, entity_uid=None))
            elif active is not None and self._role_of.get(active) != role:
                # removed, or it now carries another role (the user changed it)
                self._active[role] = None
                self._bus.publish(ActiveSourceChanged(role=role, entity_uid=None))
        self.reevaluate()

    def reevaluate(self) -> None:
        """Check every role again without an observation (the hold time may have passed)."""
        for role in self._candidates:
            self._evaluate(role)

    async def run(self, every: float = 5.0) -> None:
        """Re-evaluate all roles every `every` seconds so a switch back needs no observation."""
        while True:
            await self._clock.sleep(every)
            self.reevaluate()

    def _rebuild(self, entities: Iterable[EntityRecord]) -> None:
        ranked: dict[str, list[tuple[int, str]]] = {}
        self._role_of = {}
        for record in entities:
            role = record.description.role
            if role == NONE or not record.active:
                continue
            ranked.setdefault(role, []).append((record.description.source_rank, record.uid))
            self._role_of[record.uid] = role
        self._candidates = {
            role: [uid for _, uid in sorted(items)] for role, items in ranked.items()
        }

    def active(self, role: str) -> str | None:
        return self._active.get(role)

    def observe(self, state: State) -> None:
        uid = state.entity_uid
        role = self._role_of.get(uid)
        if role is None:
            return
        if state.quality is Quality.VALID:
            self._valid_since.setdefault(uid, self._clock.monotonic())
        else:
            self._valid_since.pop(uid, None)
        self._evaluate(role)

    def _evaluate(self, role: str) -> None:
        candidates = self._candidates[role]
        current = self._active.get(role)
        if current not in candidates:
            current = None  # no candidate of this role any more: choose anew
        if current is None or current not in self._valid_since:
            chosen = next((uid for uid in candidates if uid in self._valid_since), None)
            if chosen is None:
                return  # nothing valid: keep the selection
        else:
            now = self._clock.monotonic()
            chosen = current
            for uid in candidates[: candidates.index(current)]:
                since = self._valid_since.get(uid)
                if since is not None and now - since >= self._hold:
                    chosen = uid
                    break
        if chosen != current:
            self._active[role] = chosen
            self._bus.publish(ActiveSourceChanged(role=role, entity_uid=chosen))

"""What was told about the level of the battery groups, and what is to be told now."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

OK = "ok"


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupLevel:
    """A battery group as it is now. The numbers are texts, None while there are none."""

    instance: str
    setup: str = ""  # changes with what is compared
    notify: bool = False
    level: str = ""  # ok, hint or warning; empty: the group has not said anything yet
    name: str = ""
    reference_name: str = ""
    reference: str | None = None
    soc: str | None = None
    deviation: str | None = None
    hint: str = ""
    warning: str = ""
    clear: str = ""
    minutes: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class LevelNotice:
    instance: str
    name: str
    level: str
    before: str  # the level told before
    reference_name: str
    reference: str | None
    soc: str | None
    deviation: str | None
    limit: str  # that was reached, or below which it is now
    minutes: int
    at: float  # monotonic


@dataclass(frozen=True, slots=True)
class Told:
    setup: str
    level: str


class LevelWatch:
    """Compares the level of every group with the one told last."""

    def __init__(self) -> None:
        self.told: dict[str, Told] = {}

    def restore(self, told: Mapping[str, Told]) -> None:
        self.told = dict(told)

    def clear(self) -> None:
        self.told.clear()

    def step(self, now: float, groups: Iterable[GroupLevel]) -> tuple[list[LevelNotice], set[str]]:
        """The notices to send, and the groups whose waiting messages are pointless now."""
        notices: list[LevelNotice] = []
        pointless: set[str] = set()
        present = set()
        for group in groups:
            present.add(group.instance)
            if not group.level:
                continue  # silence is no all-clear
            told = self.told.get(group.instance)
            if told is not None and (not group.notify or told.setup != group.setup):
                pointless.add(group.instance)
                told = None
            if not group.notify:
                self.told.pop(group.instance, None)
                continue
            before = OK if told is None else told.level
            self.told[group.instance] = Told(group.setup, group.level)
            if group.level != before:
                notices.append(_notice(now, group, before))
        for gone in self.told.keys() - present:
            pointless.add(gone)
            del self.told[gone]
        return notices, pointless


def _notice(now: float, group: GroupLevel, before: str) -> LevelNotice:
    limits = {OK: group.clear, "hint": group.hint, "warning": group.warning}
    return LevelNotice(
        instance=group.instance,
        name=group.name,
        level=group.level,
        before=before,
        reference_name=group.reference_name,
        reference=group.reference,
        soc=group.soc,
        deviation=group.deviation,
        limit=limits[group.level],
        minutes=group.minutes,
        at=now,
    )

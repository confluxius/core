"""Values a target is meant to get that the history never stores: nothing of them ever
reaches a target that sends from the history."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace

from confluxius.core.registry import EntityRecord, Registry
from confluxius.plugin_api.export import Selection
from confluxius.storage.history_export import HistoryExports
from confluxius.storage.history_policy import PolicyResolver, subject_for

LIMIT = 50


class NeverRecorded:
    """The list per target. The interface asks every few seconds, and the list takes a look at
    every value: it is kept until the registry or what the target may get changes."""

    def __init__(
        self,
        exports: HistoryExports,
        registry: Registry,
        resolver: PolicyResolver,  # the one the history is written with
        owner: Callable[[str], str | None],  # device uid -> the instance that registered it
    ) -> None:
        self._exports = exports
        self._registry = registry
        self._resolver = resolver
        self._owner = owner
        self._kept: dict[str, tuple[object, list[tuple[str, str]], int]] = {}

    def of(
        self,
        target: str,
        entry: Mapping,
        name: Callable[[EntityRecord], str],
        language: str,
    ) -> tuple[list[dict[str, str]], int]:
        """At most LIMIT of them as {uid, name}, ordered by name, and how many there are."""
        file_filter = _file_filter(entry)
        key = (self._registry.revision, self._exports.stamp(target), file_filter, language)
        kept = self._kept.get(target)
        if kept is None or kept[0] != key:
            found, settled = self._look(target, file_filter, name)
            found.sort(key=lambda item: (item[1].casefold(), item[0]))
            kept = (key, found[:LIMIT], len(found))
            if settled:
                self._kept[target] = kept
        return [{"uid": uid, "name": shown} for uid, shown in kept[1]], kept[2]

    def _look(
        self, target: str, file_filter: Selection, name: Callable[[EntityRecord], str]
    ) -> tuple[list[tuple[str, str]], bool]:
        """The (uid, name) of the values, and whether each of them could be judged."""
        found: list[tuple[str, str]] = []
        settled = True
        for record in self._exports.allowed_records(target):
            if record.orphaned:
                continue  # nothing of it is recorded by any rule
            subject = subject_for(self._registry, record.uid)
            if subject is None or self._resolver.resolve(subject).policy.strategy != "never":
                continue
            # a filter by instance asks for the one that registered the device, as the
            # history feed of the plugin does
            view = replace(subject, integration=self._owner(record.device_uid) or "")
            if file_filter.owner_needed(view):
                settled = False  # an owner can become known without any other change
                continue
            if file_filter.selects(view):
                found.append((record.uid, name(record)))
        return found, settled


def _file_filter(entry: Mapping) -> Selection:
    """`include` and `exclude` of a target from the YAML file; one set up in the interface has
    neither."""
    settings = entry.get("settings") or {}
    return Selection.from_settings(settings.get("include") or {}, settings.get("exclude") or {})

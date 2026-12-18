"""Keeping the automations: the list with the status of the engine, and the changes to it.

The rules are a section of the configuration. A change replaces the whole list in a version of
its own, after the list as it would be has been checked; the engine takes the new rules over
when the version is activated."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from datetime import UTC
from typing import Any, Protocol

from confluxius.core.automation import RuleStatus
from confluxius.core.automation_rules import parse_rules
from confluxius.integration_service import ChangeResult

SECTION = "automations"


class Sections(Protocol):
    async def stored_section(self, name: str) -> tuple[int | None, object]: ...

    async def save_section(
        self, name: str, value: object, base_revision: int | None
    ) -> ChangeResult: ...


def _field(path: Sequence[object]) -> str:
    return ".".join(str(part) for part in path)


def _shown(status: RuleStatus) -> dict[str, Any]:
    """The status as JSON: the time as UTC text, the list as a list."""
    shown = asdict(status)
    shown["incomplete"] = list(status.incomplete)
    if status.last_fired is not None:
        shown["last_fired"] = status.last_fired.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return shown


class AutomationService:
    def __init__(
        self,
        sections: Sections,
        engine_status: Callable[[], list[RuleStatus]],
        yaml_owned: Callable[[], bool],
        yaml_rules: Callable[[], list[dict]],
        *,
        targets: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._sections = sections
        self._status = engine_status
        self._yaml_owned = yaml_owned
        self._yaml_rules = yaml_rules  # what the file holds, shown when it owns the section
        # where messages can go: whether notifications are on, the broker resources
        self._targets = targets

    async def _rules(self) -> tuple[int | None, list[dict]]:
        revision, stored = await self._sections.stored_section(SECTION)
        if not isinstance(stored, list):
            return revision, []
        return revision, [dict(r) for r in stored if isinstance(r, Mapping)]

    async def listing(self) -> dict[str, Any]:
        revision, rules = await self._rules()
        if self._yaml_owned():
            rules = [dict(rule) for rule in self._yaml_rules()]
        status = {s.id: s for s in self._status()}
        items = []
        for rule in rules:
            found = status.get(str(rule.get("id")))
            shown = None if found is None else _shown(found)
            items.append({"rule": rule, "status": shown})
        targets = (
            {"notify_available": False, "brokers": []} if self._targets is None else self._targets()
        )
        return {
            "revision": revision,
            "from_yaml": self._yaml_owned(),
            "items": items,
            "targets": targets,
        }

    async def put(self, rule: Mapping[str, object], base_revision: int | None) -> ChangeResult:
        if self._yaml_owned():
            return ChangeResult(False, "section_owned_by_yaml")
        _, rules = await self._rules()
        rule_id = rule.get("id")
        position = next((i for i, r in enumerate(rules) if r.get("id") == rule_id), None)
        if position is None:
            rules.append(dict(rule))
        else:
            rules[position] = dict(rule)
        return await self._save(rules, base_revision, only=rule_id)

    async def delete(self, rule_id: str, base_revision: int | None) -> ChangeResult:
        if self._yaml_owned():
            return ChangeResult(False, "section_owned_by_yaml")
        _, rules = await self._rules()
        kept = [r for r in rules if r.get("id") != rule_id]
        if len(kept) == len(rules):
            return ChangeResult(False, "not_found")
        return await self._sections.save_section(SECTION, kept, base_revision)

    async def set_enabled(
        self, rule_id: str, enabled: bool, base_revision: int | None
    ) -> ChangeResult:
        if self._yaml_owned():
            return ChangeResult(False, "section_owned_by_yaml")
        _, rules = await self._rules()
        found = next((r for r in rules if r.get("id") == rule_id), None)
        if found is None:
            return ChangeResult(False, "not_found")
        found["enabled"] = enabled
        return await self._save(rules, base_revision, only=rule_id)

    async def _save(
        self, rules: list[dict], base_revision: int | None, *, only: object
    ) -> ChangeResult:
        """Check the list as it would be and save it. Only a problem of the rule that was
        changed refuses the change: another rule that is wrong already does not block it."""
        _, issues = parse_rules(rules)
        for issue in issues:
            index = issue.path[0] if issue.path and isinstance(issue.path[0], int) else None
            if index is None or rules[index].get("id") == only:
                return ChangeResult(False, "invalid_parameter", field=_field(issue.path))
        return await self._sections.save_section(SECTION, rules, base_revision)

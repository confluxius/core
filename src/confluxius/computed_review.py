"""The platform side of the review of computed values.

It answers the review of the plugin `computed` from the registry, the states and what the
running instances declared. Read-only: it never creates a watch or a plugin context, which
would wake the running instances and, when closed, make their values unavailable."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Any

from confluxius.config.validation import ConfigIssue
from confluxius.config_service import Issue, issue_of
from confluxius.core.catalog import Catalog, CatalogError
from confluxius.core.registry import Registry, RegistryError, device_uid, entity_uid
from confluxius.core.state import StateManager
from confluxius.core.tool_errors import ToolError
from confluxius.i18n import Translator
from confluxius.i18n.translator import description_text
from confluxius.integrations.computed.plugin import ComputedValues
from confluxius.integrations.computed.review import Finding, Preview, review
from confluxius.plugin_api import EntityDescription, SourceValue
from confluxius.plugin_api import schema as schemas
from confluxius.plugins.source_watch import Reach, SourceGraph, source_value
from confluxius.web.serialize import value_json

PLUGIN = "computed"
# between two checks the platform gets this many times the duration of the last one
_PAUSE_FACTOR = 3
_MAX_PAUSE = 5.0  # seconds


@dataclass(frozen=True, slots=True)
class Checked:
    """The review of one draft. With findings of the schema nothing else was looked at."""

    uids: dict[str, str]  # value key -> entity uid
    findings: list[Finding]
    previews: dict[str, Preview]
    schema: list[schemas.Issue]  # paths relative to the settings

    @property
    def errors(self) -> list[Finding]:
        return [finding for finding in self.findings if finding.severity == "error"]


def finding_issue(
    finding: Finding, prefix: tuple[str | int, ...], language: str, translator: Translator
) -> Issue:
    """A finding as the API shows it; `prefix` leads to the settings."""
    path = prefix
    if finding.index is not None:
        path = (*path, "values", finding.index)
        if finding.field is not None:
            path = (*path, finding.field)
        if finding.input is not None:
            path = (*path, finding.input)
    params = dict(finding.params)
    return Issue(
        path,
        finding.code,
        params,
        translator.translate(f"core.computed.finding.{finding.code}", language, **params),
        translator.translate(f"core.computed.advice.{finding.code}", language, **params),
    )


def read_draft(settings: Mapping[str, object]) -> tuple[Any, list[schemas.Issue]]:
    """The settings of a draft against the schema of the plugin, with its defaults. Only
    looks at what it is given, so it can run beside the event loop."""
    return schemas.validate(ComputedValues.settings_schema, dict(settings))


class EditorService:
    """What the editor of computed values asks the platform: the catalog, and what is wrong
    with a draft and what it would give. One check at a time, with room in between: checks
    run in the event loop that also takes the data, and a user types."""

    def __init__(
        self,
        *,
        catalog: Catalog,
        translator: Translator,
        reviewer: Callable[[], Reviewer | None],
        saved: Callable[[str], Awaitable[tuple[int | None, Mapping[str, object] | None]]],
        plugin_of: Callable[[str], str | None],
    ) -> None:
        self._catalog = catalog
        self._translator = translator
        self._reviewer = reviewer
        self._saved = saved  # instance -> active revision and its entry in that version
        self._plugin_of = plugin_of  # instance -> plugin of the running one
        self._lock = asyncio.Lock()
        self._free_at = 0.0

    def catalog(self) -> dict[str, Any]:
        classes = []
        for key in self._catalog.measurement_classes.keys():  # noqa: SIM118 - no dict
            found = self._catalog.measurement_classes.get(key)
            units = None if found.units is None else list(found.units)
            classes.append({"key": key, "units": units, "counter": found.counter})
        return {"measurement_classes": classes, "units": self._catalog.units.keys()}

    async def check(
        self, plugin: str, instance_id: str, settings: Mapping[str, object], language: str
    ) -> dict[str, Any]:
        if plugin != PLUGIN:
            raise ToolError("unknown_plugin")
        async with self._lock:
            loop = asyncio.get_running_loop()
            await asyncio.sleep(max(0.0, self._free_at - loop.time()))
            revision, entry = await self._saved(instance_id)
            stored = self._stored(instance_id, entry)
            reviewer = self._reviewer()
            if reviewer is None:
                raise ToolError("not_available")
            started = time.perf_counter()
            # most of the time of a large check; the data keeps coming in meanwhile
            draft = await asyncio.to_thread(read_draft, settings)
            checked = reviewer.review(instance_id, settings, stored, draft)
            spent = time.perf_counter() - started
            self._free_at = loop.time() + min(spent * _PAUSE_FACTOR, _MAX_PAUSE)
        return {
            "revision": revision,
            "uids": checked.uids,
            "findings": [
                *(self._schema_finding(issue, language) for issue in checked.schema),
                *(self._finding(finding, language) for finding in checked.findings),
            ],
            "previews": {
                key: self._preview(preview, language) for key, preview in checked.previews.items()
            },
        }

    def _stored(
        self, instance_id: str, entry: Mapping[str, object] | None
    ) -> Mapping[str, object] | None:
        """The saved settings to compare with, None for a new device."""
        if entry is None:
            running = self._plugin_of(instance_id)
            if running is None:
                return None
            raise ToolError("from_yaml" if running == PLUGIN else "id_taken")
        if entry.get("plugin") != PLUGIN:
            raise ToolError("id_taken")
        settings = entry.get("settings")
        return settings if isinstance(settings, Mapping) else {}

    def _finding(self, finding: Finding, language: str) -> dict[str, Any]:
        issue = finding_issue(finding, (), language, self._translator)
        return {
            "severity": finding.severity,
            "code": finding.code,
            "index": finding.index,
            "field": finding.field,
            "input": finding.input,
            "params": issue.params,
            "message": issue.message,
            "hint": issue.hint,
        }

    def _schema_finding(self, found: schemas.Issue, language: str) -> dict[str, Any]:
        path = tuple(found.path)
        place = path[1:4] if path[:1] == ("values",) else ()
        index, name, number = (*place, None, None, None)[:3]
        issue = issue_of(
            ConfigIssue("", ("settings", *path), None, found.code, found.params),
            language,
            self._translator,
        )
        return {
            "severity": "error",
            "code": found.code,
            "index": index if isinstance(index, int) else None,
            "field": name if isinstance(name, str) else None,
            "input": number if isinstance(number, int) else None,
            "params": dict(found.params),
            "message": issue.message,
            "hint": issue.hint,
        }

    def _preview(self, preview: Preview, language: str) -> dict[str, Any]:
        reason = None
        if preview.reason is not None:
            reason = {
                "code": preview.reason,
                "names": list(preview.names),
                "message": self._translator.translate(
                    f"core.computed.reason.{preview.reason}", language
                ),
            }
        return {
            "value": None if preview.value is None else value_json(preview.value)[1],
            "incomplete": preview.incomplete,
            "reason": reason,
        }


class Reviewer:
    def __init__(
        self,
        registry: Registry,
        states: StateManager,
        graph: Callable[[], SourceGraph],
        translator: Translator,
        language: Callable[[], str],
    ) -> None:
        self._registry = registry
        self._states = states
        self._graph = graph
        self._translator = translator
        self._language = language

    def review(
        self,
        instance_id: str,
        settings: Mapping[str, object],
        stored: Mapping[str, object] | None,
        draft: tuple[Any, list[schemas.Issue]] | None = None,
    ) -> Checked:
        """`stored`: the saved settings of this instance, None for a new device; `draft`:
        what `read_draft` said about the settings, if the caller asked it already."""
        draft, issues = read_draft(settings) if draft is None else draft
        if issues:
            return Checked({}, [], {}, issues)
        entries = draft["values"]
        before = None if stored is None else _stored_entries(stored)
        uids = {
            one["key"]: entity_uid(PLUGIN, instance_id, one["key"])
            for one in [*(before or ()), *entries]
        }
        findings, previews = review(
            entries,
            before,
            uids,
            _World(self._registry, self._states, self._graph(), self._translator, self._language()),
            device_uid(PLUGIN, instance_id) + ":",
        )
        return Checked({one["key"]: uids[one["key"]] for one in entries}, findings, previews, [])


def _stored_entries(stored: Mapping[str, object]) -> list[dict[str, Any]]:
    """What the review compares with, from settings nobody may have checked (a configuration
    version is not validated against the plugin): the fixed attributes with their defaults."""
    values = stored.get("values")
    return [
        {
            "key": one["key"],
            "name": str(one.get("name") or one["key"]),
            "measurement_class": one.get("measurement_class") or "other",
            "unit": one.get("unit") or "",
            "value_behavior": one.get("value_behavior") or "measurement",
        }
        for one in (values if isinstance(values, list) else ())
        if isinstance(one, Mapping) and isinstance(one.get("key"), str)
    ]


class _World:
    def __init__(self, registry, states, graph: SourceGraph, translator, language: str) -> None:
        self._registry: Registry = registry
        self._states: StateManager = states
        self._edges = graph.declarations()  # once per review
        self._translator: Translator = translator
        self._language = language

    def source(self, uid: str) -> SourceValue | None:
        return source_value(self._registry, self._states, uid)

    def behavior(self, uid: str) -> str:
        try:
            return self._registry.entity(uid).description.value_behavior
        except RegistryError:
            return ""

    def label(self, uid: str) -> str:
        try:
            record = self._registry.entity(uid)
            device = self._registry.device(record.device_uid)
        except RegistryError:
            return uid
        description = record.description
        name = record.overrides.name or description_text(
            self._translator,
            device.integration,
            description.name,
            self._language,
            description.name_params_map,
        )
        return f"{device.name} · {name}"

    def edges(self) -> Mapping[str, Collection[str]]:
        return self._edges

    def check_entity(self, description: EntityDescription) -> str | None:
        try:
            self._registry.catalog.check(description)
        except CatalogError as error:
            return error.code
        return None

    def known(self, uid: str) -> bool:
        try:
            self._registry.entity(uid)  # orphaned ones stay in the registry, with their data
        except RegistryError:
            return False
        return True

    def reach(self, edges: Mapping[str, Collection[str]]) -> Reach:
        return Reach(edges, lambda uid: self.behavior(uid) == "total_resetting")

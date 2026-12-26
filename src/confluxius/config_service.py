"""The master data of the platform (name, language, location, order of the device list) on top of the configuration
versions: what the dialog of the web UI reads and writes.

A section belongs to exactly one source. A section that stands at the top level of the YAML
file is read only here; every other section is stored in a configuration version. A change
is saved as a draft, checked and activated in one step and takes effect after a restart
(`restart_required`)."""

from __future__ import annotations

import logging
import zoneinfo
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal

from confluxius.config.versions import ConfigVersions
from confluxius.i18n import Translator

SECTIONS = ("name", "language", "location", "device_order")
LOCATION_KEYS = ("latitude", "longitude", "elevation", "timezone")
Source = Literal["yaml", "version", "default"]

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Section:
    value: object
    source: Source
    editable: bool


@dataclass(frozen=True, slots=True)
class MasterData:
    revision: int | None
    restart_required: bool
    sections: dict[str, Section]


@dataclass(frozen=True, slots=True)
class Issue:
    path: tuple[str | int, ...]
    code: str
    params: Mapping[str, object]
    message: str
    hint: str


@dataclass(frozen=True, slots=True)
class WriteResult:
    ok: bool
    code: str | None = None
    revision: int | None = None
    restart_required: bool = False
    active: int | None = None  # the active revision a stale write ran into
    issues: tuple[Issue, ...] = field(default_factory=tuple)


def issue_of(item, language: str, translator: Translator) -> Issue:
    """A finding of the configuration check as the API shows it, in the given language."""
    message = translator.translate(item.message_key, language, **item.params)
    hint = translator.translate(item.hint_key, language, **item.params)
    return Issue(tuple(item.path), item.code, dict(item.params), message, hint)


class MasterDataService:
    def __init__(
        self,
        versions: ConfigVersions,
        *,
        settings: Callable[[], Mapping[str, object]],
        yaml_sections: Callable[[], frozenset[str]],
        translator: Translator,
        apply: Callable[[Mapping[str, object]], None],
    ) -> None:
        self._apply = apply
        self._versions = versions
        self._settings = settings
        self._yaml_sections = yaml_sections
        self._translator = translator

    def timezones(self) -> list[str]:
        """The zone names the platform knows, region names only (`Europe/Berlin`, not `Europe`)."""
        names = zoneinfo.available_timezones()
        return sorted(
            n for n in names if ("/" in n and not n.startswith(("posix/", "right/"))) or n == "UTC"
        )

    async def read(self) -> MasterData:
        revision = self._versions.active_revision
        content = await self._content(revision)
        settings = self._settings()
        owned = self._yaml_sections()
        sections: dict[str, Section] = {}
        for name in SECTIONS:
            if name in owned:
                sections[name] = Section(settings.get(name), "yaml", False)
            elif name in content:
                sections[name] = Section(content[name], "version", True)
            else:
                sections[name] = Section(settings.get(name), "default", True)
        return MasterData(revision, self._versions.restart_required, sections)

    async def write(self, base_revision: int | None, values: Mapping[str, object]) -> WriteResult:
        owned = self._yaml_sections()
        if any(name in owned for name in values):
            return WriteResult(False, "section_owned_by_yaml")
        # the content of exactly the base the transaction checks: with the content of
        # another version, a release taken back since could return
        content = await self._content(base_revision)
        content.update(values)
        current = not self._versions.restart_required
        saved = await self._versions.save_draft(content, base_revision, origin="ui")
        if not saved.ok:
            return self._failed(saved)
        done = await self._versions.activate(saved.revision, base_revision)
        if not done.ok:
            await self._versions.discard(saved.revision)  # no draft is left behind
            return self._failed(done)
        try:
            self._apply(values)
        except Exception as error:  # noqa: BLE001 - the version is active; a restart applies it
            log.error(
                "master data saved but not applied: %s (master_data_not_applied)",
                type(error).__name__,
            )
        else:
            if current:  # nothing else waited: the platform now runs with this version
                self._versions.loaded_revision = done.revision
        return WriteResult(True, None, done.revision, self._versions.restart_required)

    async def _content(self, revision: int | None) -> dict:
        if revision is None:
            return {}
        found = await self._versions.get(revision)
        return {} if found is None else dict(found[1])

    def _failed(self, result) -> WriteResult:
        language = str(self._settings().get("language", "en"))
        issues = tuple(self._issue(item, language) for item in result.issues)
        return WriteResult(False, result.code, None, False, result.active_revision, issues)

    def _issue(self, item, language: str) -> Issue:
        return issue_of(item, language, self._translator)

"""Change the active configuration: read a version, save and activate a new one, and say how it went.
Shared by the services that change devices and outputs while the platform runs."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from confluxius.config.versions import ConfigVersions, VersionResult
from confluxius.config_service import Issue, issue_of
from confluxius.i18n import Translator


@dataclass(frozen=True, slots=True)
class ChangeResult:
    """Outcome of `remove` and `update`. `code` is None, stale_revision, not_found, from_yaml,
    invalid, not_changeable (`field` names it), invalid_parameter (`field`), plugin_unknown,
    secret_store_unavailable, secret_name_invalid, stop_failed or start_failed."""

    ok: bool
    code: str | None
    state: str | None = None  # state of the instance after an update
    revision: int | None = None
    restart_required: bool = False
    active: int | None = None
    issues: tuple[Issue, ...] = ()
    rolled_back: bool = False
    field: str | None = None
    # an off that was not saved: control is off now, a restart would switch it on again
    control_off_unsaved: bool = False


class VersionChanges:
    """Nothing in here takes a lock: the caller holds the one its changes run under."""

    def __init__(
        self,
        versions: ConfigVersions,
        *,
        mark_applied: Callable[[int], None],
        settings: Callable[[], Mapping[str, object]],
        translator: Translator,
    ) -> None:
        self._versions = versions
        self._mark_applied = mark_applied
        self._settings = settings
        self._translator = translator

    @property
    def active_revision(self) -> int | None:
        return self._versions.active_revision

    async def content(self, revision: int | None) -> dict:
        """The content of a version; empty without one."""
        if revision is None:
            return {}
        found = await self._versions.get(revision)
        return {} if found is None else dict(found[1])

    async def save_and_activate(
        self, content: dict, before: int | None, *, comment: str = ""
    ) -> VersionResult:
        """Save `content` as a version and activate it; the result of the step that failed, or
        of the activation. No draft is left behind."""
        versions = self._versions
        saved = await versions.save_draft(content, before, origin="ui", comment=comment)
        if not saved.ok:
            return saved
        assert saved.revision is not None  # it was saved
        done = await versions.activate(saved.revision, before)
        if not done.ok:
            await versions.discard(saved.revision)
        return done

    async def activate(self, content: dict, before: int | None) -> int | ChangeResult:
        """`save_and_activate`; the new revision, or the refusal as a ChangeResult."""
        done = await self.save_and_activate(content, before)
        if not done.ok:
            return self._refused(done)
        assert done.revision is not None  # it is active
        return done.revision

    async def apply(self, content: dict, before: int | None) -> ChangeResult:
        """`activate` for a change the running platform has taken over once it is committed."""
        added = await self.activate(content, before)
        if isinstance(added, ChangeResult):
            return added
        self.take_over(added, self.runs(before))
        return ChangeResult(True, None, None, added, self._versions.restart_required)

    def runs(self, revision: int | None) -> bool:
        """Whether the platform runs with this version: no other change waits for a restart."""
        return self._versions.loaded_revision == revision

    def take_over(self, revision: int, clean: bool) -> None:
        """The platform runs with `revision` now. `clean`: it did with the version before
        (`runs`, asked when the change began); else that change still waits for a restart."""
        if clean:
            self._versions.loaded_revision = revision
            self._mark_applied(revision)

    def _refused(self, result) -> ChangeResult:
        language = str(self._settings().get("language", "en"))
        issues = tuple(issue_of(item, language, self._translator) for item in result.issues)
        if result.code == "stale_revision":
            return ChangeResult(False, "stale_revision", active=result.active_revision)
        return ChangeResult(False, result.code, active=result.active_revision, issues=issues)

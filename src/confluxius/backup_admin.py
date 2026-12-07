"""What the page "backup" of the web UI reads and writes: the state and the files of the
backup service, and its settings in the configuration versions."""

from __future__ import annotations

import copy
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path

from confluxius.backup_keeper import BackupKeeper
from confluxius.backup_service import BackupRefused, BackupService
from confluxius.config.versions import ConfigVersions
from confluxius.config_service import WriteResult, issue_of
from confluxius.i18n import Translator
from confluxius.storage.backup_package import list_packages

SETTINGS = ("enabled", "time", "keep", "target")


class BackupAdmin:
    def __init__(
        self,
        service: BackupService,
        *,
        keeper: BackupKeeper,
        versions: ConfigVersions | None,
        data_dir: Path,
        settings: Callable[[], Mapping],
        yaml_sections: Callable[[], frozenset[str]],
        user_name: Callable[[int], Awaitable[str | None]],
        translator: Translator,
    ) -> None:
        self._service = service
        self._keeper = keeper
        self._versions = versions
        self._data_dir = data_dir
        self._settings = settings
        self._yaml_sections = yaml_sections
        self._user_name = user_name
        self._translator = translator

    async def read(self, operator: bool) -> dict[str, object]:
        """The state of the page. Paths only for an operator."""
        status = self._service.status()
        versions = self._versions
        editable = versions is not None and "storage" not in self._yaml_sections()
        running = self._settings()["storage"]["backup"]
        shown = {key: running[key] for key in SETTINGS}
        if versions is not None and editable:
            stored = (await self._content(versions.active_revision)).get("storage")
            wanted = stored.get("backup") if isinstance(stored, Mapping) else None
            if isinstance(wanted, Mapping):
                shown.update({key: wanted[key] for key in SETTINGS if key in wanted})
        if not operator:
            shown["target"] = ""
        owner = None
        key = self._keeper.current()
        if key is not None:
            name = await self._user_name(key.user_id)
            if name is not None:
                owner = {"name": name, "since": key.wrapped_at}
        items = [
            {
                "name": info.name,
                "size": info.size,
                "created": info.created.strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            for info in reversed(list_packages(self._service.target))
        ]
        return {
            "state": status["state"],
            "running": status["running"],
            "enabled": status["enabled"],
            "last_success": status["last_success"],
            "last_error": status["last_error"],
            "next_run": self._service.next_run(),
            "same_device": self._service.same_device(),
            "owner": owner,
            "folder": str(self._service.target) if operator else None,
            "items": items,
            "settings": shown,
            "settings_editable": editable,
            "revision": None if versions is None else versions.active_revision,
            "restart_required": False if versions is None else versions.restart_required,
        }

    def start(self) -> str | None:
        """Start a backup now; the reason why not, or None."""
        try:
            self._service.start_now()
        except BackupRefused as refused:
            return refused.code
        return None

    def file(self, name: str) -> Path | None:
        """The backup file of that name, only if it is one of the listed ones."""
        for info in list_packages(self._service.target):
            if info.name == name:
                return info.path
        return None

    async def write(self, base_revision: int | None, values: Mapping[str, object]) -> WriteResult:
        versions = self._versions
        if versions is None:
            return WriteResult(False, "config_unavailable")
        if "storage" in self._yaml_sections():
            return WriteResult(False, "section_owned_by_yaml")
        wanted = dict(values)
        target = wanted.get("target")
        if isinstance(target, str):
            wanted["target"] = target.strip()
            problem = self._target_problem(wanted["target"])
            if problem is not None:
                return WriteResult(False, problem)
        # the content of exactly the base the transaction checks; of `storage` only the
        # values of this page are laid over it, never what the platform runs with
        content = await self._content(base_revision)
        storage = dict(content.get("storage") or {})
        storage["backup"] = {**(storage.get("backup") or {}), **wanted}
        content["storage"] = storage
        saved = await versions.save_draft(content, base_revision, origin="ui")
        if not saved.ok:
            return self._failed(saved)
        done = await versions.activate(saved.revision, base_revision)
        if not done.ok:
            await versions.discard(saved.revision)  # no draft is left behind
            return self._failed(done)
        return WriteResult(True, None, done.revision, versions.restart_required)

    def _target_problem(self, target: str) -> str | None:
        """An empty target is the standard folder; any other must be there already."""
        if not target:
            return None
        path = Path(target)
        try:
            if path.resolve().is_relative_to(self._data_dir.resolve()):
                return "backup_target_inside_data"
            if not path.is_absolute() or not path.is_dir():
                return "backup_target_missing"
        except (OSError, ValueError):
            return "backup_target_missing"
        return None

    async def _content(self, revision: int | None) -> dict:
        if revision is None or self._versions is None:
            return {}
        found = await self._versions.get(revision)
        return {} if found is None else copy.deepcopy(dict(found[1]))

    def _failed(self, result) -> WriteResult:
        language = str(self._settings().get("language", "en"))
        issues = tuple(issue_of(item, language, self._translator) for item in result.issues)
        return WriteResult(False, result.code, None, False, result.active_revision, issues)

"""What the page "backup" of the web UI reads and writes: the state and the files of the
backup service, and its settings in the configuration versions."""

from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path

from confluxius.backup_copy import BackupCopier, CopyRefused
from confluxius.backup_keeper import BackupKeeper
from confluxius.backup_service import BackupRefused, BackupService
from confluxius.config.versions import ConfigVersions
from confluxius.config_service import WriteResult, issue_of
from confluxius.i18n import Translator
from confluxius.storage.backup_remote import (
    RemoteError,
    RemoteSettings,
    fingerprint,
    public_key,
    settings_problem,
)

log = logging.getLogger(__name__)

SETTINGS = ("enabled", "time", "keep", "target")
REMOTE = "remote"
# what a viewer sees of the copy: whether it is on, not where it goes
_REMOTE_HIDDEN = ("host", "user", "folder", "host_key")


class BackupAdmin:
    def __init__(
        self,
        service: BackupService,
        *,
        copier: BackupCopier | None = None,
        keeper: BackupKeeper,
        versions: ConfigVersions | None,
        data_dir: Path,
        settings: Callable[[], Mapping],
        yaml_sections: Callable[[], frozenset[str]],
        user_name: Callable[[int], Awaitable[str | None]],
        translator: Translator,
    ) -> None:
        self._service = service
        self._copier = copier
        self._asking = asyncio.Lock()  # one look at another server at a time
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
        editable = versions is not None and not self._in_file()
        shown, remote = await self._shown(editable)
        if not operator:
            shown["target"] = ""
        items = [
            {
                "name": info.name,
                "size": info.size,
                "created": info.created.strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            for info in reversed(self._service.packages())
        ]
        return {
            "state": status["state"],
            "running": status["running"],
            "enabled": status["enabled"],
            "last_success": status["last_success"],
            "last_error": status["last_error"],
            "next_run": self._service.next_run(),
            "same_device": self._service.same_device(),
            "target_kind": self._service.target_kind(),
            "owner": await self._owner(),
            "folder": str(self._service.target) if operator else None,
            "items": items,
            "settings": shown,
            "remote": await self._remote(remote, operator),
            "settings_editable": editable,
            "revision": None if versions is None else versions.active_revision,
            "restart_required": False if versions is None else versions.restart_required,
        }

    def _in_file(self) -> bool:
        """Whether the settings of the backup stand in confluxius.yaml."""
        return not self._yaml_sections().isdisjoint({"storage", "storage.backup"})

    async def _shown(self, editable: bool) -> tuple[dict[str, object], dict[str, object]]:
        """The settings of the page and of the copy: those of the active version where the
        page may change them, else those the platform runs with."""
        running = self._settings()["storage"]["backup"]
        shown = {key: running[key] for key in SETTINGS}
        remote = _remote_dict(running.get(REMOTE))
        versions = self._versions
        if versions is None or not editable:
            return shown, remote
        stored = (await self._content(versions.active_revision)).get("storage")
        wanted = stored.get("backup") if isinstance(stored, Mapping) else None
        if isinstance(wanted, Mapping):
            shown.update({key: wanted[key] for key in SETTINGS if key in wanted})
            if isinstance(wanted.get(REMOTE), Mapping):
                remote = _remote_dict({**remote, **wanted[REMOTE]})
        return shown, remote

    async def _owner(self) -> dict[str, str] | None:
        """Whose password opens the files."""
        key = self._keeper.current()
        if key is None:
            return None
        name = await self._user_name(key.user_id)
        return None if name is None else {"name": name, "since": key.wrapped_at}

    async def _remote(self, remote: dict[str, object], operator: bool) -> dict[str, object]:
        """The copy to another server as the page shows it."""
        copier = self._copier
        state = {"enabled": False, "running": False, "last_copy": None, "last_error": None}
        if copier is not None:
            state = copier.status()
        key = str(remote["host_key"])
        found: dict[str, object] = {
            "available": copier is not None and copier.available,
            "settings": dict(remote),
            "fingerprint": fingerprint(key) if key else None,
            "public_key": None,
            "device_folder": None,
            "active": state["enabled"],
            "running": state["running"],
            "last_copy": state["last_copy"],
            "last_error": state["last_error"],
        }
        if not operator:
            found["settings"] = {**remote, **dict.fromkeys(_REMOTE_HIDDEN, "")}
            found["fingerprint"] = None
            return found
        if copier is not None and copier.available:
            try:
                found["public_key"] = await asyncio.to_thread(public_key, self._data_dir)
            except (OSError, ValueError) as error:
                log.warning("no key for copying backups: %s", type(error).__name__)
            found["device_folder"] = copier.remote.folder(RemoteSettings.from_settings(remote))
        return found

    async def scan(self, host: str, port: int) -> tuple[dict[str, str] | None, str | None]:
        """({host_key, fingerprint}, None) or (None, problem): the key a server shows."""
        copier = self._copier
        if copier is None or not copier.available:
            return None, "backup_copy_unavailable"
        if self._asking.locked():
            return None, "backup_copy_busy"
        async with self._asking:
            try:
                key = await copier.remote.scan(host, port)
            except RemoteError as error:
                return None, error.code
            return {"host_key": key, "fingerprint": fingerprint(key)}, None

    async def test(self, values: Mapping[str, object]) -> str | None:
        """Try the copy with the settings as typed; the problem, or None."""
        copier = self._copier
        if copier is None or not copier.available:
            return "backup_copy_unavailable"
        settings = RemoteSettings.from_settings({**values, "enabled": True})
        problem = settings_problem(settings)
        if problem is not None:
            return problem[1]
        if self._asking.locked():
            return "backup_copy_busy"
        async with self._asking:
            try:
                await copier.remote.test(settings)
            except RemoteError as error:
                return error.code
        return None

    def copy_now(self) -> str | None:
        """Copy the newest backup now; the reason why not, or None."""
        if self._copier is None:
            return "backup_copy_off"
        try:
            self._copier.start_now()
        except CopyRefused as refused:
            return refused.code
        return None

    def start(self) -> str | None:
        """Start a backup now; the reason why not, or None."""
        try:
            self._service.start_now()
        except BackupRefused as refused:
            return refused.code
        return None

    def file(self, name: str) -> Path | None:
        """The backup file of that name, only if it is one of the listed ones."""
        for info in self._service.packages():
            if info.name == name:
                return info.path
        return None

    async def write(self, base_revision: int | None, values: Mapping[str, object]) -> WriteResult:
        versions = self._versions
        if versions is None:
            return WriteResult(False, "config_unavailable")
        if self._in_file():
            return WriteResult(False, "section_owned_by_yaml")
        wanted = dict(values)
        content = await self._content(base_revision)
        storage = dict(content.get("storage") or {})
        backup = dict(storage.get("backup") or {})
        remote, problem = self._checked(wanted, backup)
        if problem is not None:
            return WriteResult(False, problem)
        # the content of exactly the base the transaction checks; of `storage` only the
        # values of this page are laid over it, never what the platform runs with
        storage["backup"] = {**backup, **wanted}
        content["storage"] = storage
        current = not versions.restart_required
        saved = await versions.save_draft(content, base_revision, origin="ui")
        if not saved.ok:
            return self._failed(saved)
        done = await versions.activate(saved.revision, base_revision)
        if not done.ok:
            await versions.discard(saved.revision)  # no draft is left behind
            return self._failed(done)
        if remote is not None and self._copier is not None:
            self._copier.apply(remote)  # the copy follows at once
            if current and set(wanted) == {REMOTE}:  # nothing else waits for a restart
                versions.loaded_revision = done.revision
        return WriteResult(True, None, done.revision, versions.restart_required)

    def _checked(
        self, wanted: dict[str, object], backup: Mapping[str, object]
    ) -> tuple[RemoteSettings | None, str | None]:
        """Check and tidy the values in place: (settings of the copy if they change, problem)."""
        remote = None
        if isinstance(wanted.get(REMOTE), Mapping):
            merged = {**_remote_dict(backup.get(REMOTE)), **wanted[REMOTE]}
            remote = RemoteSettings.from_settings(merged)
            found = settings_problem(remote)
            if found is not None:
                return None, found[1]
            wanted[REMOTE] = _remote_dict(merged)
        target = wanted.get("target")
        if isinstance(target, str):
            wanted["target"] = target.strip()
            problem = self._target_problem(wanted["target"])
            if problem is not None:
                return None, problem
        return remote, None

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


def _remote_dict(raw: object) -> dict[str, object]:
    """The copy settings in the shape the configuration keeps."""
    settings = RemoteSettings.from_settings(raw)
    return {
        "enabled": settings.enabled,
        "host": settings.host,
        "port": settings.port,
        "user": settings.user,
        "folder": settings.folder,
        "host_key": settings.host_key,
    }

"""What the page "backup" of the web UI reads and writes: the state and the files of the
backup service, and its settings in the configuration versions."""

from __future__ import annotations

import asyncio
import copy
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from pathlib import Path
from secrets import token_hex

from confluxius.backup_copy import BackupCopier, CopyRefused
from confluxius.backup_keeper import BackupKeeper
from confluxius.backup_service import BackupRefused, BackupService
from confluxius.config.secret_store import SecretStore
from confluxius.config.validation import resolve_stored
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
_SECRET = "$secret"
# Its name in secrets.yaml, `_<random>` behind it: a name is never used again, or an older
# version of the configuration would find the password of another server under it.
PASSWORD_ENTRY = "backup_copy_password"
_OWN_ENTRY = re.compile(rf"{PASSWORD_ENTRY}_[0-9a-f]{{8}}(_\d+)?")


class BackupAdmin:
    def __init__(
        self,
        service: BackupService,
        *,
        copier: BackupCopier | None = None,
        keeper: BackupKeeper,
        versions: ConfigVersions | None,
        secrets: SecretStore,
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
        self._secrets = secrets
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
        shown, remote, password_set = await self._shown(editable)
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
            "remote": {
                **await self._remote(remote, operator),
                "password_set": operator and password_set,
            },
            "settings_editable": editable,
            "revision": None if versions is None else versions.active_revision,
            "restart_required": False if versions is None else versions.restart_required,
        }

    def _in_file(self) -> bool:
        """Whether the settings of the backup stand in confluxius.yaml."""
        return not self._yaml_sections().isdisjoint({"storage", "storage.backup"})

    async def _shown(self, editable: bool) -> tuple[dict[str, object], dict[str, object], bool]:
        """The settings of the page and of the copy, and whether the copy has a password: those
        of the active version where the page may change them, else those the platform runs with."""
        running = self._settings()["storage"]["backup"]
        shown = {key: running[key] for key in SETTINGS}
        remote = _remote_dict(running.get(REMOTE))
        password_set = bool(RemoteSettings.from_settings(running.get(REMOTE)).password)
        versions = self._versions
        if versions is None or not editable:
            return shown, remote, password_set
        stored = (await self._content(versions.active_revision)).get("storage")
        wanted = stored.get("backup") if isinstance(stored, Mapping) else None
        if isinstance(wanted, Mapping):
            shown.update({key: wanted[key] for key in SETTINGS if key in wanted})
            if isinstance(wanted.get(REMOTE), Mapping):
                remote = _remote_dict({**remote, **wanted[REMOTE]})
                password_set = bool((await self._filled(wanted[REMOTE])).password)
        return shown, remote, password_set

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
            found["settings"] = {**remote, **dict.fromkeys(_REMOTE_HIDDEN, ""), "auth": "key"}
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
        settings = await self._with_password({**values, "enabled": True}, await self._raw())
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

    async def _raw(self) -> object:
        """The copy as the active version holds it; None where the page may not change it."""
        if self._versions is None or self._in_file():
            return None
        return _remote_of(await self._content(self._versions.active_revision))

    async def _with_password(self, values: Mapping[str, object], raw: object) -> RemoteSettings:
        """The settings asked for with their password: the typed one, or the one stored with
        `raw` (None: the one the platform runs with), but only for the same server and user."""
        asked = RemoteSettings.from_settings(values)
        if not asked.by_password:
            return replace(asked, password="")
        if asked.password:
            return asked
        if raw is None:
            stored = RemoteSettings() if self._copier is None else self._copier.settings
        else:
            stored = await self._filled(raw)
        return replace(asked, password=stored.password if stored.login == asked.login else "")

    async def _filled(self, raw: object) -> RemoteSettings:
        """The settings a version holds, with the password from the secrets file."""
        found = await asyncio.to_thread(resolve_stored, raw, self._secrets.path)
        return RemoteSettings.from_settings(found)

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
        if base_revision != versions.active_revision:  # before a secret is written in vain
            return WriteResult(False, "stale_revision", active=versions.active_revision)
        wanted = dict(values)
        content = await self._content(base_revision)
        before = _remote_of(content)
        remote, problem = await self._checked(wanted, before)
        if problem is not None:
            return WriteResult(False, problem)
        try:
            if remote is not None and not await self._refer(wanted, remote, before):
                return WriteResult(False, "secret_store_unavailable")
            return await self._save(versions, content, base_revision, wanted, remote)
        finally:  # whatever became of it: only the entry the active version names stays
            await self._drop_unused({_entry_of(before), _entry_of(wanted.get(REMOTE))})

    async def _refer(
        self, wanted: dict[str, object], remote: RemoteSettings, before: Mapping[str, object]
    ) -> bool:
        """Name the password in the settings to save, never in clear: by the reference it has,
        or by a new entry in the secrets file. False if that cannot be written."""
        if not remote.password:
            return True
        reference = before.get("password")
        if _entry_of(before) is None or (await self._filled(before)).password != remote.password:
            try:
                name = await self._secrets.put_new(
                    f"{PASSWORD_ENTRY}_{token_hex(4)}", remote.password
                )
            except Exception as error:  # noqa: BLE001 - e.g. the file cannot be written
                log.error("cannot write a secret: %s", type(error).__name__)
                return False
            reference = {_SECRET: name}
        wanted[REMOTE] = {**wanted[REMOTE], "password": reference}
        return True

    async def _drop_unused(self, names: set[str | None]) -> None:
        """Remove those of our entries in the secrets file the active version does not name."""
        revision = None if self._versions is None else self._versions.active_revision
        used = _entry_of(_remote_of(await self._content(revision)))
        for name in names - {None, used}:
            if _OWN_ENTRY.fullmatch(name) is None:  # somebody else's
                continue
            try:
                await self._secrets.remove(name)
            except Exception as error:  # noqa: BLE001 - an entry too many does no harm
                log.warning("cannot remove an unused secret: %s", type(error).__name__)

    async def _save(
        self,
        versions: ConfigVersions,
        content: dict,
        base_revision: int | None,
        wanted: Mapping[str, object],
        remote: RemoteSettings | None,
    ) -> WriteResult:
        storage = dict(content.get("storage") or {})
        backup = dict(storage.get("backup") or {})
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

    async def _checked(
        self, wanted: dict[str, object], before: Mapping[str, object]
    ) -> tuple[RemoteSettings | None, str | None]:
        """Check and tidy the values in place: (settings of the copy if they change, problem)."""
        remote = None
        if isinstance(wanted.get(REMOTE), Mapping):
            merged = {**_remote_dict(before), **wanted[REMOTE]}
            remote = await self._with_password(merged, before)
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


def _remote_of(content: Mapping[str, object]) -> Mapping[str, object]:
    """What a version holds of the copy."""
    storage = content.get("storage")
    backup = storage.get("backup") if isinstance(storage, Mapping) else None
    remote = backup.get(REMOTE) if isinstance(backup, Mapping) else None
    return remote if isinstance(remote, Mapping) else {}


def _entry_of(raw: object) -> str | None:
    """The entry in the secrets file the copy settings of a version name."""
    reference = raw.get("password") if isinstance(raw, Mapping) else None
    name = reference.get(_SECRET) if isinstance(reference, Mapping) else None
    return name if isinstance(name, str) else None


def _remote_dict(raw: object) -> dict[str, object]:
    """The copy settings in the shape the configuration keeps, without the password."""
    settings = RemoteSettings.from_settings(raw)
    return {
        "enabled": settings.enabled,
        "host": settings.host,
        "port": settings.port,
        "user": settings.user,
        "folder": settings.folder,
        "host_key": settings.host_key,
        "auth": settings.auth,
    }

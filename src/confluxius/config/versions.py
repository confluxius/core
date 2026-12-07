"""Configuration versions: drafts, checks, revisions, activation and revert.

The rules live here; the SQL lives in confluxius.storage.config_versions. A check runs
in the event loop before the transaction; the transaction compares the active revision
again and writes only if nothing changed meanwhile, so two operations on the same base
can never overtake each other unnoticed. Activating takes effect at the next start; what
applies live is handed to the activation listeners at once.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, Protocol, TypeVar

from confluxius.config.merge import VersionDocument, version_source
from confluxius.config.validation import CORE_CROSS_CHECKS, ConfigIssue, load_config
from confluxius.core.clock import Clock
from confluxius.core.draftload import DraftLoad
from confluxius.core.loadcheck import LoadFinding
from confluxius.storage import config_versions as store
from confluxius.storage.config_backup import Backup, newest_backup, write_backup
from confluxius.storage.database import Database, transaction

log = logging.getLogger(__name__)

T = TypeVar("T")

BLOCKING = frozenset({"bus_overbooked", "interval_shorter_than_run"})
# a check runs before the revision is known; its issues are relabelled afterwards
_UNSAVED = 0
_LAST_REVISION = 2**63 - 1  # the largest number SQLite can look up


@dataclass(frozen=True)
class ActiveSource:
    document: VersionDocument | None
    source: Literal["none", "database", "backup", "lost"]
    backup: Backup | None


def active_version(data_dir: Path) -> ActiveSource:
    """The active version for the start: from config.db, or from the newest backup when
    config.db is missing, unreadable or empty (no schema or no row, e.g. truncated). A
    config.db with rows but without an active version means "none": its backups are not
    used. Never writes."""
    path = data_dir / store.CONFIG_DB
    read = store.read_active(path)
    if read.revision is not None and read.content is not None:
        try:
            return ActiveSource(
                VersionDocument(read.revision, json.loads(read.content)), "database", None
            )
        except ValueError:
            read = store.ActiveRead(None, None, None, "unreadable")
    if path.exists() and read.problem is None:
        return ActiveSource(None, "none", None)
    backup = newest_backup(data_dir)
    if backup is not None:
        return ActiveSource(
            VersionDocument(backup.revision, json.loads(backup.content)), "backup", backup
        )
    return ActiveSource(None, "lost" if read.problem == "unreadable" else "none", None)


class LoadEstimator(Protocol):
    def estimate(self, config: dict) -> DraftLoad: ...


@dataclass(frozen=True)
class VersionResult:
    ok: bool
    code: str | None
    revision: int | None
    active_revision: int | None
    issues: tuple[ConfigIssue, ...] = ()
    load: tuple[LoadFinding, ...] = ()
    load_unknown: tuple[str, ...] = ()
    restart_required: bool = False
    backup_written: bool | None = None  # None except for an activation


@dataclass(frozen=True)
class VersionInfo:
    revision: int
    base_revision: int | None
    state: str
    created_at: str
    activated_at: str | None
    origin: str
    comment: str
    has_findings: bool


@dataclass(frozen=True)
class _Check:
    issues: tuple[ConfigIssue, ...]
    load: tuple[LoadFinding, ...]
    unknown: tuple[str, ...]

    @property
    def blocked(self) -> bool:
        return any(finding.code in BLOCKING for finding in self.load)

    def findings_json(self) -> str:
        return json.dumps(
            {
                "issues": [
                    {
                        "file": i.file,
                        "path": list(i.path),
                        "line": i.line,
                        "code": i.code,
                        "params": dict(i.params),
                    }
                    for i in self.issues
                ],
                "load": [
                    {"code": f.code, "resource": f.resource, "group": f.group, "value": f.value}
                    for f in self.load
                ],
                "load_unknown": list(self.unknown),
            },
            ensure_ascii=False,
            default=str,
        )


class _Stale(Exception):
    def __init__(self, active: int | None) -> None:
        super().__init__("stale revision")
        self.active = active


async def see_through(work: Coroutine[object, object, None]) -> None:
    """Run `work` to its end even if the caller is cancelled. The caller learns of that
    only once `work` has ended, so that its clean-up sees what `work` left behind."""
    task = asyncio.ensure_future(work)
    # an error nobody is left to receive must not be reported as never retrieved
    task.add_done_callback(lambda ended: ended.cancelled() or ended.exception())
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.wait([task])
        raise


def _has_findings(findings: str) -> bool:
    """Whether the stored findings of a version name anything; unreadable ones count."""
    try:
        data = json.loads(findings)
    except ValueError:
        return True
    if not isinstance(data, dict):
        return True
    return bool(data.get("issues") or data.get("load") or data.get("load_unknown"))


def _info(version: store.StoredVersion) -> VersionInfo:
    return VersionInfo(
        version.revision,
        version.base_revision,
        version.state,
        version.created_at,
        version.activated_at,
        version.origin,
        version.comment,
        _has_findings(version.findings),
    )


class ConfigVersions:
    def __init__(
        self,
        database: Database,
        clock: Clock,
        *,
        config_file: Path,
        data_dir: Path,
        loaded_revision: int | None,
        estimator: LoadEstimator | None = None,
        keep: int = 20,
    ) -> None:
        self._db = database
        self._clock = clock
        self._config_file = config_file
        self._data_dir = data_dir
        self._estimator = estimator
        self._keep = keep
        self.loaded_revision = loaded_revision
        self.active_revision: int | None = None
        self.activated_at: str | None = None
        self.drafts = 0
        self._listeners: list[Callable[[Mapping[str, object]], None]] = []

    def add_activation_listener(self, listener: Callable[[Mapping[str, object]], None]) -> None:
        """`listener` gets the content of every version that is activated from now on, as
        soon as that is committed, whoever activated it. It must not block. If it raises,
        the activation stands."""
        self._listeners.append(listener)

    @property
    def restart_required(self) -> bool:
        return self.active_revision != self.loaded_revision

    def require_restart(self) -> None:
        """Something of the active version could not be taken over: it waits for a restart."""
        self.loaded_revision = None

    def set_estimator(self, estimator: LoadEstimator | None) -> None:
        self._estimator = estimator

    async def start(self, restore: Backup | None = None) -> None:
        """Read the active revision into memory; enter a backup into an empty store."""
        now = self._now()

        def work(conn: sqlite3.Connection) -> bool:
            empty = not conn.execute("SELECT COUNT(*) FROM config_versions").fetchone()[0]
            if empty and restore is not None:
                store.restore_active(
                    conn,
                    revision=restore.revision,
                    activated_at=restore.activated_at,
                    content=restore.content,
                    created_at=now,
                )
                return True
            return False

        if await self._db.call(transaction(work)):
            log.warning(
                "configuration version %d restored from its backup; older versions and drafts"
                " are lost (config_versions_restored)",
                restore.revision,
            )
        await self._refresh()

    # --- operations ------------------------------------------------------------------

    async def save_draft(
        self,
        content: Mapping[str, object],
        base_revision: int | None,
        *,
        origin: str,
        comment: str = "",
    ) -> VersionResult:
        text = _as_json(content)
        if text is None:
            return self._result(False, "content_not_json", None)
        active = await self._db.call(store.active_revision)
        if base_revision != active:
            return self._result(False, "stale_revision", None, active=active)
        check = self._check(json.loads(text), _UNSAVED)
        if any(issue.code == "secret_in_clear" for issue in check.issues):
            # clear text must never reach config.db, not even in a draft
            return self._result(False, "invalid", None, check=check)
        now = self._now()

        def work(conn: sqlite3.Connection) -> int:
            if store.active_revision(conn) != base_revision:
                raise _Stale(store.active_revision(conn))
            revision = store.insert_version(
                conn,
                base_revision=base_revision,
                created_at=now,
                origin=origin,
                comment=comment,
                content=text,
                findings="{}",
            )
            store.set_findings(conn, revision, _relabel(check, revision).findings_json())
            store.prune(conn, self._keep)
            return revision

        try:
            revision = await self._db.call(transaction(work))
        except _Stale as stale:
            return self._result(False, "stale_revision", None, active=stale.active)
        await self._refresh()
        return self._result(True, None, revision, check=_relabel(check, revision))

    async def activate(self, revision: int, expected_active: int | None) -> VersionResult:
        version = await self._db.call(lambda conn: store.get_version(conn, revision))
        active = await self._db.call(store.active_revision)
        if version is None:
            return self._result(False, "unknown_revision", revision, active=active)
        if version.state != "draft":
            return self._result(False, "not_a_draft", revision, active=active)
        if expected_active != active or version.base_revision != active:
            return self._result(False, "stale_revision", revision, active=active)
        content = json.loads(version.content)
        check = self._check(content, revision)
        findings = check.findings_json()
        if check.issues or check.blocked:
            code = "invalid" if check.issues else "load_not_feasible"
            await self._db.call(
                transaction(lambda conn: store.set_findings(conn, revision, findings))
            )
            return self._result(False, code, revision, check=check)
        now = self._now()

        def work(conn: sqlite3.Connection) -> None:
            current = store.active_revision(conn)
            stored = store.get_version(conn, revision)
            if (
                current != expected_active
                or stored is None
                or stored.state != "draft"
                or stored.base_revision != current
            ):
                raise _Stale(current)
            store.set_findings(conn, revision, findings)
            store.make_active(conn, revision, now)
            store.prune(conn, self._keep)

        async def commit() -> None:
            await self._db.call(transaction(work))
            # with no await in between: first what applies live, then the revision in
            # memory, so that whoever sees the new revision finds it in effect
            self._notify_activation(version.content)
            self.active_revision, self.activated_at = revision, now

        try:
            await see_through(commit())
        except _Stale as stale:
            return self._result(False, "stale_revision", revision, active=stale.active)
        await self._refresh()
        log.info(
            "configuration version %d active; releases apply at once, other changes may need"
            " a restart",
            revision,
        )
        written = True
        try:
            await asyncio.to_thread(
                write_backup, self._data_dir, Backup(revision, now, version.content)
            )
        except OSError as error:
            written = False
            log.warning(
                "backup of configuration version %d could not be written: %s"
                " (config_backup_failed)",
                revision,
                type(error).__name__,
            )
        result = self._result(True, None, revision, check=check)
        return replace(result, restart_required=self.restart_required, backup_written=written)

    async def revert(
        self, to_revision: int, expected_active: int | None, *, origin: str = "revert"
    ) -> VersionResult:
        """Activate the content of an older version again. It is taken as it was: unlike
        undoing a failed change, this does not apply core.outputs.keep_stricter, so it can
        allow again what was revoked since."""
        target = await self._db.call(lambda conn: store.get_version(conn, to_revision))
        if target is None:
            return self._result(False, "unknown_revision", to_revision)
        saved = await self.save_draft(
            json.loads(target.content),
            expected_active,
            origin=origin,
            comment=f"revert to {to_revision}",
        )
        if not saved.ok:
            return saved
        return await self.activate(saved.revision, expected_active)

    async def discard(self, revision: int) -> VersionResult:
        def work(conn: sqlite3.Connection) -> str | None:
            version = store.get_version(conn, revision)
            if version is None:
                return "unknown_revision"
            if not store.delete_draft(conn, revision):
                return "not_a_draft"
            return None

        code = await self._db.call(transaction(work))
        await self._refresh()
        return self._result(code is None, code, revision)

    # --- reading ---------------------------------------------------------------------

    async def get(self, revision: int) -> tuple[VersionInfo, dict] | None:
        """A version with its content; secret references stay {"$secret": name}."""
        if revision is not None and not 0 <= revision <= _LAST_REVISION:
            return None  # a caller may name any number
        version = await self._db.call(lambda conn: store.get_version(conn, revision))
        if version is None:
            return None
        return _info(version), json.loads(version.content)

    async def findings(self, revision: int) -> dict | None:
        """The findings of the last check of a version (issues, load, load_unknown)."""
        version = await self._db.call(lambda conn: store.get_version(conn, revision))
        return None if version is None else json.loads(version.findings or "{}")

    async def list(self) -> list[VersionInfo]:
        return [_info(v) for v in await self._db.call(store.list_versions)]

    # --- helpers ---------------------------------------------------------------------

    def _notify_activation(self, text: str) -> None:
        for listener in self._listeners:
            try:
                listener(json.loads(text))  # a copy of its own, as stored
            except Exception as error:  # noqa: BLE001 - the activation is committed
                log.error(
                    "a listener failed to take over the active configuration: %s"
                    " (activation_listener_failed)",
                    type(error).__name__,
                )

    def _check(self, content: object, revision: int) -> _Check:
        result = load_config(
            self._config_file,
            self._config_file.parent / "secrets.yaml",
            cross_checks=CORE_CROSS_CHECKS,
            version=VersionDocument(revision, content),
        )
        if not result.ok:
            return _Check(tuple(result.issues), (), ())
        load = (
            self._estimator.estimate(result.config)
            if self._estimator is not None
            else DraftLoad((), ("*",))
        )
        return _Check((), tuple(load.findings), tuple(load.unknown))

    async def _refresh(self) -> None:
        def work(conn: sqlite3.Connection) -> tuple[int | None, str | None, int]:
            revision = store.active_revision(conn)
            version = None if revision is None else store.get_version(conn, revision)
            return revision, (version.activated_at if version else None), store.count_drafts(conn)

        self.active_revision, self.activated_at, self.drafts = await self._db.call(work)

    def _result(
        self,
        ok: bool,
        code: str | None,
        revision: int | None,
        *,
        active: int | None | object = ...,
        check: _Check | None = None,
    ) -> VersionResult:
        current = self.active_revision if active is ... else active
        return VersionResult(
            ok,
            code,
            revision,
            current,  # type: ignore[arg-type]
            issues=check.issues if check else (),
            load=check.load if check else (),
            load_unknown=check.unknown if check else (),
        )

    def _now(self) -> str:
        return self._clock.utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def _as_json(content: object) -> str | None:
    """The content as JSON text, or None if JSON cannot carry it without change."""
    try:
        text = json.dumps(content, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        return None
    return text if json.loads(text) == content else None


def _relabel(check: _Check, revision: int) -> _Check:
    unsaved = version_source(_UNSAVED)
    issues = tuple(
        replace(issue, file=version_source(revision)) if issue.file == unsaved else issue
        for issue in check.issues
    )
    return replace(check, issues=issues)

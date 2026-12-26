"""The order in which the app ends its backups and saves and closes its databases."""

import pytest
from test_app import RecordingPlatform, run_app

from confluxius.app import App, Mode
from confluxius.backup_copy import BackupCopier
from confluxius.backup_service import BackupService
from confluxius.notify_system import SystemNotices
from confluxius.storage.database import Database
from confluxius.storage.history_writer import HistoryWriter
from confluxius.storage.states import StateStore
from confluxius.storage.statistics_service import StatisticsService

SIDE_FILES = [
    "confluxius-config-db",
    "confluxius-closings-db",
    "confluxius-series-db",
    "confluxius-commands-db",
]


@pytest.fixture
def steps(monkeypatch):
    """What is saved and closed, in order."""
    done = []

    def note(cls, method, name):
        original = getattr(cls, method)

        def noting(self, *args, **kwargs):
            done.append(name(self))
            return original(self, *args, **kwargs)

        monkeypatch.setattr(cls, method, noting)

    note(Database, "close", lambda database: database.thread_name)
    note(BackupCopier, "close", lambda _: "backup copy")
    note(BackupService, "close", lambda _: "backup")
    note(SystemNotices, "close", lambda _: "backup notices")
    note(StatisticsService, "drain_and_flush", lambda _: "statistics")
    note(HistoryWriter, "drain_and_flush", lambda _: "history")
    note(StateStore, "save", lambda _: "states")
    return done


def test_the_stop_saves_everything_before_the_main_database_closes(tmp_path, steps):
    async def during(_app):
        steps.clear()

    app, code, _, _ = run_app(RecordingPlatform(tmp_path), during)
    assert (code, app.mode) == (0, Mode.NORMAL)
    backups = ["backup copy", "backup", "backup notices"]
    saved = ["statistics", "history", "states", "confluxius-db"]
    assert steps == [*backups, *SIDE_FILES, *saved]


def test_plugins_that_cannot_be_prepared_close_every_database(tmp_path, steps, monkeypatch):
    def broken(self, result):
        steps.clear()
        raise ValueError("boom")

    monkeypatch.setattr(App, "_prepare_plugins", broken)
    seen = {}

    async def during(app):
        seen["steps"] = list(steps)
        names = ("database", "closings", "series", "commands", "config_versions")
        more = ("history_store", "history_writer", "history_exports", "statistics_service")
        seen["left"] = [name for name in (*names, *more) if getattr(app, name) is not None]

    app, code, _, _ = run_app(RecordingPlatform(tmp_path), during)
    assert (code, app.mode) == (0, Mode.DIAGNOSE)
    assert seen == {"steps": ["confluxius-db", *SIDE_FILES], "left": []}

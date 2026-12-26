"""The databases of the platform and what lives on them: opened at the start, saved and closed
at the stop.

`confluxius.db` holds the registry, the last states, the history and the statistics; without it
the platform cannot run (diagnose mode). Each of the others can be missing: what needs it is
unavailable then."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, tzinfo
from pathlib import Path

from confluxius.closings import ClosingService
from confluxius.commands import CommandManager, NoWritePoints
from confluxius.config.versions import ActiveSource, ConfigVersions
from confluxius.core.balance import assign
from confluxius.core.bus import EventBus
from confluxius.core.catalog import Catalog
from confluxius.core.clock import Clock
from confluxius.core.outputs import is_value
from confluxius.core.registry import Registry, RegistryError
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.core.suncalendar import SunCalendar
from confluxius.series_service import SeriesService
from confluxius.storage.closings import CLOSINGS_DB, CLOSINGS_MIGRATIONS
from confluxius.storage.closings_settings import ClosingsSettings
from confluxius.storage.commands import COMMANDS_DB, COMMANDS_MIGRATIONS
from confluxius.storage.commands_settings import CommandsSettings
from confluxius.storage.config_backup import newest_backup
from confluxius.storage.config_versions import CONFIG_DB, CONFIG_MIGRATIONS
from confluxius.storage.database import Database, OpenResult, SchemaTooNew
from confluxius.storage.history import HistoryStore
from confluxius.storage.history_cleaner import HistoryCleaner
from confluxius.storage.history_export import HistoryExports
from confluxius.storage.history_policy import PolicyResolver, subject_for
from confluxius.storage.history_settings import HistorySettings, ignored_thresholds
from confluxius.storage.history_writer import HistoryWriter
from confluxius.storage.metadata import MetadataStore
from confluxius.storage.never_recorded import NeverRecorded
from confluxius.storage.series import SERIES_DB, SERIES_MIGRATIONS
from confluxius.storage.series_settings import SeriesSettings
from confluxius.storage.states import StateStore
from confluxius.storage.statistics import StatisticsStore
from confluxius.storage.statistics_service import StatisticsService
from confluxius.storage.statistics_settings import StatisticsSettings

log = logging.getLogger(__name__)


async def open_or_warn(
    database: Database, now: datetime, name: str, consequence: str
) -> OpenResult | None:
    """Open a database the platform can do without; None, and a warning, if it does not open."""
    try:
        return await database.open(now)
    except (SchemaTooNew, sqlite3.Error, OSError) as error:
        log.warning(
            "cannot open %s %s: %s; %s", name, database.path, type(error).__name__, consequence
        )
        return None


async def close_database(
    database: Database | None, clock: Clock, deadline: float | None = None
) -> None:
    """Close a database, if there is one, by `deadline` (monotonic); a failure is only logged."""
    if database is None:
        return
    timeout = None if deadline is None else max(0.1, deadline - clock.monotonic())
    try:
        await database.close(timeout)
    except Exception as error:  # noqa: BLE001 - closing must not hide the original problem
        log.error("cannot close database: %s", type(error).__name__)


def save_or_log(what: str, save: Callable[[], object]) -> None:
    """Save something; a failure must never end the loop that saves, or block the stop."""
    try:
        save()
    except Exception as error:  # noqa: BLE001
        log.error("cannot save %s: %s", what, type(error).__name__)


class PlatformStorage:
    """Opens, saves and closes the databases and holds the services on them. A service is None
    while its database is not open or its section is switched off."""

    def __init__(
        self,
        clock: Clock,
        bus: EventBus,
        catalog: Catalog,
        data_dir: Path,
        *,
        settings: Callable[[], Mapping],
        zone: Callable[[], tzinfo | None],
        calendar: Callable[[], SunCalendar | None],
        owner: Callable[[str], str | None],
    ) -> None:
        """`settings`, `zone` and `calendar` (one of its own for each request) are asked every
        time, they can change; `owner` tells the instance a device belongs to."""
        self._clock = clock
        self._bus = bus
        self._catalog = catalog
        self._data_dir = data_dir
        self._settings = settings
        self._zone = zone
        self._calendar = calendar
        self._owner = owner
        self.registry = Registry(catalog)
        self.sources = SourceSelector(clock, bus, hold_seconds=60.0)
        self.states = StateManager(clock, bus, observer=self.sources.observe)
        self.database: Database | None = None
        self.state_store: StateStore | None = None
        self._sides: dict[str, Database] = {}  # the open databases besides the main one
        # raw history (phase 7a); all are None when it is off or without a database
        self.history_store: HistoryStore | None = None
        self.history_writer: HistoryWriter | None = None
        self.history_cleaner: HistoryCleaner | None = None
        # raw retention in days per entity uid
        self.history_keep_days: Callable[[str], int] | None = None
        # positions of export targets that send from the history
        self.history_exports: HistoryExports | None = None
        self.never_recorded: NeverRecorded | None = None
        self._exports_check_waiting = False
        # hourly statistics (phase 7b)
        self.statistics_store: StatisticsStore | None = None
        self.statistics_service: StatisticsService | None = None
        self.closings: ClosingService | None = None
        self.series: SeriesService | None = None  # versioned series (phase 9a)
        self.series_failed = False  # series.db was wanted but could not be opened
        self.commands: CommandManager | None = None  # the command core (phase 8a)
        self.config_versions: ConfigVersions | None = None  # phase 6b

    # --- open ------------------------------------------------------------------------------

    async def open(self) -> bool:
        """Open the main database, load registry and last states, then open what builds on
        them. False if the platform has to run in diagnose mode."""
        database = await self._open_main()
        if database is None:
            return False
        try:
            await self._load(database)
        except RegistryError as error:
            log.error("cannot load the registry: %s", error.code)
        except (sqlite3.Error, OSError, ValueError, TypeError) as error:
            log.error("cannot load stored data: %s", type(error).__name__)
        except BaseException:
            await close_database(database, self._clock)
            raise
        if self.database is None:
            await close_database(database, self._clock)
            return False
        self._start_history(database, self.registry)
        await self._load_history_exports()
        await self._start_statistics(database, self.registry)
        await self._open_closings()
        await self.open_series()
        await self._open_commands()
        return True

    async def _open_main(self) -> Database | None:
        database = Database(self._data_dir / "confluxius.db")
        try:
            opened = await database.open(self._clock.utc_now())
        except SchemaTooNew as error:
            log.error(
                "database schema %d is newer than this version supports (%d); "
                "starting in diagnose mode",
                error.found,
                error.supported,
            )
            return None
        except (sqlite3.Error, OSError) as error:
            log.error("cannot open database %s: %s", database.path, type(error).__name__)
            return None
        if opened.recovered_from is not None:
            log.error(
                "database was damaged and moved to %s; starting with empty history",
                opened.recovered_from,
            )
        return database

    async def _load(self, database: Database) -> None:
        """Registry, sources and last states; kept only once all of them are loaded."""
        settings = self._settings()
        store = MetadataStore(database)
        registry = Registry(self._catalog, store)
        devices, entities = await store.load()
        registry.load(devices, entities)
        sources = SourceSelector(
            self._clock, self._bus, hold_seconds=settings["state"]["source_hold_seconds"]
        )
        sources.load(registry.entities())
        states = StateManager(
            self._clock,
            self._bus,
            stale_factor=settings["state"]["stale_factor"],
            restore_grace_seconds=settings["scheduler"]["restore_grace_seconds"],
            observer=sources.observe,
        )
        state_store = StateStore(database)
        # an earlier version may have stored a state for a button
        buttons = {r.uid for r in registry.entities() if not is_value(r.description)}
        states.restore(s for s in await state_store.load() if s.entity_uid not in buttons)
        self.registry = registry
        self.sources = sources
        self.states = states
        self.database = database
        self.state_store = state_store

    def _start_history(self, database: Database, registry: Registry) -> None:
        """Build the raw history services; the group starts them with the state group."""
        settings = HistorySettings.from_settings(self._settings()["storage"]["history"])
        if not settings.enabled:
            return
        for index in ignored_thresholds(self._settings()["storage"]["history"]):
            log.warning(
                "storage.history.rules[%d]: threshold has no effect without strategy on_change",
                index,
            )
        store = HistoryStore(database)
        resolver = PolicyResolver(
            settings, lambda key: self._catalog.measurement_classes.get(key).counter
        )

        def keep_days_for(uid: str) -> int:
            subject = subject_for(registry, uid)
            return settings.raw_days if subject is None else resolver.resolve(subject).keep_days

        self.history_store = store
        self.history_keep_days = keep_days_for
        self.history_writer = HistoryWriter(
            clock=self._clock,
            bus=self._bus,
            registry=registry,
            store=store,
            resolver=resolver,
            bundle_seconds=settings.bundle_seconds,
        )
        self.history_cleaner = HistoryCleaner(
            clock=self._clock,
            store=store,
            settings=settings,
            keep_days_for=keep_days_for,
            tz=self._zone,
        )
        self.history_exports = HistoryExports(
            database,
            registry,
            self.history_writer.settle,
            owner=self._owner,
        )
        self.never_recorded = NeverRecorded(
            self.history_exports,
            registry,
            resolver,
            self._owner,
        )
        registry.add_listener(self._history_exports_changed)

    async def _load_history_exports(self) -> None:
        if self.history_exports is None:
            return
        try:
            await self.history_exports.load()
        except Exception as error:  # noqa: BLE001
            # only these targets stop, not the platform
            log.error("history export positions cannot be loaded: %s", type(error).__name__)
            self.history_exports = None

    def _history_exports_changed(self) -> None:
        """A change of the registry may change what a target gets. One check per turn of the
        loop is enough: a discovery changes many entities at once."""
        if self.history_exports is None or self._exports_check_waiting:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._check_history_exports()
            return
        self._exports_check_waiting = True
        loop.call_soon(self._check_history_exports)

    def _check_history_exports(self) -> None:
        self._exports_check_waiting = False
        if self.history_exports is None:
            return
        try:
            self.history_exports.reconcile()
        except Exception as error:  # noqa: BLE001 - a change of the registry must go on
            log.error("history export check failed: %s", type(error).__name__)

    async def _start_statistics(self, database: Database, registry: Registry) -> None:
        """Build the hourly statistics service; the group starts it with the state group."""
        settings = StatisticsSettings.from_settings(self._settings()["storage"]["statistics"])
        if not settings.enabled:
            return

        def offset_for(timestamp: int) -> int:
            zone_of = self._zone()  # asked every time: the place may change
            if zone_of is None:
                return 0
            offset = datetime.fromtimestamp(timestamp, UTC).astimezone(zone_of).utcoffset()
            return 0 if offset is None else int(offset.total_seconds())

        store = StatisticsStore(database)
        stored_counters = await store.load_counters()
        self.statistics_store = store
        self.statistics_service = StatisticsService(
            clock=self._clock,
            bus=self._bus,
            registry=registry,
            store=store,
            offset_for=offset_for,
            flush_seconds=settings.flush_seconds,
            stored_counters=stored_counters,
        )

    async def _open_side(
        self,
        key: str,
        path: Path,
        migrations: Sequence[str],
        *,
        name: str,
        synchronous: str = "NORMAL",
        throwaway: bool = False,
    ) -> Database | None:
        """Open the database of one service; a damaged file stays where it is. None, and a
        warning, if it does not open: the platform runs without the service."""
        database = Database(
            path,
            migrations=migrations,
            thread_name=f"confluxius-{key}-db",
            recover=False,
            synchronous=synchronous,
            throwaway=throwaway,
        )
        now = self._clock.utc_now()
        if await open_or_warn(database, now, name, f"{key} are unavailable") is None:
            return None
        self._sides[key] = database
        return database

    async def _open_closings(self) -> None:
        """The daily closings. They need the statistics."""
        settings = ClosingsSettings.from_settings(self._settings()["storage"]["closings"])
        if not settings.enabled:
            return
        path = self._data_dir / CLOSINGS_DB
        database = await self._open_side("closings", path, CLOSINGS_MIGRATIONS, name="closings")
        if database is None:
            return
        self.closings = ClosingService(
            database,
            self.statistics_store,  # None: the closings stay readable, nothing is written
            clock=self._clock,
            assignment=lambda: assign(self.registry.entities(), history=True),
            calendar=self._calendar,
            zone=lambda: self._zone() or UTC,
            settings=settings,
        )

    async def open_series(self, directory: Path | None = None) -> None:
        """The versioned series (prices, forecasts), in the data directory unless a probe names
        another. After a failure publishing and the API answer `series_unavailable`."""
        settings = SeriesSettings.from_settings(self._settings()["storage"]["series"])
        if not settings.enabled:
            return
        database = await self._open_side(
            "series",
            (directory or self._data_dir) / SERIES_DB,
            SERIES_MIGRATIONS,
            name="series",
            throwaway=directory is not None,
        )
        if database is None:
            self.series_failed = True
            return
        self.series = SeriesService(database, clock=self._clock, settings=settings)

    async def _open_commands(self) -> None:
        """Open the command log and recover what an earlier process left open, before anything
        can be accepted. A failure switches only the command core off. Nothing in 8a writes to
        a device."""
        settings = CommandsSettings.from_settings(self._settings()["control"])
        if not settings.enabled:
            return
        path = self._data_dir / COMMANDS_DB
        database = await self._open_side(
            "commands", path, COMMANDS_MIGRATIONS, name="command log", synchronous="FULL"
        )
        manager = CommandManager(
            database=database, clock=self._clock, settings=settings, targets=NoWritePoints()
        )
        if database is not None:
            recovered = await manager.start()
            if recovered["failed"] or recovered["unknown"]:
                log.warning(
                    "commands left open by the last run: %d never sent, %d of unknown outcome",
                    recovered["failed"],
                    recovered["unknown"],
                )
        self.commands = manager

    async def open_versions(
        self,
        source: ActiveSource | None,
        *,
        config_file: Path,
        loaded_revision: int | None,
        listeners: Iterable[Callable[[Mapping[str, object]], None]],
    ) -> None:
        """Open config.db and the version store. A failure leaves the platform running with
        the configuration as loaded: the versions are then unavailable, not a reason to
        diagnose. `source` tells where that configuration came from."""
        path = self._data_dir / CONFIG_DB
        database = Database(path, migrations=CONFIG_MIGRATIONS, thread_name="confluxius-config-db")
        opened = await open_or_warn(
            database, self._clock.utc_now(), "configuration versions", "versions are unavailable"
        )
        if opened is None:
            return
        restore = source.backup if source is not None and source.source == "backup" else None
        if opened.recovered_from is not None:
            log.error("config.db was damaged and moved to %s", opened.recovered_from)
            if restore is None:
                restore = await asyncio.to_thread(newest_backup, self._data_dir)
                if restore is None and (source is None or source.source != "lost"):
                    log.error(
                        "configuration versions are unreadable and there is no backup;"
                        " the running configuration stays as loaded (config_versions_lost)"
                    )
        versions = ConfigVersions(
            database,
            self._clock,
            config_file=config_file,
            data_dir=self._data_dir,
            loaded_revision=loaded_revision,
        )
        for listener in listeners:
            versions.add_activation_listener(listener)
        try:
            await versions.start(restore=restore)
        except (sqlite3.Error, OSError, ValueError) as error:
            log.warning(
                "cannot read configuration versions: %s; versions are unavailable",
                type(error).__name__,
            )
            await close_database(database, self._clock)
            return
        except BaseException:
            await close_database(database, self._clock)
            raise
        self._sides["config"] = database
        self.config_versions = versions

    # --- save ------------------------------------------------------------------------------

    async def save_states_periodically(self) -> None:
        interval = self._settings()["storage"]["state_save_minutes"] * 60
        while True:
            await self._clock.sleep(interval)
            self._save_states()

    def _save_states(self) -> None:
        store = self.state_store
        if store is not None:
            save_or_log("states", lambda: store.save(self.states.all()))

    # --- close -----------------------------------------------------------------------------

    async def close(self, deadline: float) -> None:
        """Close the services, save what is in memory, close the main database last."""
        await self._close_services(deadline)
        if self.database is None:
            return
        if self.statistics_service is not None:
            save_or_log("the statistics", self.statistics_service.drain_and_flush)
        if self.history_writer is not None:
            save_or_log("the history", self.history_writer.drain_and_flush)
        self._save_states()
        await close_database(self.database, self._clock, deadline)

    async def close_versions(self, deadline: float | None = None) -> None:
        self.config_versions = None
        await self._close_side("config", deadline)

    async def close_series(self, deadline: float | None = None) -> None:
        self.series = None
        await self._close_side("series", deadline)

    async def close_main(self) -> None:
        """Close the main database without saving; `discard` ends the rest."""
        await close_database(self.database, self._clock)

    async def discard(self) -> None:
        """Drop everything on the way to diagnose mode; what was not saved is lost."""
        await self._close_services()
        self.database = self.state_store = None
        if self.history_writer is not None:
            self.history_writer.discard()
        self.history_store = self.history_writer = self.history_cleaner = None
        self.history_keep_days = None
        self.history_exports = None
        if self.statistics_service is not None:
            self.statistics_service.discard()
        self.statistics_store = self.statistics_service = None

    async def _close_services(self, deadline: float | None = None) -> None:
        self.closings = None
        await self._close_side("closings", deadline)
        await self.close_series(deadline)
        manager, self.commands = self.commands, None
        if manager is not None:
            await manager.stop()
        await self._close_side("commands", deadline)

    async def _close_side(self, key: str, deadline: float | None) -> None:
        await close_database(self._sides.pop(key, None), self._clock, deadline)

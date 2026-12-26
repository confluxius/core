"""The status API of the platform: where it listens, its certificate, the login and the server.
What the API offers is put together by the app, which knows all the services."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING

from confluxius.auth import SETUP_CODE_FILE, AuthService
from confluxius.auth_settings import AuthSettings
from confluxius.core.bus import EventBus
from confluxius.core.clock import Clock
from confluxius.core.supervisor import SupervisedGroup
from confluxius.platform import PlatformServices
from confluxius.platform_backup import PlatformBackup
from confluxius.platform_storage import close_database, open_or_warn
from confluxius.storage.auth import AUTH_DB, AUTH_MIGRATIONS
from confluxius.storage.database import Database

if TYPE_CHECKING:
    from confluxius.web.server import ASGIApp, WebServer

log = logging.getLogger(__name__)

# What the start of the status API needs beyond the app itself. The last three are loaded by
# uvicorn and cryptography themselves, at their first use.
WEB_MODULES = (
    "confluxius.setup_service",
    "confluxius.submission_service",
    "confluxius.system_metrics",
    "confluxius.system_tools",
    "confluxius.web.api",
    "confluxius.web.server",
    "confluxius.web.tls",
    "cryptography.hazmat.backends.openssl.backend",
    "uvicorn.lifespan.off",
    "uvicorn.protocols.http.h11_impl",
)

WEB_STOP_SHARE = 0.1  # share of the stop window for the web group ...
WEB_STOP_MIN = 0.5  # ... at least this many seconds (uvicorn needs about 0.3 s to shut down) ...
WEB_STOP_MAX = 2.0  # ... at most this many seconds, and never more than half the window


def web_stop_budget(window: float) -> float:
    """Seconds the web group gets to shut down: 10 % of the window, 0.5-2 s, at most half of it."""
    return min(WEB_STOP_MAX, max(WEB_STOP_MIN, WEB_STOP_SHARE * window), 0.5 * window)


@dataclass(frozen=True, slots=True)
class Listening:
    """Where and how the status API listens."""

    host: str
    network: bool  # reachable from the network, not only from this machine
    setup_mode: bool  # on the network without a user: only the first setup is served
    tls: tuple[Path, Path] | None  # the files of certificate and key; None: plain HTTP
    tls_fallback: bool  # HTTPS was wanted but there is no usable certificate


class PlatformWeb:
    """Opens the login, starts the server and stops both. The web stack is imported only for a
    status API that is switched on (`preload`)."""

    def __init__(
        self,
        platform: PlatformServices,
        clock: Clock,
        bus: EventBus,
        config_file: Path,
        settings: Callable[[], Mapping],
        *,
        wanted: bool,
    ) -> None:
        self._data_dir = platform.data_dir
        self._clock = clock
        self._bus = bus
        self._config_dir = config_file.parent
        self._settings = settings
        self._wanted = wanted  # False for a probe: it never serves anything
        self.server: WebServer | None = None
        self._group: SupervisedGroup | None = None
        self.auth: AuthService | None = None  # opened only when the status API runs
        self._auth_db: Database | None = None
        self.binding: dict[str, bool] = {
            "network_binding": False,
            "binding_fallback": False,
            "setup_mode": False,
            "tls": False,
            "tls_fallback": False,
        }
        # the certificate of the status API: whether HTTPS is on, where it stands and what it is
        self.tls: dict[str, object] = {
            "enabled": False,
            "generated": False,
            "fingerprint": None,
            "fallback": False,
        }

    @property
    def _enabled(self) -> bool:
        return self._wanted and self._settings()["web"]["enabled"]

    @property
    def _stop_budget(self) -> float:
        return web_stop_budget(self._settings()["lifecycle"]["stop_timeout_seconds"])

    def preload(self) -> None:
        """Load the programs of the status API before devices and brokers are connected. Loading
        holds up the event loop, on a Raspberry Pi 2 for more than a second: then nobody would
        answer them. Never raises: `start` says what cannot be loaded."""
        if not self._enabled:
            return
        for name in WEB_MODULES:
            try:
                import_module(name)
            except Exception as error:  # noqa: BLE001 - the status API must not stop the platform
                log.debug("cannot load %s yet: %s", name, type(error).__name__)

    # --- login ------------------------------------------------------------------------------

    async def open_auth(self, backup: PlatformBackup | None, *, log_code: bool) -> None:
        """Open auth.db for the login of the status API. A failure leaves the API open on
        loopback only (a network host falls back to 127.0.0.1); the file stays where it is."""
        if not self._enabled:
            return
        section = self._settings()["web"]
        settings = AuthSettings.from_settings(self._settings()["auth"], section)
        database: Database | None = Database(
            self._data_dir / AUTH_DB,
            migrations=AUTH_MIGRATIONS,
            thread_name="confluxius-auth-db",
            recover=False,
            synchronous="FULL",
        )
        now = self._clock.utc_now()
        if await open_or_warn(database, now, "auth", "login is unavailable") is None:
            database = None
        self._auth_db = database
        self.auth = AuthService(
            database,
            self._clock,
            session_hours=settings.session_hours,
            data_dir=self._data_dir,
            log_code=log_code,
            web_port=int(section["port"]),
        )
        if backup is not None:
            self.auth.password_seen = backup.keeper.password_seen
            self.auth.key_renewed = backup.service.key_renewed
        await self.auth.start()

    async def close_auth(self, deadline: float | None) -> None:
        database, self._auth_db = self._auth_db, None
        await close_database(database, self._clock, deadline)

    # --- server -----------------------------------------------------------------------------

    def start(self, make_app: Callable[[Listening], ASGIApp]) -> SupervisedGroup | None:
        """Start the server with the application `make_app` builds for the place it listens at,
        as group "web" (both modes). None if it is switched off or cannot be set up: the status
        API must not stop the platform."""
        if not self._enabled:
            return None
        try:
            from confluxius.web.server import WebServer

            listening = self._listen()
            self._note_binding(listening)
            self.server = WebServer(
                make_app(listening),
                host=listening.host,
                port=self._settings()["web"]["port"],
                graceful_seconds=0.8 * self._stop_budget,  # uvicorn gives up before we cancel
                tls=listening.tls,
            )
        except Exception as error:  # noqa: BLE001 - see above
            log.error("cannot set up the status API: %s", type(error).__name__)
            return None
        self._group = SupervisedGroup("web", self._bus)
        self._group.start(self.server.run)
        return self._group

    async def stop(self) -> None:
        """Ask the server to exit and give it its share of the stop window; cancel it only after
        that."""
        group, budget = self._group, self._stop_budget
        if group is None or self.server is None:
            return
        self.server.request_exit()
        waiter = asyncio.ensure_future(group.wait())
        try:
            done, _ = await asyncio.wait({waiter}, timeout=budget)
            if not done:
                log.error("web server did not stop within %.1f s", budget)
                await group.stop(0.1)
        except Exception as error:  # noqa: BLE001 - a failing web stop must not block the rest
            log.error("cannot stop group web: %s", type(error).__name__)
        finally:
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)

    def _listen(self) -> Listening:
        """The address the configuration, the users and the certificate allow."""
        from confluxius.web.access import effective_bind, present_host

        section = self._settings()["web"]
        has_users = self.auth is not None and self.auth.enforcing
        configured = section["host"]
        listen = present_host(configured)
        if listen != configured:
            log.warning(
                "web_host_absent: %s is not an address of this machine (a backup of another"
                " device, or the network is not up yet); listening on all addresses",
                configured,
            )
        host, network = effective_bind(
            listen,
            has_users=has_users,
            # without a login that works there is nothing to set up: loopback only
            setup_from_network=section["setup_from_network"]
            and self.auth is not None
            and self.auth.available,
        )
        pair, tls_fallback = self._certificate(section, network)
        if tls_fallback and network:  # never plain HTTP on the network
            return Listening("127.0.0.1", False, False, pair, tls_fallback)
        return Listening(host, network, network and not has_users, pair, tls_fallback)

    def _certificate(
        self, section: Mapping, network: bool
    ) -> tuple[tuple[Path, Path] | None, bool]:
        """(the certificate and key files the status API speaks HTTPS with, or None; whether
        the certificate was wanted but cannot be had). HTTPS is on while the API listens on the
        network or has a certificate of its own, unless `web.tls` is off. A certificate of
        its own is only read; the made one lives in `<config>/tls/`."""
        from confluxius.web import tls as certificates

        self.tls = {"enabled": False, "generated": False, "fingerprint": None, "fallback": False}
        own = bool(section["tls_cert"]) and bool(section["tls_key"])
        if not section["tls"] or not (network or own):
            return None, False
        base = self._config_dir
        now = self._clock.utc_now()
        try:
            if own:
                found = certificates.load_certificate(
                    base / section["tls_cert"], base / section["tls_key"], now
                )
            else:
                found = certificates.ensure_certificate(
                    base / "tls", certificates.local_names(section["allowed_hosts"]), now
                )
        except (certificates.TlsError, OSError) as error:
            code = error.code if isinstance(error, certificates.TlsError) else type(error).__name__
            log.warning(
                "tls_unavailable: %s; the status API listens on 127.0.0.1 without TLS", code
            )
            self.tls["fallback"] = True
            return None, True
        self.tls = {
            "enabled": True,
            "generated": found.generated,
            "fingerprint": found.fingerprint,
            "fallback": False,
        }
        if found.generated:
            log.info(
                "tls_certificate_created: a self-signed certificate for %s", ", ".join(found.names)
            )
        log.info("tls_certificate: sha256=%s", found.fingerprint)
        return (found.cert, found.key), False

    def _note_binding(self, listening: Listening) -> None:
        """Keep the binding for the status and say in the log what it means."""
        configured, host = self._settings()["web"]["host"], listening.host
        self.binding = {
            "network_binding": listening.network,
            "binding_fallback": host != configured,
            "setup_mode": listening.setup_mode,
            "tls": listening.tls is not None,
            "tls_fallback": listening.tls_fallback,
        }
        if listening.setup_mode:
            log.warning(
                "web_setup_from_network: the status API listens on %s and serves only the first"
                " setup (one-time code in %s) until the first user exists",
                host,
                self._data_dir / SETUP_CODE_FILE,
            )
        elif listening.network:
            log.warning(
                "web_network_binding: the status API listens on %s with login%s; use this only in a"
                " trusted home network, never open the port to the internet",
                host,
                " and a self-signed certificate" if listening.tls else " (no TLS)",
            )
        elif host != configured and not listening.tls_fallback:
            log.warning(
                "auth_required_for_network: web.host %s needs a user; listening on %s only"
                " (one-time setup code in %s)",
                configured,
                host,
                self._data_dir / SETUP_CODE_FILE,
            )
        elif (
            self.auth is not None
            and self.auth.available
            and not self.auth.enforcing
            and self._settings()["control"]["active"]
        ):
            log.warning("auth_not_set_up: control.active is on but no user exists; no command")

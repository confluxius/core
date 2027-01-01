"""Starlette application: read-only status endpoints, coded errors, loopback Host check."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from confluxius.core.balance import SPANS
from confluxius.core.diagnostics import is_local_host
from confluxius.core.registry import EntityRecord
from confluxius.core.statistics import PERIODS, TooManyRows
from confluxius.i18n import Translator
from confluxius.web.access import AccessMiddleware, AuthGate, SetupOnlyMiddleware
from confluxius.web.auth_routes import build_auth_routes
from confluxius.web.automation_routes import AutomationsApi, build_automation_routes
from confluxius.web.backup_routes import BackupApi, build_backup_routes
from confluxius.web.battery_group_routes import BatteryGroupsApi, build_battery_group_routes
from confluxius.web.calendar_routes import CalendarApi, build_calendar_routes
from confluxius.web.command_routes import CommandApi, build_command_routes
from confluxius.web.config_routes import ConfigApi, build_config_routes
from confluxius.web.control_routes import (
    OutputsApi,
    SwitchApi,
    SwitchState,
    build_control_routes,
)
from confluxius.web.export_routes import build_export_routes
from confluxius.web.limits import AttemptMiddleware, BodyLimitMiddleware
from confluxius.web.notification_routes import NotificationsApi, build_notification_routes
from confluxius.web.provider import StatusProvider
from confluxius.web.resolution import (
    PERIOD_SECONDS,
    RESOLUTIONS,
    NoLevel,
    choose_level,
    is_numeric,
)
from confluxius.web.restore_routes import RestoreApi, build_restore_routes
from confluxius.web.serialize import (
    assignment_json,
    balance_json,
    balance_now_json,
    closing_json,
    closings_csv,
    device_json,
    diagnostics_json,
    energy_view_json,
    entity_json,
    error_body,
    health_json,
    history_json,
    integration_json,
    plugin_json,
    state_json,
    statistics_json,
)
from confluxius.web.series_routes import SeriesApi, build_series_routes
from confluxius.web.setup_routes import (
    EditorApi,
    IntegrationApi,
    SetupApi,
    build_editor_routes,
    build_integration_routes,
    build_setup_routes,
)
from confluxius.web.storage_routes import StoragesApi, build_storage_routes
from confluxius.web.stream import SlotStreamingResponse, StreamLimiter, event_stream
from confluxius.web.submission_routes import SubmissionApi, build_submission_routes
from confluxius.web.system_routes import (
    GeocodeApi,
    MetricsApi,
    SystemTools,
    UpdateApi,
    build_system_routes,
)
from confluxius.web.ui_routes import DEFAULT_DIST, StaticUi, build_ui_start_route

log = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
# what `GET /health` shows without a login of the access block
PUBLIC_AUTH_FIELDS = ("available", "setup_pending", "network_binding")

MAX_PERIODS = 10_000
FIRST_ENERGY_DAY = date(2000, 1, 1)  # nothing was measured before
# how far back a request without `from` reaches; a year reaches back to the start
DEFAULT_SPAN = {
    "hour": timedelta(hours=48),
    "day": timedelta(days=31),
    "month": timedelta(days=366),
}
# the balance walks every hour, so a year without `from` reaches back five years only
BALANCE_SPAN = {**DEFAULT_SPAN, "year": timedelta(days=5 * 366)}

CLOSINGS_DEFAULT_DAYS = 30
DAY_FORMAT = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
CLOSINGS_MAX_DAYS = 3660

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


class InvalidParameter(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def host_name(header: str) -> str | None:
    """The host of a Host header without its port (brackets of an IPv6 address removed), or
    None for a malformed header."""
    host = header.strip()
    if host.startswith("["):
        end = host.find("]")
        if end == -1:
            return None
        rest = host[end + 1 :]
        host = host[1:end]
        if rest and not (rest.startswith(":") and _is_port(rest[1:])):
            return None
    elif host.count(":") == 1:
        host, port = host.split(":", 1)
        if not _is_port(port):
            return None
    elif ":" in host:
        return None  # an IPv6 address needs brackets in a Host header
    return host


def host_allowed(header: str) -> bool:
    """True for `localhost` and loopback IP addresses, with or without a port."""
    host = host_name(header)
    return host is not None and is_local_host(host)


def network_host_allowed(header: str, allowed: Sequence[str]) -> bool:
    """On a network binding: any well-formed Host header, or one named in `allowed`."""
    host = host_name(header)
    if host is None:
        return False
    return not allowed or host.lower() in allowed


def _is_port(text: str) -> bool:
    return text.isascii() and text.isdigit() and len(text) <= 5


#: The language the page asked for (header `X-UI-Language`), for the texts of the catalogs.
UI_LANGUAGE: ContextVar[str | None] = ContextVar("ui_language", default=None)
UI_LANGUAGES = ("de", "en")


class UiLanguageMiddleware:
    """Pure ASGI: remembers the language of the page for the length of one request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        value = dict(scope.get("headers", [])).get(b"x-ui-language", b"").decode("latin-1")
        token = UI_LANGUAGE.set(value if value in UI_LANGUAGES else None)
        try:
            await self.app(scope, receive, send)
        finally:
            UI_LANGUAGE.reset(token)


def _json(data: object, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status)


class GuardMiddleware:
    """Pure ASGI: rejects foreign Host headers and turns any escaping exception into a 500.

    Sits inside Starlette's ServerErrorMiddleware, which would re-raise after answering;
    this class answers (or just ends the response) and never re-raises.
    """

    def __init__(
        self,
        app: ASGIApp,
        translator: Translator,
        network_bind: bool = False,
        allowed_hosts: Sequence[str] = (),
    ) -> None:
        self.app = app
        self.translator = translator
        self.network_bind = network_bind
        self.allowed_hosts = tuple(host.lower() for host in allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        host = headers.get(b"host", b"").decode("latin-1")
        if self.network_bind:
            accepted = network_host_allowed(host, self.allowed_hosts)
        else:
            accepted = host_allowed(host)
        if not accepted:
            await self._respond_quietly(scope, receive, send, 400, "host_not_allowed")
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        # last line of defence, never re-raised
        except Exception as error:  # noqa: BLE001
            log.error("api request failed: %s %s", type(error).__name__, scope.get("path"))
            if not started:
                await self._respond_quietly(scope, receive, send, 500, "internal_error")

    async def _respond_quietly(
        self, scope: Scope, receive: Receive, send: Send, status: int, code: str
    ) -> None:
        # The client may already be gone; answering must never raise out of the middleware.
        try:
            response = _json(error_body(code, self.translator), status)
            await response(scope, receive, send)
        except Exception:  # noqa: BLE001, S110
            pass


def query_int(request: Request, name: str, *, default: int, minimum: int, maximum: int) -> int:
    raw = request.query_params.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise InvalidParameter(name) from None
    if not minimum <= value <= maximum:
        raise InvalidParameter(name)
    return value


def query_time(request: Request, name: str, *, default: datetime) -> datetime:
    raw = request.query_params.get(name)
    if raw is None:
        return default
    try:  # a `+` in a query string arrives as a space
        value = datetime.fromisoformat(raw.replace(" ", "+"))
    except ValueError:
        raise InvalidParameter(name) from None
    if value.utcoffset() is None:
        raise InvalidParameter(name)
    return value.astimezone(UTC)


def query_choice(request: Request, name: str, *, default: str, choices: Sequence[str]) -> str:
    raw = request.query_params.get(name)
    if raw is None:
        return default
    if raw not in choices:
        raise InvalidParameter(name)
    return raw


def parse_day(raw: str, name: str) -> date:
    """A day as YYYY-MM-DD, nothing else."""
    try:
        if not DAY_FORMAT.fullmatch(raw):
            raise ValueError(raw)
        return date.fromisoformat(raw)
    except ValueError:
        raise InvalidParameter(name) from None


def query_day(request: Request, name: str, *, default: date) -> date:
    raw = request.query_params.get(name)
    return default if raw is None else parse_day(raw, name)


class _StatusApi:
    """The read handlers of the status API; `create_app` only wires them to their routes."""

    def __init__(
        self,
        provider: StatusProvider,
        translator: Translator,
        *,
        auth: AuthGate | None,
        limiter: StreamLimiter,
        static_ui: StaticUi,
        integration_api: IntegrationApi | None,
        language: Callable[[], str],
    ) -> None:
        self.provider = provider
        self.translator = translator
        self.auth = auth
        self.limiter = limiter
        self.static_ui = static_ui
        self.integration_api = integration_api
        self.language = language

    @staticmethod
    def items(values: list[dict[str, object]]) -> JSONResponse:
        return _json({"items": values})

    def error(self, code: str, status: int, /, **params: object) -> JSONResponse:
        return _json(error_body(code, self.translator, **params), status)

    async def health(self, request: Request) -> JSONResponse:
        body = health_json(self.provider.health(), self.translator)
        auth = self.auth
        if (
            auth is not None
            and auth.enforcing
            and getattr(request.state, "principal", None) is None
        ):
            # without a login only the state and the access block are shown
            shown = body["auth"]
            if isinstance(shown, dict):
                shown = {k: v for k, v in shown.items() if k in PUBLIC_AUTH_FIELDS}
            body = {"status": body["status"], "auth": shown}
        return _json(body)

    def _shown(self, record) -> dict[str, object]:
        provider = self.provider
        own = provider.entities(record.uid)
        orphaned = record.removed or (bool(own) and all(e.orphaned for e in own))
        return device_json(
            record,
            provider.device_instance(record.uid),
            orphaned,
            provider.device_display(record.uid),
        )

    async def devices(self, request: Request) -> JSONResponse:
        provider = self.provider
        shown = [self._shown(record) for record in provider.devices()]
        return _json({"items": shown, "group_order": provider.device_order()})

    async def device(self, request: Request) -> JSONResponse:
        uid = request.path_params["uid"]
        record = self.provider.device(uid)
        if record is None:
            return self.error("unknown_device", 404, uid=uid)
        return _json(self._shown(record))

    async def remove_device(self, request: Request) -> JSONResponse:
        """Only a device without a setup: any other goes with its setup."""
        uid = request.path_params["uid"]
        if self.provider.device(uid) is None:
            return self.error("unknown_device", 404, uid=uid)
        instance = self.provider.device_instance(uid)
        if instance is not None:
            return self.error("device_has_setup", 409, uid=uid, instance=instance)
        self.provider.remove_device(uid)
        return _json({"ok": True})

    async def diagnostics(self, request: Request) -> JSONResponse:
        uid = request.path_params["uid"]
        groups = self.provider.diagnostics(uid)
        if groups is None:
            return self.error("unknown_device", 404, uid=uid)
        return self.items([diagnostics_json(group) for group in groups])

    async def raw_values(self, request: Request) -> JSONResponse:
        uid = request.path_params["uid"]
        found = self.provider.raw_values(uid)
        if found is None:
            return self.error("unknown_device", 404, uid=uid)
        return JSONResponse(found)

    def _plugin_of(self, record: EntityRecord) -> str:
        device = self.provider.device(record.device_uid)
        return device.integration if device is not None else ""

    def _entity_json(self, record: EntityRecord) -> dict[str, object]:
        return entity_json(
            record,
            self.translator,
            self._plugin_of(record),
            self.provider.role_source(record),
            self.language(),
        )

    async def entities(self, request: Request) -> JSONResponse:
        records = self.provider.entities(request.query_params.get("device"))
        return self.items([self._entity_json(record) for record in records])

    async def entity(self, request: Request) -> JSONResponse:
        entity_id = request.path_params["entity_id"]
        record = self.provider.entity(entity_id)
        if record is None:
            return self.error("unknown_entity", 404, entity_id=entity_id)
        return _json(self._entity_json(record))

    async def set_entity_name(self, request: Request) -> JSONResponse:
        entity_id = request.path_params["entity_id"]
        try:
            body = await request.json()
        except (ValueError, RecursionError):
            body = None
        name = _entity_name(body)
        if name is False:
            return self.error("invalid_parameter", 422, name="name")
        record = self.provider.set_entity_name(entity_id, name)
        if record is None:
            return self.error("unknown_entity", 404, entity_id=entity_id)
        return _json(self._entity_json(record))

    async def states(self, request: Request) -> JSONResponse:
        result = []
        for state in self.provider.states():
            record = self.provider.entity_by_uid(state.entity_uid)
            result.append(state_json(state, None if record is None else record.entity_id))
        return self.items(result)

    async def state(self, request: Request) -> JSONResponse:
        entity_id = request.path_params["entity_id"]
        record = self.provider.entity(entity_id)
        if record is None:
            return self.error("unknown_entity", 404, entity_id=entity_id)
        current = self.provider.state(record.uid)
        if current is None:
            return _json({"entity_id": entity_id, "state": None})
        return _json(state_json(current, entity_id))

    async def _read_statistics(
        self, record: EntityRecord, start: datetime, end: datetime, period: str
    ) -> dict[str, object] | JSONResponse:
        """The periods of an entity as JSON body, or an error response; checks the limits."""
        if start >= end or (end - start).total_seconds() / PERIOD_SECONDS[period] > MAX_PERIODS:
            raise InvalidParameter("from")
        try:
            result = await self.provider.statistics(record.uid, start, end, period)
        except TooManyRows:  # more hourly rows than one request may read
            raise InvalidParameter("from") from None
        if result is None:
            return self.error("statistics_unavailable", 503)
        return statistics_json(record.entity_id, period, start, end, result)

    def _history_unavailable(self, resolution: str) -> JSONResponse | None:
        """The refusal when the store behind the chosen resolution is missing."""
        statistics_ready = self.provider.statistics_available()
        if resolution in PERIODS and not statistics_ready:
            return self.error("statistics_unavailable", 503)
        if not self.provider.history_available() and (resolution == "raw" or not statistics_ready):
            return self.error("history_unavailable", 503)
        return None

    def _auto_level(
        self, record: EntityRecord, start: datetime, end: datetime, now: datetime, max_points: int
    ) -> str | JSONResponse:
        """The level `auto` picks, or the error response when none fits."""
        history_ready = self.provider.history_available()
        try:
            return choose_level(
                start=start,
                end=end,
                now=now,
                max_points=max_points,
                numeric=is_numeric(record),
                raw_keep_days=self.provider.raw_keep_days(record.uid) if history_ready else None,
                statistics=self.provider.statistics_available(),
            )
        except NoLevel as no_level:
            if no_level.code == "invalid_from":
                raise InvalidParameter("from") from None
            return self.error(no_level.code, 503)

    async def history(self, request: Request) -> JSONResponse:
        resolution = query_choice(request, "resolution", default="auto", choices=RESOLUTIONS)
        refusal = self._history_unavailable(resolution)
        if refusal is not None:
            return refusal
        entity_id = request.path_params["entity_id"]
        record = self.provider.entity(entity_id)
        if record is None:
            return self.error("unknown_entity", 404, entity_id=entity_id)
        now = datetime.now(UTC)
        end = query_time(request, "to", default=now)
        start = query_time(request, "from", default=end - timedelta(hours=24))
        if start >= end:
            raise InvalidParameter("from")
        max_points = query_int(request, "max_points", default=1000, minimum=3, maximum=5000)
        level = resolution
        if resolution == "auto":
            level = self._auto_level(record, start, end, now, max_points)
            if isinstance(level, JSONResponse):
                return level
        if level != "raw":
            body = await self._read_statistics(record, start, end, level)
            if isinstance(body, JSONResponse):
                return body
            body["level"] = level
            return _json(body)
        result = await self.provider.history(record.uid, start, end, max_points)
        if result is None:
            return self.error("history_unavailable", 503)
        return _json(history_json(entity_id, start, end, result))

    async def statistics(self, request: Request) -> JSONResponse:
        if not self.provider.statistics_available():
            return self.error("statistics_unavailable", 503)
        entity_id = request.path_params["entity_id"]
        record = self.provider.entity(entity_id)
        if record is None:
            return self.error("unknown_entity", 404, entity_id=entity_id)
        period = query_choice(request, "period", default="day", choices=PERIODS)
        end = query_time(request, "to", default=datetime.now(UTC))
        span = DEFAULT_SPAN.get(period)
        start = query_time(
            request, "from", default=datetime.fromtimestamp(0, UTC) if span is None else end - span
        )
        body = await self._read_statistics(record, start, end, period)
        return body if isinstance(body, JSONResponse) else _json(body)

    @staticmethod
    def _balance_window(request: Request) -> tuple[datetime, datetime, str]:
        period = query_choice(request, "period", default="day", choices=PERIODS)
        end = query_time(request, "to", default=datetime.now(UTC))
        start = query_time(request, "from", default=end - BALANCE_SPAN[period])
        if start >= end or (end - start).total_seconds() / PERIOD_SECONDS[period] > MAX_PERIODS:
            raise InvalidParameter("from")
        return start, end, period

    async def balance(self, request: Request) -> JSONResponse:
        if not self.provider.statistics_available():
            return self.error("statistics_unavailable", 503)
        start, end, period = self._balance_window(request)
        try:
            result = await self.provider.balance(start, end, period)
        except TooManyRows:  # more hours than one request may walk
            raise InvalidParameter("from") from None
        if result is None:
            return self.error("statistics_unavailable", 503)
        return _json(balance_json(period, start, end, result))

    async def energy_view(self, request: Request) -> JSONResponse:
        if not self.provider.statistics_available():
            return self.error("statistics_unavailable", 503)
        span = query_choice(request, "span", default="day", choices=tuple(SPANS))
        today = self.provider.local_today()
        day = query_day(request, "date", default=today)
        if not FIRST_ENERGY_DAY <= day <= today:
            raise InvalidParameter("date")
        view = await self.provider.energy_view(span, day)
        if view is None:
            return self.error("statistics_unavailable", 503)
        return _json(energy_view_json(view, today))

    async def balance_now(self, request: Request) -> JSONResponse:
        if not self.provider.statistics_available():
            return self.error("statistics_unavailable", 503)
        return _json(balance_now_json(self.provider.balance_now()))

    async def balance_assignment(self, request: Request) -> JSONResponse:
        if not self.provider.statistics_available():
            return self.error("statistics_unavailable", 503)
        return _json(assignment_json(self.provider.balance_assignment()))

    def _closings_reply(self, request: Request, rows: list, newest: dict[str, int]) -> Response:
        """The rows as the chosen format; `newest` maps each day to its newest version."""
        if request.query_params.get("format", "json") == "csv":
            return Response(
                closings_csv(rows),
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": 'attachment; filename="closings.csv"'},
            )
        return self.items([closing_json(r, latest=r.version == newest.get(r.day)) for r in rows])

    async def closings(self, request: Request) -> Response:
        provider = self.provider
        if not provider.closings_available():
            return self.error("closings_unavailable", 503)
        query_choice(request, "format", default="json", choices=("json", "csv"))
        last = query_day(request, "to", default=date.fromisoformat(provider.closings_today()))
        first = query_day(request, "from", default=last - timedelta(days=CLOSINGS_DEFAULT_DAYS))
        if first > last or (last - first).days >= CLOSINGS_MAX_DAYS:
            raise InvalidParameter("from")
        versions = query_choice(request, "versions", default="latest", choices=("latest", "all"))
        rows = await provider.closings_range(
            first.isoformat(), last.isoformat(), all_versions=versions == "all"
        )
        newest: dict[str, int] = {}
        for row in rows:
            newest[row.day] = max(newest.get(row.day, 0), row.version)
        return self._closings_reply(request, rows, newest)

    async def closing(self, request: Request) -> Response:
        if not self.provider.closings_available():
            return self.error("closings_unavailable", 503)
        query_choice(request, "format", default="json", choices=("json", "csv"))
        day = parse_day(request.path_params["day"], "day").isoformat()
        raw = request.query_params.get("version", "latest")
        if raw not in ("latest", "all") and not (raw.isascii() and raw.isdigit() and int(raw) >= 1):
            raise InvalidParameter("version")
        versions = await self.provider.closing_versions(day)
        newest = {day: max((r.version for r in versions), default=0)}
        if raw == "all":
            chosen = versions
        else:
            wanted = newest[day] if raw == "latest" else int(raw)
            chosen = [r for r in versions if r.version == wanted]
        if not chosen:
            return self.error("unknown_closing", 404, day=day)
        if request.query_params.get("format", "json") == "json" and raw != "all":
            return _json(closing_json(chosen[0], latest=chosen[0].version == newest[day]))
        return self._closings_reply(request, chosen, newest)

    async def plugins(self, request: Request) -> JSONResponse:
        return self.items([plugin_json(info, self.translator) for info in self.provider.plugins()])

    async def integrations(self, request: Request) -> JSONResponse:
        # `editable`: the instance stands in the active configuration version (not only in YAML)
        api = self.integration_api
        editable = await api.editable_ids() if api is not None else set()
        return self.items(
            [
                {
                    **integration_json(info, self.translator, self.language()),
                    "editable": info.id in editable,
                }
                for info in self.provider.integrations()
            ]
        )

    async def logs(self, request: Request) -> JSONResponse:
        after = query_int(request, "after", default=0, minimum=0, maximum=2**63 - 1)
        limit = query_int(request, "limit", default=200, minimum=1, maximum=2000)
        level = query_choice(request, "level", default="DEBUG", choices=LOG_LEVELS)
        threshold = logging.getLevelName(level)
        entries = self.provider.logs()
        last_seq = max((int(entry["seq"]) for entry in entries), default=0)
        selected = [
            entry
            for entry in entries
            if int(entry["seq"]) > after and _level_number(entry["level"]) >= threshold
        ]
        selected.sort(key=lambda entry: int(entry["seq"]))
        return _json({"items": selected[-limit:], "last_seq": last_seq})

    def _alive_check(self, request: Request) -> Callable[[], bool] | None:
        """The liveness check of the token of the caller, or None without a login."""
        auth = self.auth
        principal = getattr(request.state, "principal", None)
        if auth is None or principal is None:
            return None
        token_id = principal.token_id
        return lambda: auth.is_live(token_id)

    async def events(self, request: Request) -> Response:
        if request.method == "HEAD":
            # Starlette routes HEAD to GET handlers; a HEAD must not open a stream or take a slot.
            return Response(
                media_type="text/event-stream",
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )
        limiter = self.limiter
        if not limiter.try_acquire():
            return self.error("too_many_streams", 503, limit=limiter.limit)

        try:
            return SlotStreamingResponse(
                event_stream(self.provider, alive=self._alive_check(request)),
                limiter,
                media_type="text/event-stream",
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )
        except BaseException:
            limiter.release()
            raise

    async def http_error(self, request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, HTTPException)
        if exc.status_code == 404:
            page = self.static_ui.respond(request)
            return page if page is not None else self.error("not_found", 404)
        if exc.status_code == 405:
            return self.error("method_not_allowed", 405)
        if 400 <= exc.status_code < 500:
            return self.error("http_error", exc.status_code, status=exc.status_code)
        return self.error("internal_error", 500)

    async def invalid_parameter(self, request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, InvalidParameter)
        return self.error("invalid_parameter", 422, name=exc.name)


async def _language_explicit(config: ConfigApi) -> bool:
    """True when the language of the platform was saved or set in the file, not just defaulted."""
    master = await config.read()
    return bool(master.sections["language"].source != "default")


def create_app(
    provider: StatusProvider,
    translator: Translator,
    *,
    streams: StreamLimiter | None = None,
    auth: AuthGate | None = None,
    allowed_hosts: Sequence[str] = (),
    network_bind: bool = False,
    setup_mode: bool = False,
    commands: CommandApi | None = None,
    system: SystemTools | None = None,
    series: SeriesApi | None = None,
    config: ConfigApi | None = None,
    backups: BackupApi | None = None,
    restore: RestoreApi | None = None,
    setup: SetupApi | None = None,
    submission: SubmissionApi | None = None,
    integration_api: IntegrationApi | None = None,
    editor: EditorApi | None = None,
    battery_groups: BatteryGroupsApi | None = None,
    storages: StoragesApi | None = None,
    calendar: CalendarApi | None = None,
    outputs: OutputsApi | None = None,
    control: SwitchApi | None = None,
    control_state: SwitchState | None = None,
    automations: AutomationsApi | None = None,
    notifications: NotificationsApi | None = None,
    restart: Callable[[], None] | None = None,
    restart_available: Callable[[], bool] = lambda: False,
    install_kind: Callable[[], str] = lambda: "other",
    metrics: MetricsApi | None = None,
    geocoder: GeocodeApi | None = None,
    updates: UpdateApi | None = None,
    language: Callable[[], str] = lambda: "en",
    ui_dist: Path | None = DEFAULT_DIST,
) -> Starlette:
    def page_language() -> str:
        """The texts follow the page; only `/ui/start` tells the language of the platform."""
        return UI_LANGUAGE.get() or language()

    api = _StatusApi(
        provider,
        translator,
        auth=auth,
        limiter=streams if streams is not None else StreamLimiter(4),
        static_ui=StaticUi(ui_dist),
        integration_api=integration_api,
        language=page_language,
    )
    error = api.error

    routes = [
        Route(f"{API_PREFIX}/health", api.health, methods=["GET"]),
        Route(f"{API_PREFIX}/devices", api.devices, methods=["GET"]),
        Route(f"{API_PREFIX}/devices/{{uid}}", api.device, methods=["GET"]),
        Route(f"{API_PREFIX}/devices/{{uid}}", api.remove_device, methods=["DELETE"]),
        Route(f"{API_PREFIX}/devices/{{uid}}/diagnostics", api.diagnostics, methods=["GET"]),
        Route(f"{API_PREFIX}/devices/{{uid}}/raw-values", api.raw_values, methods=["GET"]),
        Route(f"{API_PREFIX}/entities", api.entities, methods=["GET"]),
        Route(f"{API_PREFIX}/entities/{{entity_id}}", api.entity, methods=["GET"]),
        Route(f"{API_PREFIX}/entities/{{entity_id}}/name", api.set_entity_name, methods=["PUT"]),
        Route(f"{API_PREFIX}/states", api.states, methods=["GET"]),
        Route(f"{API_PREFIX}/states/{{entity_id}}", api.state, methods=["GET"]),
        Route(f"{API_PREFIX}/history/{{entity_id}}", api.history, methods=["GET"]),
        Route(f"{API_PREFIX}/statistics/{{entity_id}}", api.statistics, methods=["GET"]),
        Route(f"{API_PREFIX}/balance", api.balance, methods=["GET"]),
        Route(f"{API_PREFIX}/balance/now", api.balance_now, methods=["GET"]),
        Route(f"{API_PREFIX}/balance/view", api.energy_view, methods=["GET"]),
        Route(f"{API_PREFIX}/balance/assignment", api.balance_assignment, methods=["GET"]),
        Route(f"{API_PREFIX}/balance/closings", api.closings, methods=["GET"]),
        Route(f"{API_PREFIX}/balance/closings/{{day}}", api.closing, methods=["GET"]),
        Route(f"{API_PREFIX}/plugins", api.plugins, methods=["GET"]),
        Route(f"{API_PREFIX}/integrations", api.integrations, methods=["GET"]),
        Route(f"{API_PREFIX}/logs", api.logs, methods=["GET"]),
        Route(f"{API_PREFIX}/events", api.events, methods=["GET"]),
        *build_auth_routes(auth if hasattr(auth, "login") else None, error),
        *build_restore_routes(
            restore,
            auth if hasattr(auth, "require_setup_code") else None,
            error,
            restart,
            restart_available,
        ),
        *build_command_routes(commands, error, translator),
        *build_system_routes(system, error, restart, restart_available, metrics, geocoder, updates),
        *build_series_routes(series, error),
        *build_config_routes(config, error),
        *build_backup_routes(backups, error),
        *build_setup_routes(setup, error, page_language),
        *build_submission_routes(submission, error),
        *build_editor_routes(editor, error, page_language),
        *build_battery_group_routes(battery_groups, error, page_language),
        *build_storage_routes(storages, error, page_language),
        *build_calendar_routes(calendar, error),
        *build_integration_routes(integration_api, error, getattr(setup, "check_resource", None)),
        *build_export_routes(integration_api, error),
        *build_control_routes(outputs, control, error, control_state),
        *build_automation_routes(automations, error),
        *build_notification_routes(notifications, error),
        *build_ui_start_route(
            language,
            lambda: bool(getattr(auth, "setup_pending", False)),
            lambda: provider.health().version,
            lambda: restart is not None and restart_available(),
            None if restore is None else restore.setup_summary,
            None if config is None else (lambda: _language_explicit(config)),
            install_kind,
        ),
    ]
    middleware = [
        Middleware(
            GuardMiddleware,
            translator=translator,
            network_bind=network_bind,
            allowed_hosts=allowed_hosts,
        ),
        Middleware(BodyLimitMiddleware, translator=translator),
        Middleware(AttemptMiddleware, translator=translator),
        Middleware(UiLanguageMiddleware),
    ]
    if auth is not None:
        if setup_mode:
            middleware.append(Middleware(SetupOnlyMiddleware, gate=auth, translator=translator))
        middleware.append(Middleware(AccessMiddleware, gate=auth, translator=translator))
    return Starlette(
        debug=False,
        routes=routes,
        middleware=middleware,
        exception_handlers={
            HTTPException: api.http_error,
            InvalidParameter: api.invalid_parameter,
        },
    )


ENTITY_NAME_MAX = 64


def _entity_name(body: object) -> str | None | Literal[False]:
    """The name in a body `{"name": ...}`: trimmed text, None to go back to the profile's name
    (also for empty text), or False if the body is not right."""
    if not isinstance(body, dict) or set(body) != {"name"}:
        return False
    name = body["name"]
    if name is None:
        return None
    if not isinstance(name, str):
        return False
    name = name.strip()
    if len(name) > ENTITY_NAME_MAX or any(ord(c) < 32 or ord(c) == 127 for c in name):
        return False
    return name or None


def _level_number(name: object) -> int:
    number = logging.getLevelName(str(name))
    return number if isinstance(number, int) else 0

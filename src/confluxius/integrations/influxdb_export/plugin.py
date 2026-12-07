"""Writes the recorded history of the selected values to an InfluxDB 1 or 2.

The target moves through the history at its own position, which moves only when the server
has taken a packet (204), when it has said which part it did not take, when a single line was
refused, or when there was nothing to send. Every attempt reads the packet anew, so a value
deselected meanwhile is not sent. Whatever is not a known answer means: wait and send again.
Writing a point twice does no harm, InfluxDB keeps one."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from confluxius.integrations.influxdb_export.format import Packet, encode
from confluxius.integrations.influxdb_export.server import (
    Answer,
    Kind,
    Target,
    check_problem,
    classify,
    write_request,
)
from confluxius.plugin_api import (
    Attachment,
    CommunicationError,
    Connection,
    ExportIntegration,
    Field,
    Form,
    FormStep,
    PluginContext,
    Priority,
    Secret,
    Setup,
)
from confluxius.plugin_api.export import SELECTION_SCHEMA, Backoff, Selection
from confluxius.plugin_api.history import HistoryBatch, HistoryFeed

BATCH_ROWS = 1000  # history rows looked at for one packet
BATCH_PAUSE = 1.0  # seconds per BATCH_ROWS rows looked at while catching up
MIN_PAUSE = 0.05
POLL_SECONDS = 10.0  # when nothing more is waiting
RETRY_FIRST = 5.0
RETRY_MAX = 300.0
LOGIN_PAUSE = 300.0  # a refused login is not tried often: servers lock accounts
MAX_REFUSED_IN_A_ROW = 100  # then the target stops instead of discarding everything
REFUSED_PAUSE = 1.0
MAX_BODY_BYTES = 1_000_000
RETENTION_MIN_AGE = 3600.0  # InfluxDB keeps at least an hour: a younger point is never too old
GAP_CHECK_SECONDS = 60.0

_NOTHING_SENT = Answer(Kind.OK, "")


class _LoginInResource(Exception):
    """The resource has a login of its own: the HTTP client would send it after a 401."""


class InfluxdbExport(ExportIntegration):
    settings_schema = Field(
        kind="object",
        fields={
            "version": Field(
                kind="integer",
                required=True,
                minimum=1,
                maximum=2,
                label_key="settings.version.label",
                option_keys={"1": "settings.version.option.1", "2": "settings.version.option.2"},
            ),
            "database": Field(
                kind="string",
                required=True,
                pattern=".+",
                label_key="settings.database.label",
                help_key="settings.database.help",
                visible_when={"version": 1},
            ),
            "retention_policy": Field(
                kind="string",
                default="",
                label_key="settings.retention_policy.label",
                help_key="settings.retention_policy.help",
                visible_when={"version": 1},
            ),
            "username": Field(
                kind="string",
                default="",
                label_key="settings.username.label",
                help_key="settings.username.help",
                visible_when={"version": 1},
            ),
            "password": Field(
                kind="string",
                secret=True,
                default="",
                label_key="settings.password.label",
                help_key="settings.password.help",
                visible_when={"version": 1},
            ),
            "org": Field(
                kind="string",
                required=True,
                pattern=".+",
                label_key="settings.org.label",
                help_key="settings.org.help",
                visible_when={"version": 2},
            ),
            "bucket": Field(
                kind="string",
                required=True,
                pattern=".+",
                label_key="settings.bucket.label",
                help_key="settings.bucket.help",
                visible_when={"version": 2},
            ),
            "token": Field(
                kind="string",
                required=True,
                secret=True,
                pattern=r"[\x21-\x7e]+",  # it goes into a header
                label_key="settings.token.label",
                help_key="settings.token.help",
                visible_when={"version": 2},
            ),
            "include": SELECTION_SCHEMA,
            "exclude": SELECTION_SCHEMA,
        },
    )

    wizard = Setup(
        Attachment(kinds=("server",), adapter="http", default_port=8086),
        steps=("connection", "test", "name"),
    )
    form = Form(
        steps=(
            FormStep(
                key="target",
                title_key="form.target.title",
                fields=(
                    "version",
                    "database",
                    "username",
                    "password",
                    "org",
                    "bucket",
                    "token",
                ),
            ),
            FormStep(
                key="advanced",
                title_key="form.advanced.title",
                fields=("retention_policy",),
            ),
        ),
        hidden=("include", "exclude"),
    )

    @classmethod
    async def check_target(cls, settings: Mapping[str, Any], connection: Connection) -> str | None:
        """An empty write: both recorded versions check the login, the right to write and the
        database (with its retention policy) or bucket, and store nothing."""
        target = _target(settings)
        path, query, headers = write_request(target)
        try:
            async with connection.transaction(Priority.MANUAL) as http:
                response = await http.request("POST", path, query=query, headers=headers, body=b"")
        except CommunicationError as error:
            spoke = error.code in ("frame_error", "response_too_large")
            return "not_recognized" if spoke else "unreachable"
        return check_problem(
            target.version,
            response.status,
            response.headers,
            response.body,
            login=any(name == "Authorization" for name, _value in headers),
        )

    async def setup(self, context: PluginContext) -> None:
        self._context = context
        settings: Mapping[str, Any] = context.settings
        self._target = _target(settings)
        self._selection = Selection.from_settings(settings["include"], settings["exclude"])
        self._connection = context.connection()
        self._counters = {"sent": 0, "refused": 0, "send_errors": 0}
        self._state, self._cause = "starting", ""
        self._last_success: datetime | None = None
        self._backlog_since: int | None = None  # UTC milliseconds
        self._gap: tuple[int, int] | None = None
        self._backlog_due = 0.0  # monotonic
        self._backoff = Backoff(RETRY_FIRST, RETRY_MAX)
        self._limit = BATCH_ROWS
        self._accepted: set[str] = set()  # entity ids the server has taken in this run
        self._refused_in_a_row = 0
        self._connection_closed = False  # the last attempt met a closed connection
        self._outage: set[tuple[str, str]] = set()  # failures warned about, until writing again
        self._refusals: set[str] = set()  # causes of refused points warned about in this run

    def counters(self) -> Mapping[str, int]:
        return dict(self._counters)

    def describe(self) -> Mapping[str, object]:
        return {
            "state": self._state,
            "cause": self._cause,
            "last_success": None if self._last_success is None else self._last_success.isoformat(),
            "backlog_since": None if self._backlog_since is None else _iso(self._backlog_since),
            "gap": None if self._gap is None else [_iso(moment) for moment in self._gap],
        }

    # --- the loop -------------------------------------------------------------------------------

    async def run(self) -> None:
        # once per run: the feed counts its wait for the owners of values from here on
        feed = self._context.history_feed(self._selection)
        if feed is None:
            self._state = "history_off"
            self._context.log.warning("influxdb: the history is off, nothing is written")
            while True:
                await self._context.sleep(RETRY_MAX)
        while True:
            await self._look_at_backlog(feed)
            await self._step(feed)

    async def _step(self, feed: HistoryFeed) -> None:
        """Read one packet, send it and act on the answer."""
        limit = self._limit
        batch = await feed.read(limit)
        packet = encode(batch.rows)
        if len(packet.body) > MAX_BODY_BYTES and packet.lines > 1:
            await self._read_less()
            return
        if not packet.lines:
            await self._confirm(feed, batch, packet, _NOTHING_SENT)
            await self._pace(batch, limit)
            return
        try:
            answer = await self._send(packet)
        except _LoginInResource:
            self._note_backlog(packet)
            self._report("resource_credentials", "resource_credentials")
            await self._context.sleep(LOGIN_PAUSE)
            return
        closed_before, self._connection_closed = (
            self._connection_closed,
            answer.cause == "connection_closed",
        )
        answer = self._believed(answer, packet)
        if answer.kind in (Kind.OK, Kind.PARTIAL):
            await self._confirm(feed, batch, packet, answer)
            await self._pace(batch, limit)
        elif answer.kind in (Kind.REJECTED, Kind.TOO_LARGE) and packet.lines > 1:
            self._note_backlog(packet)
            if answer.kind is Kind.REJECTED:
                self._state, self._cause = "rejected", answer.cause
            await self._read_less()  # until the refused line is alone
        elif answer.kind is Kind.REJECTED:
            await self._refuse_one(feed, batch, packet, answer)
        elif answer.cause == "connection_closed" and not closed_before:
            self._note_backlog(packet)  # a server ends a connection that was idle: once more
        else:
            self._note_backlog(packet)
            await self._wait(answer)

    async def _send(self, packet: Packet) -> Answer:
        path, query, headers = write_request(self._target)
        try:
            # never SCHEDULED: the platform would block a target that fails often, like a device
            async with self._connection.transaction(Priority.MANUAL) as http:
                if http.has_credentials:
                    raise _LoginInResource
                response = await http.request(
                    "POST", path, query=query, headers=headers, body=packet.body
                )
        except CommunicationError as error:
            return Answer(Kind.RETRY, error.code)
        except ValueError:  # the client could not build the request; its text may show it
            return Answer(Kind.RETRY, "invalid_request")
        return classify(
            self._target.version,
            response.status,
            response.body,
            response.header("retry-after"),
        )

    def _believed(self, answer: Answer, packet: Packet) -> Answer:
        """An answer about single points that does not fit the packet is not taken at its word."""
        if answer.kind is Kind.PARTIAL:
            all_gone = answer.rejected == packet.lines and answer.cause != "outside_retention"
            if not 1 <= answer.rejected <= packet.lines or all_gone:
                answer = Answer(Kind.REJECTED, answer.cause, retry_after=answer.retry_after)
        if answer.cause == "outside_retention":
            # a retention drops the oldest points first: had it dropped more than there are old
            # lines, a young one would be among them, so a clock is wrong, here or there
            newest_old = (self._context.utc_now().timestamp() - RETENTION_MIN_AGE) * 1000
            old = sum(moment <= newest_old for moment in packet.times_ms)
            gone = answer.rejected if answer.kind is Kind.PARTIAL else packet.lines
            if gone > old:
                return Answer(Kind.RETRY, answer.cause, retry_after=answer.retry_after)
        return answer

    async def _confirm(
        self, feed: HistoryFeed, batch: HistoryBatch, packet: Packet, answer: Answer
    ) -> None:
        """Move past the batch: the server took it, but for `answer.rejected` points."""
        await feed.commit(batch)
        rejected = answer.rejected
        taken = packet.lines - rejected
        self._counters["sent"] += taken
        # only here: a packet that is sent again would count them again
        self._counters["refused"] += packet.refused + batch.unreadable + batch.unassigned + rejected
        if not batch.more:
            self._backlog_since = None
        else:
            # catching up: what was taken must not count for another minute. Until the look the
            # old time stays; none at all would read as up to date
            self._backlog_due = 0.0
        self._limit = min(BATCH_ROWS, self._limit * 2)
        self._backoff.reset()
        if taken > 0:
            self._refused_in_a_row = 0
            if answer.kind is Kind.OK:
                self._accepted |= packet.entities
            self._last_success = self._context.utc_now()
            self._state, self._cause = "ok", ""
            if self._outage:
                self._outage.clear()
                self._context.log.info("influxdb: writing again")
        elif packet.lines:
            self._report_refusal("rejected", answer.cause)

    async def _refuse_one(
        self, feed: HistoryFeed, batch: HistoryBatch, packet: Packet, answer: Answer
    ) -> None:
        """The packet is one line and the server refuses it."""
        # a value of which nothing arrived yet, while others do: the server takes points, and
        # only this series does not fit it, so it does not count towards the brake
        explained = bool(self._accepted) and not packet.entities <= self._accepted
        if not explained and self._refused_in_a_row >= MAX_REFUSED_IN_A_ROW:
            self._note_backlog(packet)
            self._counters["send_errors"] += 1
            self._report("all_refused", answer.cause)
            await self._context.sleep(RETRY_MAX)
            return
        if not explained:
            self._refused_in_a_row += 1
        await self._confirm(feed, batch, packet, Answer(Kind.PARTIAL, answer.cause, rejected=1))
        self._state, self._cause = "rejected", answer.cause
        self._limit = BATCH_ROWS
        await self._context.sleep(REFUSED_PAUSE)

    async def _wait(self, answer: Answer) -> None:
        self._counters["send_errors"] += 1
        states = {
            Kind.AUTH: "login_refused",
            Kind.UNKNOWN_TARGET: "unknown_target",
            Kind.TOO_LARGE: "too_large",
        }
        self._report(states.get(answer.kind, "unreachable"), answer.cause)
        if answer.kind is Kind.AUTH:
            await self._context.sleep(LOGIN_PAUSE)
        else:
            await self._context.sleep(max(self._backoff.next(), answer.retry_after or 0.0))

    def _note_backlog(self, packet: Packet) -> None:
        """A packet that is not through: the backlog shows now, not only at the next look."""
        if self._backlog_since is None and packet.times_ms:
            self._backlog_since = min(packet.times_ms)

    async def _read_less(self) -> None:
        asked = self._limit
        self._limit = max(1, asked // 2)
        await self._context.sleep(_brake(asked))

    async def _pace(self, batch: HistoryBatch, asked: int) -> None:
        await self._context.sleep(_brake(asked) if batch.more else POLL_SECONDS)

    # --- what is told ---------------------------------------------------------------------------

    def _report(self, state: str, cause: str) -> None:
        self._state, self._cause = state, cause
        new = (state, cause) not in self._outage
        self._outage.add((state, cause))
        log = self._context.log.warning if new else self._context.log.debug
        log("influxdb: nothing is written: %s (%s)", state, cause)

    def _report_refusal(self, state: str, cause: str) -> None:
        self._state, self._cause = state, cause
        new = cause not in self._refusals
        self._refusals.add(cause)
        log = self._context.log.warning if new else self._context.log.debug
        log("influxdb: the server refuses points: %s", cause)

    async def _look_at_backlog(self, feed: HistoryFeed) -> None:
        now = self._context.monotonic()
        if now < self._backlog_due:
            return
        self._backlog_due = now + GAP_CHECK_SECONDS
        backlog = await feed.backlog()
        self._backlog_since = backlog.oldest_ms
        if backlog.gap is None:
            return
        gap = (backlog.gap.first_ms, backlog.gap.last_ms)
        if gap != self._gap:
            self._gap = gap
            self._context.log.warning(
                "influxdb: gap in the history, deleted before it was written: %s to %s",
                _iso(gap[0]),
                _iso(gap[1]),
            )


def _brake(asked: int) -> float:
    return max(MIN_PAUSE, BATCH_PAUSE * asked / BATCH_ROWS)


def _target(settings: Mapping[str, Any]) -> Target:
    return Target(
        version=settings["version"],
        database=settings.get("database") or "",
        retention_policy=settings.get("retention_policy") or "",
        username=settings.get("username") or "",
        password=_secret(settings.get("password")),
        org=settings.get("org") or "",
        bucket=settings.get("bucket") or "",
        token=_secret(settings.get("token")),
    )


def _secret(value: object) -> Secret:
    return value if isinstance(value, Secret) else Secret(str(value or ""))


def _iso(milliseconds: int) -> str:
    return datetime.fromtimestamp(milliseconds / 1000, UTC).isoformat()

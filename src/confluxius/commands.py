"""The command manager: takes a command, checks it, remembers it durably, and (from the
execution part on) hands it to an executor.

Everything that decides whether a command is accepted (check, deduplication, spacing, the
reservation) runs without an `await`, so two commands arriving together cannot both pass.
Only afterwards is the command written to the log.

A stop (`WriteTarget.is_stop`) is the safety command: it is never refused for spacing or a
full queue, goes to the front of its device's queue, and no movement command of its output
that was accepted before it is handed to the executor after it arrived."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

from confluxius.core.clock import Clock, within
from confluxius.core.command_rules import DedupBook, SpacingBook
from confluxius.core.commands import (
    Caller,
    CommandEventRecord,
    CommandRecord,
    CommandState,
    CommandsUnavailable,
    CommandView,
    ExecutionResult,
    Origin,
    Submission,
    WriteTarget,
    judge,
    validate_setpoint,
    within_tolerance,
)
from confluxius.core.credentials import Role
from confluxius.plugin_api import EntityType
from confluxius.storage.commands import (
    NewCommand,
    bump_duplicates,
    command_events,
    counts_by_state,
    fetch_command,
    insert_command,
    iso,
    list_commands,
    mark_reconciled,
    next_id,
    prune,
    recent_for_rebuild,
    recover,
    set_state,
    unknown_unreconciled,
)
from confluxius.storage.commands_settings import CommandsSettings
from confluxius.storage.database import Database

log = logging.getLogger(__name__)

PRUNE_INTERVAL_SECONDS = 3600
RECONCILE_FIRST_SECONDS = 15  # the first states of the devices are in by then
# at shutdown, for a stop whose row the log still owes; real time, not the Clock's: the
# shutdown must end whatever the clock does
STOP_LOG_GRACE_SECONDS = 1.0
REBUILD_WINDOW = timedelta(hours=24)  # how far back the log is read to rebuild the books
FINAL_MEMORY = 1024  # commands whose end `wait` remembers without the log
TERMINAL = frozenset(
    {
        CommandState.CONFIRMED,
        CommandState.UNCONFIRMED,
        CommandState.FAILED,
        CommandState.REJECTED,
        CommandState.UNKNOWN,
    }
)


class WritePointSource(Protocol):
    def write_target(self, entity_id: str) -> WriteTarget | None:
        """The write point of an entity, or None if it cannot be written."""

    def block_reason(self, entity_id: str) -> str:
        """Why `write_target` is None: `unknown_entity`, `control_off`, `point_not_writable`
        or `output_not_released`."""

    def send_block(self, target: WriteTarget, setpoint: Decimal) -> str | None:
        """Why this setpoint must not be sent to the target now: `control_off`,
        `output_not_released`, `on_not_allowed`, or None. Reads the state as it is at the
        moment of the call."""

    def needs_confirmation(self, target: WriteTarget) -> bool:
        """Whether the output asks before it is switched. Nobody can answer for an
        automation, so it may not switch such an output (a stop excepted)."""

    def is_gone(self, entity_id: str) -> bool:
        """Whether the entity is no longer there for good (unknown, or its instance was
        removed); one the user only switched off is not gone, it can come back."""


class NoWritePoints:
    """The source until the platform connects the real one (and always in diagnose mode):
    nothing can be written."""

    def write_target(self, entity_id: str) -> WriteTarget | None:
        return None

    def block_reason(self, entity_id: str) -> str:
        return "unknown_entity"

    def send_block(self, target: WriteTarget, setpoint: Decimal) -> str | None:
        return None

    def needs_confirmation(self, target: WriteTarget) -> bool:
        return False

    def is_gone(self, entity_id: str) -> bool:
        return True


class Executor(Protocol):
    async def execute(self, command: CommandView) -> ExecutionResult: ...


@dataclass(slots=True)
class _Entry:
    command_id: int
    view: CommandView
    key: str
    created_at: str
    handed_over: bool = False  # the executor was called: the device may have been written


@dataclass(slots=True, eq=False)
class _Pending:
    """A command that was written but not yet seen at its setpoint; `timer` ends its wait."""

    entry: _Entry
    timer: asyncio.Future[None] | None = None


class CommandManager:
    def __init__(
        self,
        *,
        database: Database | None,
        clock: Clock,
        settings: CommandsSettings,
        targets: WritePointSource,
        executor: Executor | None = None,
    ) -> None:
        self._db = database
        self._clock = clock
        self._settings = settings
        self._targets = targets
        self._executor = executor
        self._connected = False
        self._current_value: Callable[[str], Decimal | None] | None = None
        self._control_state: Callable[[], Mapping[str, object]] | None = None
        self._entity_type: Callable[[str], EntityType | None] | None = None
        self._book = DedupBook(settings.dedup_seconds)
        self._spacing = SpacingBook(settings.device_min_interval_seconds)
        self._next_id = 1
        self._available = False
        self._queues: dict[tuple[str, str], deque[_Entry]] = defaultdict(deque)
        self._accepting: Counter[tuple[str, str]] = Counter()
        self._workers: dict[tuple[str, str], asyncio.Future[None]] = {}
        self._pending: dict[str, list[_Pending]] = defaultdict(list)
        self._waiters: dict[int, list[asyncio.Event]] = defaultdict(list)
        # (device, output) -> id of the one stop that is accepted and neither sent nor ended
        self._stop_waiting: dict[tuple[tuple[str, str], str], int] = {}
        # (device, output) -> commands with a smaller id must not run any more: the id of
        # the newest stop put into a queue, or higher when such a stop was asked for again
        self._stop_high: dict[tuple[tuple[str, str], str], int] = {}
        self._ending: set[asyncio.Task[None]] = set()  # ends no caller's cancel may lose
        # id of an accepted stop -> the task that logs it and puts it into its queue
        self._stop_logging: dict[int, asyncio.Task[Submission]] = {}
        self._open: dict[int, str] = {}  # id -> created_at of commands not finished
        self._states: Counter[str] = Counter()
        self._rejections: Counter[str] = Counter()
        self._submitted: Counter[str] = Counter()
        self._recovered = {"failed": 0, "unknown": 0}
        self._unknown = 0
        # how the latest commands ended in this run, for `wait` when the log could not say
        self._final: dict[int, tuple[CommandState, str | None, Decimal | None]] = {}

    def connect(
        self,
        targets: WritePointSource,
        executor: Executor | None,
        current_value: Callable[[str], Decimal | None] | None = None,
        control_status: Callable[[], Mapping[str, object]] | None = None,
        entity_type: Callable[[str], EntityType | None] | None = None,
    ) -> None:
        """Hand the manager its source of write points and its executor, once, after the
        plugin host stands. Until then nothing can be written.
        `current_value(entity_id)` gives the valid number an entity has now (read after the
        start), for the reconciliation of commands of unknown outcome. `control_status()`
        says for the status whether control is on and how many outputs are released
        (`active`, `allowed_outputs`, `locked_outputs`). `entity_type(entity_id)` gives the
        type of an entity from the registry, whatever control says."""
        if self._connected:
            raise RuntimeError("the command manager is already connected")
        self._connected = True
        self._targets = targets
        self._executor = executor
        self._current_value = current_value
        self._control_state = control_status
        self._entity_type = entity_type

    # --- start and stop -------------------------------------------------------------------

    async def start(self) -> dict[str, int]:
        """Recover what an earlier process left open, then rebuild deduplication and spacing
        from the log. Nothing is sent again. Without a usable log the core stays unavailable."""
        if self._db is None:
            return dict(self._recovered)
        now_utc = self._clock.utc_now()
        try:
            self._recovered = await self._db.call(lambda conn: recover(conn, at=iso(now_utc)))
            self._next_id = await self._db.call(next_id)
            counts = await self._db.call(counts_by_state)
            rows = await self._db.call(
                lambda conn: recent_for_rebuild(conn, since=iso(now_utc - REBUILD_WINDOW))
            )
        except (sqlite3.Error, OSError) as error:
            log.warning("command log unusable at start: %s", type(error).__name__)
            return dict(self._recovered)
        self._unknown = counts.get(CommandState.UNKNOWN.value, 0)
        try:
            self._rebuild(rows)
        except (ValueError, ArithmeticError) as error:
            # readable but damaged content: the core stays off, the platform goes on
            log.warning("command log has unreadable rows: %s", type(error).__name__)
            self._book = DedupBook(self._settings.dedup_seconds)
            self._spacing = SpacingBook(self._settings.device_min_interval_seconds)
            database, self._db = self._db, None
            await database.close()
            return dict(self._recovered)
        self._available = True
        return dict(self._recovered)

    def _rebuild(self, rows) -> None:
        now_utc = self._clock.utc_now()
        mono = self._clock.monotonic()
        for row in rows:
            if row.sent_at is not None:
                # a time in the future (the wall clock went back) counts as just now
                age = max(0.0, (now_utc - _parse(row.sent_at)).total_seconds())
                self._spacing.seed((row.integration, row.device_key, row.point), mono - age)
            opened_window = row.key and row.state != "rejected"
            if opened_window and not (row.state == "failed" and row.reason == "restart"):
                at = mono - max(0.0, (now_utc - _parse(row.created_at)).total_seconds())
                # only a stop is accepted with an identifier another value holds, and it
                # takes nothing from it (as in `submit`)
                if not self._book.held_by_another(row.key, row.entity_id, at):
                    self._book.anchor(row.key, row.id, row.entity_id, Decimal(row.setpoint), at)

    async def stop(self) -> None:
        """Stop working. Commands in flight keep the state the log holds, so the next start
        recovers them; nothing is sent again."""
        self._available = False
        tasks = list(self._workers.values())
        tasks += [p.timer for items in self._pending.values() for p in items if p.timer]
        tasks += self._ending
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self._give_up_logging_stops()
        self._workers.clear()
        self._pending.clear()

    async def _give_up_logging_stops(self) -> None:
        """A stop still being logged finds the core unavailable once the log answers. A log
        that does not answer must not hold up the shutdown or the stop's caller."""
        if not self._stop_logging:
            return
        logging_now = list(self._stop_logging.values())
        _, stuck = await asyncio.wait(logging_now, timeout=STOP_LOG_GRACE_SECONDS)
        for task in stuck:
            task.cancel()
        if stuck:
            await asyncio.wait(stuck)

    # --- submit ---------------------------------------------------------------------------

    async def submit(
        self,
        *,
        entity_id: str,
        setpoint: Decimal,
        origin: Origin,
        key: str | None = None,
        caller: Caller | None = None,
    ) -> Submission:
        """`caller` is set for a command that came through the API; its role is the fourth
        protection layer, after the three of phase 8b1."""
        if not isinstance(origin, Origin):
            raise TypeError("origin must be an Origin")
        actor = self._count_submission(caller)
        if not self._available or self._db is None:
            self._rejections["commands_unavailable"] += 1
            return Submission(0, CommandState.REJECTED, reason="commands_unavailable")
        now = self._clock.monotonic()
        key_text = key or ""
        target = self._targets.write_target(entity_id)
        if target is None:
            reason = self._targets.block_reason(entity_id)
            return await self._reject(
                entity_id, setpoint, origin, key_text, None, reason, actor=actor
            )
        code = self._submit_refusal(target, setpoint, origin, caller)
        if code is not None:
            return await self._reject(
                entity_id, setpoint, origin, key_text, target, code, actor=actor
            )
        book_key = self._book_key(target, key_text, entity_id, now)
        verdict, first_id = self._book.check(book_key, entity_id, setpoint, now)
        if verdict == "duplicate":
            return await self._duplicate(first_id)
        if verdict == "conflict":
            return await self._reject(
                entity_id,
                setpoint,
                origin,
                key_text,
                target,
                "conflict",
                conflicts_with=first_id,
                actor=actor,
            )
        device = target.device
        output = (device, target.output)
        if target.is_stop and (waiting := self._stop_waiting.get(output)) is not None:
            return await self._repeated_stop(target, waiting)
        refused = self._admission(target, now)
        if refused is not None:
            code, wait = refused
            return await self._reject(
                entity_id,
                setpoint,
                origin,
                key_text,
                target,
                code,
                retry_after=wait,
                actor=actor,
            )
        # accepted: from here to the reservation there is no await
        command_id = self._next_id
        self._next_id += 1
        self._spacing.reserve(target, command_id)
        self._book.anchor(book_key, command_id, entity_id, setpoint, now)
        self._accepting[device] += 1
        if target.is_stop:
            self._stop_waiting[output] = command_id
        accepted = self._log_and_enqueue(
            CommandView(command_id, entity_id, setpoint, target, origin),
            key_text,
            book_key,
            actor,
        )
        if not target.is_stop:
            return await accepted
        return await self._carry_through(command_id, accepted)

    def _count_submission(self, caller: Caller | None) -> int | None:
        """Counts the submission by its way in; returns the token of the caller, if any."""
        self._submitted["api" if caller is not None else "internal"] += 1
        return None if caller is None else caller.token_id

    def _submit_refusal(
        self, target: WriteTarget, setpoint: Decimal, origin: Origin, caller: Caller | None
    ) -> str | None:
        """Why the command may not go to its target at all: the caller's role, the
        setpoint, a confirmation nobody can give, or the source's own block."""
        if caller is not None and caller.role is not Role.OPERATOR:
            return "role_forbidden"
        code = validate_setpoint(setpoint, target)
        if (
            code is None
            and origin is Origin.AUTOMATION
            and not target.is_stop  # a stop is always possible, as in the interface
            and self._targets.needs_confirmation(target)
        ):
            code = "confirmation_required"
        if code is None:
            code = self._targets.send_block(target, setpoint)
        return code

    def _book_key(self, target: WriteTarget, key_text: str, entity_id: str, now: float) -> str:
        """The identifier the command is booked under. A stop must not be lost to an
        identifier that stands for another value: it then counts as one without, and leaves
        the identifier to that value."""
        if target.is_stop and self._book.held_by_another(key_text, entity_id, now):
            return ""
        return key_text

    def _admission(self, target: WriteTarget, now: float) -> tuple[str, float | None] | None:
        """`queue_full` or `too_soon` (with the seconds to wait) if the device cannot take
        the command now; a stop is never refused for a full queue or for spacing."""
        queued = len(self._queues[target.device]) + self._accepting[target.device]
        if not target.is_stop and queued >= self._settings.queue_limit:
            return "queue_full", None
        wait = 0.0 if target.is_stop else self._spacing.retry_after(target, now)
        if wait > 0:
            return "too_soon", wait
        return None

    async def _carry_through(
        self, command_id: int, accepted: Coroutine[Any, Any, Submission]
    ) -> Submission:
        """An accepted stop is logged and queued even if its caller goes away: further
        stops are answered as its duplicates, so it must not get lost. It runs in a task
        of its own, which only `stop` cancels."""
        task = asyncio.ensure_future(accepted)
        self._stop_logging[command_id] = task

        def done(finished: asyncio.Task[Submission]) -> None:
            del self._stop_logging[command_id]
            if not finished.cancelled() and (error := finished.exception()) is not None:
                log.error("stop %d failed unexpectedly: %s", command_id, type(error).__name__)

        task.add_done_callback(done)
        # not `await task`: a cancel of the caller ends the wait only, and `stop` giving
        # the task up is no cancel of the caller
        await asyncio.wait([task])
        return self._unavailable() if _lost(task) else task.result()

    def _unavailable(self) -> Submission:
        self._rejections["commands_unavailable"] += 1
        return Submission(0, CommandState.REJECTED, reason="commands_unavailable")

    async def _log_and_enqueue(
        self, view: CommandView, key_text: str, book_key: str, actor: int | None
    ) -> Submission:
        """The rest of `submit` for an accepted command: log it, then queue it."""
        assert self._db is not None
        command_id, target = view.id, view.target
        device = target.device
        output = (device, target.output)
        created_at = iso(self._clock.utc_now())
        try:
            await self._db.call(
                lambda conn: insert_command(
                    conn,
                    NewCommand(
                        command_id=command_id,
                        key=key_text or None,
                        entity_id=view.entity_id,
                        integration=target.integration,
                        device_key=target.device_key,
                        point=target.write_point.point,
                        setpoint=str(view.setpoint),
                        origin=view.origin.value,
                        created_at=created_at,
                        state=CommandState.QUEUED,
                        at=created_at,
                        actor=actor,
                    ),
                )
            )
        except (sqlite3.Error, OSError) as error:
            log.warning("command could not be logged: %s", type(error).__name__)
            self._forget_stop(target, command_id)
            self._spacing.release(command_id)
            self._book.forget(book_key)
            self._accepting[device] -= 1
            return self._unavailable()
        except BaseException:
            # cancelled while waiting for the log (a stop only by `stop`): give back the
            # reservation. Nothing is sent, so a row that was written anyway, and which a
            # duplicate may already have been told about, ends `failed`, `cancelled`
            self._forget_stop(target, command_id)
            self._spacing.release(command_id)
            self._book.forget(book_key)
            self._accepting[device] -= 1
            self._end_cancelled(_Entry(command_id, view, key_text, created_at))
            raise
        self._accepting[device] -= 1
        if not self._available or self._db is None:  # stop() came while the log was written
            self._forget_stop(target, command_id)
            self._spacing.release(command_id)
            self._book.forget(book_key)
            return self._unavailable()
        entry = _Entry(command_id, view, key_text, created_at)
        self._open[command_id] = created_at
        self._states[CommandState.QUEUED.value] += 1
        if target.is_stop:
            # no await from raising the mark until the older ones are out and the stop is in
            self._stop_high[output] = max(command_id, self._stop_high.get(output, 0))
            taken = self._take_stopped(output)
            self._enqueue(target, entry, first=True)
            if taken:
                await self._wait_for_ends(self._end_stopped(taken))
        elif self._overtaken(entry):  # a newer stop got in while this one was being logged
            await self._wait_for_ends(self._end_stopped([entry]))
            return Submission(command_id, CommandState.FAILED, reason="stopped")
        else:
            self._enqueue(target, entry)
        return Submission(command_id, CommandState.QUEUED)

    def _enqueue(self, target: WriteTarget, entry: _Entry, *, first: bool = False) -> None:
        device = target.device
        queue = self._queues[device]
        if first:  # ahead of everything but the stops already waiting, which came earlier
            queue.insert(sum(1 for waiting in queue if waiting.view.target.is_stop), entry)
        else:
            queue.append(entry)
        task = self._workers.get(device)
        if task is None or task.done():
            self._workers[device] = asyncio.ensure_future(self._work(device))

    # --- stop -----------------------------------------------------------------------------

    async def _repeated_stop(self, target: WriteTarget, first_id: int) -> Submission:
        """A stop asked for while one of its output still waits is answered as a duplicate.
        The user's latest word is still "stop": what was accepted in between must not run
        after the waiting one."""
        output = (target.device, target.output)
        # every command accepted so far has a smaller id than the next one
        self._stop_high[output] = self._next_id
        taken = self._take_stopped(output)
        ending = self._end_stopped(taken) if taken else None
        answer = await self._duplicate(first_id)
        if ending is not None:
            await self._wait_for_ends(ending)
        return answer

    def _overtaken(self, entry: _Entry) -> bool:
        """Whether a stop in a queue or already sent forbids this command."""
        target = entry.view.target
        high = self._stop_high.get((target.device, target.output), 0)
        return not target.is_stop and entry.command_id < high

    def _take_stopped(self, output: tuple[tuple[str, str], str]) -> list[_Entry]:
        """Take what a stop forbids out of the device's queue. The deque is changed in
        place: the running worker holds it."""
        queue = self._queues[output[0]]
        taken = [e for e in queue if e.view.target.output == output[1] and self._overtaken(e)]
        for entry in taken:
            queue.remove(entry)
        return taken

    def _end_stopped(self, entries: list[_Entry]) -> asyncio.Task[None]:
        """End entries that are in no queue `failed`, `stopped`. They give back their
        reservations at once; the ends are logged in a task of their own: nobody else
        would ever end them."""
        for entry in entries:
            self._spacing.release(entry.command_id)

        async def end_all() -> None:
            for entry in entries:
                await self._end(entry, CommandState.FAILED, "stopped")

        task = asyncio.ensure_future(end_all())
        self._ending.add(task)
        task.add_done_callback(self._ending.discard)
        return task

    def _end_cancelled(self, entry: _Entry) -> None:
        """End a command whose caller was cancelled while it was logged: it is in no queue.
        The end is logged in a task of its own (the caller's cancel is on its way)."""

        async def end() -> None:
            try:
                await self._end(entry, CommandState.FAILED, "cancelled")
            except KeyError:  # the row never reached the log: nobody can ask for it
                self._finish(entry, CommandState.FAILED, "cancelled")

        task = asyncio.ensure_future(end())
        self._ending.add(task)
        task.add_done_callback(self._ending.discard)
        task.add_done_callback(self._log_failed_end)

    @staticmethod
    def _log_failed_end(task: asyncio.Task[None]) -> None:
        if not task.cancelled() and task.exception() is not None:
            log.error("command end failed unexpectedly: %s", type(task.exception()).__name__)

    @staticmethod
    async def _wait_for_ends(ending: asyncio.Task[None]) -> None:
        """A cancel of the caller ends the wait only, and `stop` cancelling the ends is no
        cancel of the caller."""
        await asyncio.wait([ending])
        if not ending.cancelled():
            ending.result()

    def _forget_stop(self, target: WriteTarget, command_id: int) -> None:
        """A stop that is sent or ended no longer answers for further ones."""
        output = (target.device, target.output)
        if self._stop_waiting.get(output) == command_id:
            del self._stop_waiting[output]

    def _refusal(self, entry: _Entry) -> str | None:
        """Why the command must not be written now, read at the moment of the call: the
        switch and the release, then a stop. Unlike `_overtaken` this also counts a stop
        that has arrived but is still being logged and so is in no queue yet."""
        target = entry.view.target
        blocked = self._targets.send_block(target, entry.view.setpoint)
        if blocked is not None:
            return blocked
        waiting = self._stop_waiting.get((target.device, target.output), 0)
        if not target.is_stop and (waiting > entry.command_id or self._overtaken(entry)):
            return "stopped"
        return None

    # --- execution ------------------------------------------------------------------------

    async def _work(self, device: tuple[str, str]) -> None:
        """One command at a time per device, in the order they arrived."""
        queue = self._queues[device]
        while queue:
            entry = queue.popleft()
            try:
                await self._process(entry)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - one command must not stop the device
                log.error(
                    "command %d failed unexpectedly: %s", entry.command_id, type(error).__name__
                )
                await self._end_broken(entry)

    async def _end_broken(self, entry: _Entry) -> None:
        """End a command its processing failed for, in the log too: `failed` if the executor
        was never called, else nobody knows what the device did."""
        if entry.command_id in self._final:
            return
        waiting = self._pending.get(entry.view.entity_id, ())
        pending = next((item for item in waiting if item.entry is entry), None)
        if pending is not None:
            self._drop_pending(pending)
        state, reason = CommandState.FAILED, "internal_error"
        if entry.handed_over:
            state, reason = CommandState.UNCONFIRMED, "executor_error"
        try:
            await self._end(entry, state, reason)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - one command must not stop the device
            log.error("command %d: end not logged: %s", entry.command_id, type(error).__name__)
            self._finish(entry, state, reason)

    async def _process(self, entry: _Entry) -> None:
        target = entry.view.target
        command_id = entry.command_id
        if self._executor is None:
            await self._end(entry, CommandState.FAILED, "no_executor")
            return
        # control may have been switched off, a release taken back or a stop given while
        # the command waited: then it never counts as sent and takes no interval
        refused = self._refusal(entry)
        if refused is not None:
            await self._end(entry, CommandState.FAILED, refused)
            return
        now = self._clock.monotonic()
        if not target.is_stop and (
            self._spacing.retry_after(target, now, own=command_id, reserved=False) > 0
        ):
            await self._end(entry, CommandState.FAILED, "too_soon")
            return
        sent_at = iso(self._clock.utc_now())
        # the intention is on disk before the executor is called; if it cannot be, nothing is sent
        if not await self._persist(command_id, CommandState.SENT, at=sent_at, sent_at=sent_at):
            await self._end(entry, CommandState.FAILED, "commands_unavailable")
            return
        self._states[CommandState.SENT.value] += 1
        refused = self._refusal(entry)  # what arrived while `sent` was being stored
        if refused is not None:
            await self._end(entry, CommandState.FAILED, refused)
            return
        self._spacing.mark_sent(target, now)
        self._spacing.release(command_id)
        await self._supersede(target, "stopped" if target.is_stop else "superseded")
        # The last check: from here to the call of the executor nothing is awaited. A command
        # refused here has taken its interval already, which is only ever stricter.
        # `within` runs the executor as a task, so one turn of the loop still lies before
        # its body: the executor of the platform asks `send_block` again right before the
        # write, and a stop arriving in that turn counts as arriving while the command runs.
        refused = self._refusal(entry)
        if refused is not None:
            await self._end(entry, CommandState.FAILED, refused)
            return
        # the write happens only now: the intervals count from here, not from before the
        # waits above
        self._spacing.mark_sent(target, self._clock.monotonic())
        self._forget_stop(target, command_id)  # sent: a further stop is a new command
        entry.handed_over = True
        try:
            result = await within(
                self._clock,
                self._executor.execute(entry.view),
                self._settings.execute_timeout_seconds,
            )
        except TimeoutError:
            await self._end(entry, CommandState.UNCONFIRMED, "timeout")
            return
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - the text of the error may carry secrets
            log.warning("executor failed for command %d: %s", command_id, type(error).__name__)
            await self._end(entry, CommandState.UNCONFIRMED, "executor_error")
            return
        state, reason, readback = judge(
            result,
            entry.view.setpoint,
            target.write_point,
            button=target.entity_type is EntityType.BUTTON,
        )
        if state is CommandState.PENDING_CONFIRMATION:
            await self._begin_pending(entry, readback)
        else:
            await self._end(entry, state, reason, readback)

    async def _persist(
        self,
        command_id: int,
        state: CommandState,
        *,
        at: str,
        reason: str | None = None,
        readback: Decimal | None = None,
        sent_at: str | None = None,
    ) -> bool:
        """Write a state change to the log; False if the log could not take it."""
        assert self._db is not None
        stored = None if readback is None else str(readback)
        try:
            await self._db.call(
                lambda conn: set_state(
                    conn,
                    command_id,
                    state,
                    at=at,
                    reason=reason,
                    readback=stored,
                    sent_at=sent_at,
                )
            )
        except (sqlite3.Error, OSError) as error:
            log.warning(
                "command %d: %s not logged: %s", command_id, state.value, type(error).__name__
            )
            return False
        return True

    async def _end(
        self,
        entry: _Entry,
        state: CommandState,
        reason: str | None = None,
        readback: Decimal | None = None,
    ) -> None:
        self._forget_stop(entry.view.target, entry.command_id)  # before the log answers
        # a failing log keeps the row at its last state; the next start recovers it
        await self._persist(
            entry.command_id, state, at=iso(self._clock.utc_now()), reason=reason, readback=readback
        )
        self._finish(entry, state, reason, readback)

    def _finish(
        self,
        entry: _Entry,
        state: CommandState,
        reason: str | None = None,
        readback: Decimal | None = None,
    ) -> None:
        self._final[entry.command_id] = (state, reason, readback)
        while len(self._final) > FINAL_MEMORY:
            del self._final[next(iter(self._final))]
        self._spacing.release(entry.command_id)
        self._forget_stop(entry.view.target, entry.command_id)
        self._open.pop(entry.command_id, None)
        self._states[state.value] += 1
        self._notify(entry.command_id)

    async def _begin_pending(self, entry: _Entry, readback: Decimal | None) -> None:
        pending = _Pending(entry)
        confirm = entry.view.target.write_point.confirm_seconds
        pending.timer = asyncio.ensure_future(self._expire(pending, confirm))
        self._pending[entry.view.entity_id].append(pending)
        logged = await self._persist(
            entry.command_id,
            CommandState.PENDING_CONFIRMATION,
            at=iso(self._clock.utc_now()),
            readback=readback,
        )
        if logged:
            self._states[CommandState.PENDING_CONFIRMATION.value] += 1
            return
        if self._drop_pending(pending):  # the timer may have ended it already
            self._finish(entry, CommandState.UNCONFIRMED)

    async def _expire(self, pending: _Pending, seconds: float) -> None:
        await self._clock.sleep(seconds)
        await self._resolve(pending, CommandState.UNCONFIRMED, "timeout")

    def _drop_pending(self, pending: _Pending) -> bool:
        items = self._pending.get(pending.entry.view.entity_id, [])
        if pending not in items:
            return False
        items.remove(pending)
        if not items:
            del self._pending[pending.entry.view.entity_id]
        if pending.timer is not None and pending.timer is not asyncio.current_task():
            pending.timer.cancel()
        return True

    async def _resolve(
        self,
        pending: _Pending,
        state: CommandState,
        reason: str | None,
        readback: Decimal | None = None,
    ) -> None:
        if self._drop_pending(pending):  # whoever drops it first ends it, exactly once
            await self._end(pending.entry, state, reason, readback)

    async def _supersede(self, target: WriteTarget, reason: str) -> None:
        """End every command still waiting for a confirmation on the output that is written
        now: what the device reads from here on says nothing about it."""
        older = [
            pending
            for items in self._pending.values()
            for pending in items
            if (pending.entry.view.target.device, pending.entry.view.target.output)
            == (target.device, target.output)
        ]
        # all leave the waiting list before the first await, so no reading can confirm one
        for pending in older:
            self._drop_pending(pending)
        for pending in older:
            await self._end(pending.entry, CommandState.UNCONFIRMED, reason)

    async def observe(self, entity_id: str, value: Decimal) -> None:
        """A newly read value of an entity. It confirms the newest command waiting for a
        confirmation if it is inside the tolerance; older waiting commands of the entity are
        superseded."""
        items = self._pending.get(entity_id)
        if not items or not value.is_finite():
            return
        newest = items[-1]
        for older in items[:-1]:
            await self._resolve(older, CommandState.UNCONFIRMED, "superseded")
        view = newest.entry.view
        if within_tolerance(value, view.setpoint, view.target.write_point.tolerance):
            await self._resolve(newest, CommandState.CONFIRMED, None, value)

    async def _duplicate(self, first_id: int) -> Submission:
        assert self._db is not None
        if (logging_first := self._stop_logging.get(first_id)) is not None:
            # a stop still being logged: a duplicate only once its row is written
            await asyncio.wait([logging_first])
            if _lost(logging_first) or not self._available:
                return self._unavailable()

        def work(conn: sqlite3.Connection):
            bump_duplicates(conn, first_id)
            return fetch_command(conn, first_id)

        try:
            row = await self._db.call(work)
        except (sqlite3.Error, OSError) as error:
            log.warning("duplicate could not be counted: %s", type(error).__name__)
            row = None
        if row is None:  # the first command never reached the log
            self._rejections["commands_unavailable"] += 1
            return Submission(0, CommandState.REJECTED, reason="commands_unavailable")
        return Submission(first_id, CommandState(row.state), duplicate_of=first_id)

    async def _reject(
        self,
        entity_id: str,
        setpoint: Decimal,
        origin: Origin,
        key: str,
        target: WriteTarget | None,
        reason: str,
        *,
        conflicts_with: int | None = None,
        retry_after: float | None = None,
        actor: int | None = None,
    ) -> Submission:
        assert self._db is not None
        command_id = self._next_id
        self._next_id += 1
        at = iso(self._clock.utc_now())
        self._rejections[reason] += 1
        self._states[CommandState.REJECTED.value] += 1
        try:
            await self._db.call(
                lambda conn: insert_command(
                    conn,
                    NewCommand(
                        command_id=command_id,
                        key=key or None,
                        entity_id=entity_id,
                        integration="" if target is None else target.integration,
                        device_key="" if target is None else target.device_key,
                        point="" if target is None else target.write_point.point,
                        setpoint=str(setpoint),
                        origin=origin.value,
                        created_at=at,
                        state=CommandState.REJECTED,
                        reason=reason,
                        conflicts_with=conflicts_with,
                        retry_after=retry_after,
                        at=at,
                        actor=actor,
                    ),
                )
            )
        except (sqlite3.Error, OSError) as error:
            log.warning("rejection could not be logged: %s", type(error).__name__)
        self._notify(command_id)
        return Submission(
            command_id,
            CommandState.REJECTED,
            reason=reason,
            retry_after=retry_after,
        )

    # --- reading --------------------------------------------------------------------------

    async def get(self, command_id: int) -> CommandRecord:
        if self._db is None:
            raise KeyError(command_id)
        try:
            row = await self._db.call(lambda conn: fetch_command(conn, command_id))
        except (sqlite3.Error, OSError):
            raise CommandsUnavailable from None
        if row is None:
            raise KeyError(command_id)
        return _record(row)

    async def list_commands(
        self, *, limit: int, state: CommandState | None = None, entity_id: str | None = None
    ) -> list[CommandRecord]:
        """The newest commands first, optionally of one state or entity."""
        if self._db is None:
            return []
        try:
            rows = await self._db.call(
                lambda conn: list_commands(
                    conn,
                    limit=limit,
                    state=None if state is None else state.value,
                    entity_id=entity_id,
                )
            )
        except (sqlite3.Error, OSError):
            raise CommandsUnavailable from None
        return [_record(row) for row in rows]

    async def events(self, command_id: int) -> list[CommandEventRecord]:
        """The steps a command went through; KeyError for an unknown command."""
        if self._db is None:
            raise KeyError(command_id)

        def work(conn: sqlite3.Connection):
            if fetch_command(conn, command_id) is None:
                return None
            return command_events(conn, command_id)

        try:
            steps = await self._db.call(work)
        except (sqlite3.Error, OSError):
            raise CommandsUnavailable from None
        if steps is None:
            raise KeyError(command_id)
        return [CommandEventRecord(at, CommandState(state), reason) for at, state, reason in steps]

    async def wait(self, command_id: int, timeout: float) -> CommandRecord:
        """The record once the command is finished. Raises TimeoutError after `timeout`
        seconds on the manager's clock."""
        event = asyncio.Event()
        self._waiters[command_id].append(event)
        try:

            async def finished() -> CommandRecord:
                while True:
                    record = await self.get(command_id)
                    ended = self._final.get(command_id)
                    if ended is not None and record.state not in TERMINAL:
                        # the log could not take the end: the run's own memory is the truth
                        state, reason, readback = ended
                        return replace(record, state=state, reason=reason, readback=readback)
                    if record.state in TERMINAL:
                        return record
                    event.clear()
                    await event.wait()

            return await within(self._clock, finished(), timeout)
        finally:
            self._waiters[command_id].remove(event)
            if not self._waiters[command_id]:
                del self._waiters[command_id]

    def _notify(self, command_id: int) -> None:
        for event in self._waiters.get(command_id, ()):
            event.set()

    # --- upkeep ---------------------------------------------------------------------------

    @property
    def available(self) -> bool:
        return self._available

    async def prune(self) -> int:
        """Delete finished commands older than `keep_days` (at most 500 rows), and forget the
        identifiers whose deduplication window has ended."""
        self._book.prune(self._clock.monotonic())
        if self._db is None:
            return 0
        cutoff = iso(self._clock.utc_now() - timedelta(days=self._settings.keep_days))
        return await self._db.call(lambda conn: prune(conn, before=cutoff))

    async def reconcile(self) -> int:
        """Mark commands of unknown outcome as reconciled. A button has no value to compare
        with: it is closed at once (`not_checkable`), whether or not it can be written now.
        Any other command is compared with what its entity reads now (`reconciled_match`
        inside the tolerance of the write point, else `reconciled_differs`); it stays open
        while the entity has no valid value read since the start or while its write point is
        blocked (the tolerance is the point's). Nothing is ever sent. Returns how many
        commands were reconciled."""
        if self._db is None or not self._available:
            return 0
        db = self._db
        done = 0
        last = 0
        while page := await db.call(
            lambda conn, after=last: unknown_unreconciled(conn, after=after)
        ):
            last = page[-1][0]
            for command_id, entity_id, setpoint in page:
                reason = self._verdict_on_unknown(entity_id, setpoint)
                if reason is None:
                    continue
                at = iso(self._clock.utc_now())
                try:
                    await db.call(
                        lambda conn, i=command_id, r=reason, t=at: mark_reconciled(
                            conn, i, at=t, reason=r
                        )
                    )
                except sqlite3.IntegrityError:
                    continue  # another run was faster; it counted the command
                done += 1
                self._unknown = max(0, self._unknown - 1)
        return done

    def _verdict_on_unknown(self, entity_id: str, setpoint: str) -> str | None:
        """The reason a command of unknown outcome is reconciled with, or None while it has
        to stay open."""
        # the type comes from the registry: a write target is missing while control is off
        if self._entity_type is not None and self._entity_type(entity_id) is EntityType.BUTTON:
            return "not_checkable"
        target = self._targets.write_target(entity_id)
        if target is None and self._targets.is_gone(entity_id):
            return "entity_gone"  # nothing will ever tell what became of it
        if self._current_value is None:
            return None
        current = self._current_value(entity_id)
        if target is None or current is None:
            return None
        try:
            wanted = Decimal(setpoint)
        except ArithmeticError:
            return None
        inside = within_tolerance(current, wanted, target.write_point.tolerance)
        return "reconciled_match" if inside else "reconciled_differs"

    async def run(self) -> None:
        """Prune once an hour and reconcile, for the supervised state group. Never ends by
        itself."""
        await asyncio.gather(self._prune_loop(), self._reconcile_loop())

    async def _prune_loop(self) -> None:
        while True:
            await self._clock.sleep(PRUNE_INTERVAL_SECONDS)
            try:
                await self.prune()
            except (sqlite3.Error, OSError) as error:
                log.warning("command log pruning failed: %s", type(error).__name__)

    async def _reconcile_loop(self) -> None:
        await self._clock.sleep(RECONCILE_FIRST_SECONDS)
        while True:
            try:
                await self.reconcile()
            except (sqlite3.Error, OSError) as error:
                log.warning("command reconciliation failed: %s", type(error).__name__)
            await self._clock.sleep(self._settings.reconcile_seconds)

    # --- health ---------------------------------------------------------------------------

    def status(self) -> dict[str, object]:
        return {
            "available": self._available,
            "recovered": dict(self._recovered),
            "states": dict(self._states),
            "rejections": dict(self._rejections),
            "submitted": {
                "api": self._submitted["api"],
                "internal": self._submitted["internal"],
            },
            "unknown": self._unknown,
            "oldest_open": min(self._open.values(), default=None),
            "control": self._control_status(),
        }

    def _control_status(self) -> dict[str, object]:
        # without a source of this state (not connected, diagnose mode) everything is off
        state: Mapping[str, object] = (
            {"active": False, "allowed_outputs": 0, "locked_outputs": 0}
            if self._control_state is None
            else self._control_state()
        )
        return {
            "active": state["active"],
            "allowed_outputs": state["allowed_outputs"],
            "locked_outputs": state["locked_outputs"],
            # `control.devices` releases nothing any more: counted so nobody relies on it
            "legacy_devices": len(self._settings.devices),
            "executor": self._executor is not None,
        }


def _lost(logging_stop: asyncio.Task[Submission]) -> bool:
    """Whether the logging of a stop ended without an answer: `stop` gave it up, or the
    database is closed (a RuntimeError). Anything else stays an error."""
    if logging_stop.cancelled():
        return True
    return isinstance(logging_stop.exception(), RuntimeError)


def _record(row) -> CommandRecord:
    return CommandRecord(
        id=row.id,
        key=row.key,
        entity_id=row.entity_id,
        setpoint=Decimal(row.setpoint),
        origin=Origin(row.origin),
        state=CommandState(row.state),
        reason=row.reason,
        readback=None if row.readback is None else Decimal(row.readback),
        duplicates=row.duplicates,
        created_at=row.created_at,
        actor=row.actor,
    )


def _parse(text: str) -> datetime:
    return datetime.fromisoformat(text)

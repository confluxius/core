"""Interval scheduler: one task per (instance, read group), a fixed grid on the monotonic clock
(decisions D15, D16, D17).

Plugin code runs in two places: the reader (`plan`, `read`) and `postprocess`. Neither may stop
a run's siblings, so every run contains its own failures, SystemExit included. Nothing in a log
carries exception text, raw data or values: only codes and exception type names.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta, tzinfo
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal, Protocol
from urllib.parse import quote

from confluxius.core.clock import CANCEL_GRACE, Clock, SystemClock, abandon, wait_tasks
from confluxius.core.loadcheck import GroupLoad, LoadMonitor, run_estimate
from confluxius.core.log_subject import SUBJECT
from confluxius.core.processing import Outcome, evaluate_group, references, width
from confluxius.core.processing.levels import LevelWatch
from confluxius.core.readplan import PlannedGroup, shortest_every
from confluxius.core.schedule import (
    At,
    Due,
    EntityIs,
    Every,
    Schedule,
    ScheduleSet,
    SunEvent,
    SunUp,
    Window,
    condition_holds,
    next_due,
    with_night,
)
from confluxius.plugin_api import CommunicationError, Connection, Priority
from confluxius.plugin_api.contracts import ReadGroup, Value
from confluxius.plugin_api.profile import DeviceProfile, ProfileVariant
from confluxius.plugin_api.reading import PointAddress, PointReader, Raw, ReadRequest, ReadSplit
from confluxius.plugin_api.vocabulary import Flag, Quality

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from confluxius.core.suncalendar import SunCalendar

WAIT_STEP = 10.0  # seconds a group sleeps at most before it looks at the time again
IDLE_RECHECK = 3600.0  # a group with nothing due looks again after this long
SPREAD_WITHOUT_EVERY = 60.0  # the spread of groups with only clock or sun triggers
WALL_TOLERANCE = timedelta(seconds=0.5)
LAST_CLOCK_SLACK = timedelta(hours=12)  # a jump back beyond this forgets the last clock run
RATE_MINUTES = 10  # pushed values: the rate is the mean over this many minutes
DURATION_ALPHA = 0.2  # weight of the newest run in the moving mean of the duration
ENTITY_GRACE = 300.0  # seconds after the start before a never published entity is reported
SERVE_RETRY = 60.0  # seconds a group pauses after a failure around its run

READER_FAILED = "reader_failed"  # a reader raised something other than CommunicationError
PROCESSING_FAILED = "processing_failed"  # evaluation or publishing failed (a bug, not a device)
UNAVAILABLE_AFTER_FAILED_RUNS = 3  # in a row without a point before it turns unavailable
_NOT_A_DEVICE_FAILURE = (READER_FAILED, PROCESSING_FAILED, "transaction_limit")
_ALLOWED_RESULTS = (Decimal, bool, str)


@dataclass(frozen=True, slots=True)
class NightMode:
    """A device that sleeps at night: while it sleeps, its `every` triggers run at least
    `interval` apart at night (0: not at all). An answer at night wakes it, a timeout or a
    blocked device sends it back to sleep."""

    night: SunUp
    day: SunUp
    interval: float


SLEEP_CODES = ("response_timeout", "device_blocked")


@dataclass(frozen=True, slots=True)
class ReadJob:
    """Everything one run of a read group needs."""

    instance: str
    device_key: str
    device_uid: str
    group: PlannedGroup
    profile: DeviceProfile
    variant: ProfileVariant
    connection: Connection
    reader: PointReader
    # key, point, value, measured at, quality[, flags]: flags are passed only when there are any
    publish: Callable[..., bool]
    postprocess: Callable[[str, Mapping[str, Value]], Value] | None
    offline_expected: Callable[[], bool] | None = None
    night: NightMode | None = None
    resource: str | None = None  # the resource the group reads from, for the load check
    min_pause: float = 0.0  # the device's pause between two requests, for the load check
    read_groups: tuple[ReadGroup, ...] = ()  # the groups before planning, for draft estimates
    # what the plugin setting `interval_seconds` said when they were made; None: it has none
    interval_setting: float | None = None


def run_pause(job: ReadJob, requests: int) -> float:
    """Seconds the device pauses in one run: once per transaction."""
    return job.min_pause * (min(requests, 1) if job.group.contiguous else requests)


@dataclass(frozen=True)
class GroupBasis:
    """A running job with a resource and the moving mean of its successful runs."""

    job: ReadJob
    mean_duration: float | None


@dataclass(frozen=True, slots=True)
class JobStats:
    runs: int
    skipped: int
    errors: int
    postprocess_errors: int
    last_duration: float | None
    last_error: str | None
    expected_offline_failures: int = 0
    condition_skipped: int = 0  # runs left out because an entity condition did not hold
    next_run: datetime | None = None
    active_schedule: Schedule | None = None  # the schedule of the last run
    night: Literal["awake", "asleep"] | None = None  # at night, for a device with a night mode
    schedules: ScheduleSet = frozenset()  # the group's schedules (its interval if none)
    rate_per_minute: float | None = None  # pushed values: mean over the last ten minutes


@dataclass(frozen=True, slots=True)
class RequestOutcome:
    """What became of one request of a run. `result` is `ok`, `empty` (the reader returned
    nothing for its points), `split`, the code of the `CommunicationError`, `reader_failed`
    or `not_tried` (the run ended before it)."""

    key: str
    points: tuple[str, ...]
    result: str


REQUEST_OK = "ok"
REQUEST_EMPTY = "empty"
REQUEST_SPLIT = "split"
REQUEST_NOT_TRIED = "not_tried"


@dataclass(frozen=True, slots=True)
class LastRun:
    """One finished run. `error_type` is the exception type name behind `reader_failed` or
    `processing_failed`; `postprocess_failures` maps a point to the type that made its
    postprocess fail. Neither carries exception text."""

    group: str
    started_at: datetime
    duration_seconds: float
    error: str | None
    points: Mapping[str, tuple[Raw | None, Outcome]]
    error_type: str | None = None
    postprocess_failures: Mapping[str, str] = field(default_factory=dict)
    bus_seconds: float | None = None  # time inside transactions, without waiting for the bus
    requests: tuple[RequestOutcome, ...] = ()


def postprocess_failed_points(run: LastRun) -> set[str]:
    """The points whose postprocess failed in `run`: those with a recorded failure and those
    whose outcome says so (one rule for the scheduler and the probe)."""
    failed = set(run.postprocess_failures)
    for point, (_, outcome) in run.points.items():
        if outcome.reason == "postprocess_failed":
            failed.add(point)
    return failed


def point_addresses(
    profile: DeviceProfile, variant: ProfileVariant, names: Iterable[str]
) -> list[PointAddress]:
    """The addresses of the named points in a variant; points without address or decoding are
    left out (nothing to read; the chain would call them undecodable)."""
    addresses = []
    for name in names:
        decode = profile.points[name].stages.get("decode")
        address = variant.points.get(name)
        if decode is None or address is None:
            continue
        addresses.append(
            PointAddress(
                point=name,
                address=address,
                width=width(variant.addressing, decode, address),
                decode_type=decode["type"],
            )
        )
    return addresses


def reader_options(variant: ProfileVariant) -> dict[str, Any]:
    """The options a reader plans with: those of the variant plus its read-together lists."""
    return {
        **variant.options,
        "read_together": variant.read_together,
        "no_read_together": variant.no_read_together,
    }


def plan_requests(job: ReadJob) -> list[ReadRequest]:
    """Ask the reader for the requests of the job's group. Raises what the reader raises."""
    addresses = point_addresses(job.profile, job.variant, job.group.points)
    return job.reader.plan(addresses, reader_options(job.variant))


@dataclass(frozen=True, slots=True)
class ProfileRuns:
    """What one instance reads of a device: the profile it evaluates with, the last run of each
    group and the groups that have not run yet."""

    instance: str
    profile: DeviceProfile
    variant: ProfileVariant
    runs: tuple[tuple[LastRun, JobStats], ...]
    waiting: tuple[str, ...]


class _Failure(Exception):
    """Carries the code and type name of a failed read out of the transaction."""

    def __init__(self, code: str, type_name: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.type_name = type_name


class _Run:
    """The state of one run: what was read, what was published, what failed in postprocess."""

    def __init__(
        self,
        job: ReadJob,
        clock: Clock,
        last_valid: MutableMapping[str, Value],
        levels: LevelWatch,
    ) -> None:
        self.job = job
        self.clock = clock
        self.last_valid = last_valid
        self.levels = levels
        self.raws: dict[str, Raw] = {}
        self.bus_seconds = 0.0
        self.points: dict[str, tuple[Raw | None, Outcome]] = {}
        self.postprocess_failures: dict[str, str] = {}
        self.requests: list[RequestOutcome] = []
        self._postprocessed = {
            name for name in job.group.points if job.profile.points[name].stages.get("postprocess")
        }

    def record(self, request: ReadRequest, result: str) -> None:
        self.requests.append(RequestOutcome(request.key, tuple(request.points), result))

    def outcomes(self, planned: Sequence[ReadRequest]) -> tuple[RequestOutcome, ...]:
        """What was recorded, followed by the planned requests the run never reached."""
        reached = {outcome.key for outcome in self.requests}
        missed = (
            RequestOutcome(request.key, tuple(request.points), REQUEST_NOT_TRIED)
            for request in planned
            if request.key not in reached
        )
        return (*self.requests, *missed)

    def take(self, raws: Mapping[str, Raw]) -> None:
        for name, raw in raws.items():
            if name in self.job.group.points:  # a reader may not hand out foreign points
                self.raws[name] = raw
        self._evaluate(None, self.clock.utc_now(), include_postprocessed=False)

    def finish(self) -> None:
        """After the last request: points with `postprocess` see the values of the whole group."""
        if self._postprocessed:
            self._evaluate(self._guarded_postprocess, self.clock.utc_now(), True)

    def _unpublished(self) -> dict[str, Raw]:
        """The raws of the points without an outcome so far and of all they refer to, without
        those with `postprocess`."""
        points = self.job.profile.points
        waiting = [n for n in self.raws if n not in self.points and n not in self._postprocessed]
        needed: set[str] = set()
        while waiting:
            name = waiting.pop()
            if name not in needed and name in self.raws:
                needed.add(name)
                waiting.extend(references(points[name].stages))
        needed -= self._postprocessed
        return {name: raw for name, raw in self.raws.items() if name in needed}

    def _guarded_postprocess(self, point: str, values: Mapping[str, Value]) -> Value:
        """Plugin code: its exception, SystemExit included, becomes an ordinary failure of this
        point; only the type is kept."""
        postprocess = self.job.postprocess
        if postprocess is None:  # no hook: the point cannot be computed
            self.postprocess_failures[point] = "no_postprocess"
            raise RuntimeError from None
        try:
            result = postprocess(point, values)
        except (Exception, SystemExit) as error:  # noqa: BLE001 - plugin code
            self.postprocess_failures[point] = type(error).__name__
            raise RuntimeError from None
        if result is not None and not isinstance(result, _ALLOWED_RESULTS):
            self.postprocess_failures[point] = type(result).__name__
        return result

    def _evaluate(
        self,
        postprocess: Callable[[str, Mapping[str, Value]], Value] | None,
        at: datetime,
        include_postprocessed: bool,
    ) -> None:
        # a postprocess sees the values of the whole group, a request only needs its news
        raws = self.raws if include_postprocessed else self._unpublished()
        outcomes = evaluate_group(
            self.job.profile,
            self.job.variant,
            raws,
            last_valid=self.last_valid,
            postprocess=postprocess,
        )
        for name, outcome in outcomes.items():
            if name in self.points:
                continue  # published by an earlier request
            self.points[name] = (self.raws.get(name), outcome)
            self._learn(name, outcome)
            if name in self.job.group.publish:
                self.job.publish(self.job.device_key, name, outcome.value, at, outcome.quality)

    def _learn(self, name: str, outcome: Outcome) -> None:
        spec = self.job.profile.points[name].stages.get("plausible")
        if self.levels.learn(self.last_valid, name, outcome, spec, self.clock.monotonic()):
            log.warning("read %s/%s: new level of %s", self.job.instance, self.job.group.name, name)


async def run_once(
    job: ReadJob,
    *,
    priority: Priority = Priority.SCHEDULED,
    clock: Clock | None = None,
    requests: Sequence[ReadRequest] | None = None,
    last_valid: MutableMapping[str, Value] | None = None,
    levels: LevelWatch | None = None,
) -> LastRun:
    """One complete run of a job, without grid and without counters.

    Reads the requests one after the other, each in a transaction of its own (all in one for a
    contiguous group), and publishes every point whose references are read as soon as its
    request is through, stamped with the time of that request. Points with `postprocess` follow
    after the last request. A reader may answer a request with `ReadSplit`; its follow-up requests
    run in transactions of their own (in the same one for a contiguous group). `requests` are the planned requests (planned here if not given);
    `last_valid` is the memory of the last valid values (D17) and `levels` what ends one of them,
    both kept by the caller between runs.

    A failure of the run is returned in `LastRun.error`, never raised: a CommunicationError by
    its code, other failures of reader or plugin code as `reader_failed`. Only cancellation and
    KeyboardInterrupt propagate."""
    clock = clock or SystemClock()
    memory: MutableMapping[str, Value] = {} if last_valid is None else last_valid
    started_at = clock.utc_now()
    started = clock.monotonic()
    run = _Run(job, clock, memory, LevelWatch() if levels is None else levels)
    error: str | None = None
    error_type: str | None = None
    try:
        planned = plan_requests(job) if requests is None else requests
    except (Exception, SystemExit) as failure:  # noqa: BLE001 - plugin code
        planned = []
        error, error_type = READER_FAILED, type(failure).__name__
    if error is None:
        try:
            partial = await _read_all(job, planned, run, priority)
            run.finish()
            error = partial
        except _Failure as failure:
            error, error_type = failure.code, failure.type_name
        except (Exception, SystemExit) as failure:  # noqa: BLE001 - evaluation or publishing
            error, error_type = PROCESSING_FAILED, type(failure).__name__
    return LastRun(
        group=job.group.name,
        started_at=started_at,
        duration_seconds=clock.monotonic() - started,
        error=error,
        points=dict(run.points),
        error_type=error_type,
        postprocess_failures=dict(run.postprocess_failures),
        bus_seconds=run.bus_seconds,
        requests=run.outcomes(planned),
    )


@asynccontextmanager
async def _held(job: ReadJob, run: _Run, priority: Priority, **options: bool) -> Any:
    """A transaction of the job's connection; the time inside it counts as bus time."""
    subject = SUBJECT.set(f"{job.instance}/{job.group.name}")
    try:
        async with job.connection.transaction(priority, **options) as client:
            entered = run.clock.monotonic()
            try:
                yield client
            finally:
                run.bus_seconds += run.clock.monotonic() - entered
    finally:
        SUBJECT.reset(subject)


async def _read_follow(
    job: ReadJob, client: Any, follow: tuple[ReadRequest, ...], run: _Run
) -> str | None:
    """Read the follow-up requests of a split; a code when the transaction budget ran out."""
    try:
        for part in follow:
            await _read_one(job, client, part, run, split=False)
    except CommunicationError as error:
        if error.code != "transaction_limit":
            raise
        # the budget of the transaction is used up: what was read stays,
        # the rest of the run is missing
        return error.code
    return None


async def _read_contiguous(
    job: ReadJob, requests: Sequence[ReadRequest], run: _Run, priority: Priority
) -> str | None:
    async with _held(job, run, priority, contiguous=True) as client:
        for request in requests:
            follow = await _read_one(job, client, request, run, split=True)
            code = await _read_follow(job, client, follow, run)
            if code is not None:
                return code
    return None


async def _read_separately(
    job: ReadJob, requests: Sequence[ReadRequest], run: _Run, priority: Priority
) -> None:
    for request in requests:
        async with _held(job, run, priority) as client:
            # a split is no failure: it is caught inside, so the transaction completes
            follow = await _read_one(job, client, request, run, split=True)
        for part in follow:
            async with _held(job, run, priority) as client:
                await _read_one(job, client, part, run, split=False)


async def _read_all(
    job: ReadJob, requests: Sequence[ReadRequest], run: _Run, priority: Priority
) -> str | None:
    """Read all requests; returns a code if the run could only be completed in part."""
    try:
        if job.group.contiguous:
            return await _read_contiguous(job, requests, run, priority)
        await _read_separately(job, requests, run, priority)
    except CommunicationError as error:
        raise _Failure(error.code) from None
    return None


async def _read_one(
    job: ReadJob, client: Any, request: ReadRequest, run: _Run, *, split: bool
) -> tuple[ReadRequest, ...]:
    """Read one request; the follow-up requests of a `ReadSplit` come back (only one level)."""
    try:
        raws = await job.reader.read(client, request)
    except CommunicationError as error:
        run.record(request, error.code)
        raise
    except ReadSplit as parts:
        if not split:
            run.record(request, READER_FAILED)
            raise _Failure(READER_FAILED, type(parts).__name__) from None
        run.record(request, REQUEST_SPLIT)
        return parts.requests
    except (Exception, SystemExit) as failure:  # noqa: BLE001 - plugin code
        run.record(request, READER_FAILED)
        raise _Failure(READER_FAILED, type(failure).__name__) from None
    run.record(request, REQUEST_OK if raws or not request.points else REQUEST_EMPTY)
    run.take(raws)
    return ()


class _Task:
    """The scheduler's record of one job."""

    def __init__(self, job: ReadJob, requests: list[ReadRequest], order: int) -> None:
        self.job = job
        self.requests = requests
        self.order = order
        self.runs = 0
        self.skipped = 0
        self.errors = 0
        self.expected_offline_failures = 0
        self.postprocess_errors = 0
        self.last_duration: float | None = None
        self.last_error: str | None = None
        self.last_run: LastRun | None = None
        self.last_valid: dict[str, Value] = {}
        self.levels = LevelWatch()
        self.missed: dict[str, int] = {}  # point -> failed runs in a row that lacked it
        self.logged_errors: set[str] = set()
        self.logged_points: set[str] = set()
        self.serve_failures: set[str] = set()  # types of failures around a run, logged once
        self.active = True
        self.task: asyncio.Task[None] | None = None
        self.condition_skipped = 0
        self.last_due: datetime | None = None  # wall time the last run was due
        self.last_due_mono: float | None = None  # the same moment on the monotonic clock
        # the latest clock or sun run: a clock time that ran is not repeated after a jump back,
        # whatever other trigger of the group ran in between
        self.last_clock: datetime | None = None
        self.unknown_entities: set[str] = set()  # entity conditions already warned about
        self.next_run: datetime | None = None
        self.active_schedule: Schedule | None = None
        self.counted_after: float | None = None  # the run whose missed points are counted
        self.generation = 0  # raised when the time changed: the due time is computed again
        self.unplannable = False  # logged once: the schedules need what the scheduler lacks
        self.mean_duration: float | None = None  # moving mean of successful runs
        self.awake = False  # night mode: the device answered at night
        self.at_night = False  # night mode: it was night when the group was last planned
        self.first = 0  # which of `requests` the next run begins with

    def turn(self) -> list[ReadRequest]:
        """The requests in the order of the next run. A contiguous group is one picture of the
        device and always read from the front."""
        if self.job.group.contiguous:
            return self.requests
        return self.requests[self.first :] + self.requests[: self.first]

    def pass_turn(self, last: LastRun) -> None:
        """A run ends at the first request that fails. The next one begins behind it, or on a
        weak line the last requests would never have their turn; not with the failed one, or one
        that never works would keep all others away. After a complete run it is the front again."""
        if last.error is None:
            self.first = 0
            return
        tried = {r.key for r in last.requests if r.result != REQUEST_NOT_TRIED}
        done = sum(request.key in tried for request in self.requests)
        if done:
            self.first = (self.first + done) % len(self.requests)

    def _night_state(self) -> str | None:
        if not self.at_night:
            return None
        return "awake" if self.awake else "asleep"

    def stats(self) -> JobStats:
        return JobStats(
            runs=self.runs,
            skipped=self.skipped,
            errors=self.errors,
            postprocess_errors=self.postprocess_errors,
            last_duration=self.last_duration,
            last_error=self.last_error,
            expected_offline_failures=self.expected_offline_failures,
            condition_skipped=self.condition_skipped,
            next_run=self.next_run,
            active_schedule=self.active_schedule,
            night=self._night_state(),
            schedules=self.job.group.schedules
            or frozenset({Schedule(Every(float(self.job.group.interval_seconds)))}),
        )


class _PushRecord:
    """The last run of one group of values a plugin pushed, with its counters."""

    def __init__(self) -> None:
        self.run: LastRun | None = None
        self.runs = 0
        self.errors = 0
        self.minutes: dict[int, int] = {}  # pushes per minute of the monotonic clock, last ten
        self.first_minute: int | None = None

    def count(self, now: float) -> None:
        minute = int(now // 60)
        if self.first_minute is None:
            self.first_minute = minute
        self.minutes[minute] = self.minutes.get(minute, 0) + 1
        for old in [m for m in self.minutes if m <= minute - RATE_MINUTES]:
            del self.minutes[old]

    def rate(self, now: float) -> float | None:
        """Pushes per minute over the minutes begun since the first push, at most ten."""
        if self.first_minute is None:
            return None
        minute = int(now // 60)
        recent = sum(n for m, n in self.minutes.items() if m > minute - RATE_MINUTES)
        return recent / min(RATE_MINUTES, minute - self.first_minute + 1)

    def stats(self, now: float) -> JobStats:
        last = self.run
        return JobStats(
            runs=self.runs,
            skipped=0,
            errors=self.errors,
            postprocess_errors=0,
            last_duration=None if last is None else last.duration_seconds,
            last_error=None if last is None else last.error,
            rate_per_minute=self.rate(now),
        )


class TimeSource(Protocol):
    """Whether the wall clock can be trusted, and a notice when it jumped or became trusted."""

    @property
    def trusted(self) -> bool: ...

    def subscribe(self, callback: Callable[[float], None]) -> None: ...


class Scheduler:
    """Runs read jobs by their schedules. Jobs may be added before and while `run()` is running.

    Each group waits for the due time `next_due` gives. `every` triggers keep their pace on the
    monotonic clock; clock times and the sun follow the wall clock in the configured zone."""

    def __init__(
        self,
        clock: Clock,
        *,
        stagger_seconds: float = 0.5,
        calendar: SunCalendar | None = None,
        zone: tzinfo | None = None,
        state_of: Callable[[str], Any] | None = None,
        time: TimeSource | None = None,
        load: LoadMonitor | None = None,
    ) -> None:
        self._clock = clock
        self._stagger = stagger_seconds
        self._calendar: SunCalendar | None = None
        self._zone: tzinfo | None = None
        self._take_place(calendar, zone)
        self._state_of = state_of
        self._time = time
        self._load = load
        self._started: float | None = None  # monotonic start of run()
        if time is not None:
            time.subscribe(self._time_changed)
        self._tasks: dict[tuple[str, str], _Task] = {}
        self._counter = 0
        self._running = False
        self._pushed: dict[tuple[str, str, str], _PushRecord] = {}  # (instance, device, group)

    def set_place(self, calendar: SunCalendar | None, zone: tzinfo | None) -> None:
        """Take a new place while running: every group plans its next run again, also one
        that could not be planned without the old place."""
        self._take_place(calendar, zone)
        for entry in self._tasks.values():
            entry.unplannable = False
            entry.at_night = False
            entry.generation += 1

    def _take_place(self, calendar: SunCalendar | None, zone: tzinfo | None) -> None:
        self._calendar = calendar
        self._zone = zone if zone is not None or calendar is None else calendar.zone

    def add(self, job: ReadJob) -> None:
        """Register a job. The reader plans once, here; if that fails the job is not added."""
        label = f"{job.instance}/{job.group.name}"
        try:
            requests = plan_requests(job)
        except (Exception, SystemExit) as error:  # noqa: BLE001 - plugin code
            log.warning("read %s not planned: %s", label, type(error).__name__)
            return
        self._insert(job, requests)

    def replace(self, instance: str, jobs: Sequence[ReadJob]) -> bool:
        """Swap all jobs of an instance for `jobs`. All are planned first: if the reader fails
        for one, nothing changes (the old jobs keep running), a warning with the type name is
        logged and the result is False."""
        try:
            planned = [(job, plan_requests(job)) for job in jobs]
        except (Exception, SystemExit) as error:  # noqa: BLE001 - plugin code
            log.warning("read plan of %s not replaced: %s", instance, type(error).__name__)
            return False
        for key in [key for key in self._tasks if key[0] == instance]:
            self._end(self._tasks.pop(key))
        for pushed in [key for key in self._pushed if key[0] == instance]:
            del self._pushed[pushed]
        for job, requests in planned:
            self._insert(job, requests)
        return True

    def _insert(self, job: ReadJob, requests: list[ReadRequest]) -> None:
        _warn_self_condition(job)
        key = (job.instance, job.group.name)
        previous = self._tasks.pop(key, None)
        if previous is not None:
            self._end(previous)
        task = _Task(job, requests, self._counter)
        self._counter += 1
        self._tasks[key] = task
        if self._running:
            self._launch(task)
        self._check_load()

    def remove(self, instance: str) -> None:
        """Cancel the jobs of an instance and forget them. Does not wait: a removed job is not
        tracked, so a reader that swallows its cancellation may still publish until the plugin's
        context is closed (`plugin.stop()` returns before that is guaranteed).

        A job cancelled inside a transaction gives its slot back on the way out (the session
        releases it in a `finally`), so the resource is free for the next job as soon as the
        cancelled task has run once; the job no longer publishes or starts another run."""
        for key in [key for key in self._tasks if key[0] == instance]:
            self._end(self._tasks.pop(key))
        for pushed in [key for key in self._pushed if key[0] == instance]:
            del self._pushed[pushed]
        self._check_load()

    async def run(self) -> None:
        """Serve the jobs until cancelled; ends promptly even if a read hangs."""
        self._running = True
        self._started = self._clock.monotonic()
        for task in self._tasks.values():
            if task.task is None:
                self._launch(task)
        try:
            await asyncio.Event().wait()
        finally:
            self._running = False
            tasks = [t.task for t in self._tasks.values() if t.task is not None]
            for entry in self._tasks.values():
                entry.active = False
            for running in tasks:
                running.cancel()
            for hung in await wait_tasks(self._clock, tasks, CANCEL_GRACE):
                abandon(hung, "read job")
            for entry in self._tasks.values():
                entry.task = None

    def stats(self, instance: str) -> dict[str, JobStats]:
        return {key[1]: t.stats() for key, t in self._tasks.items() if key[0] == instance}

    def all_stats(self) -> dict[str, dict[str, JobStats]]:
        result: dict[str, dict[str, JobStats]] = {}
        for (instance, group), task in self._tasks.items():
            result.setdefault(instance, {})[group] = task.stats()
        return result

    def jobs(self, instance: str) -> list[ReadJob]:
        """The planned jobs of an instance, in the order they were added."""
        return [t.job for key, t in self._tasks.items() if key[0] == instance]

    def record_push(self, instance: str, device_uid: str, run: LastRun) -> None:
        """Keep a run of values a plugin pushed itself (not read by a job): the last one per
        (device, group), counted like a job's runs. Raises ValueError if a read job of the
        device already has that group name."""
        if any(
            t.job.device_uid == device_uid and t.job.group.name == run.group
            for t in self._tasks.values()
        ):
            raise ValueError("group_conflict")
        record = self._pushed.setdefault((instance, device_uid, run.group), _PushRecord())
        record.run = run
        record.runs += 1
        record.count(self._clock.monotonic())
        if run.error is not None:
            record.errors += 1

    def push_runs(self, instance: str) -> list[LastRun]:
        return [r.run for key, r in self._pushed.items() if key[0] == instance and r.run]

    def last_runs(self, instance: str) -> list[LastRun]:
        return [t.last_run for key, t in self._tasks.items() if key[0] == instance and t.last_run]

    def last_runs_for_device(self, device_uid: str) -> list[LastRun]:
        """The last run of each read group of a device, in the order the groups were added,
        followed by the last run of each group of pushed values."""
        runs = [
            t.last_run
            for t in self._tasks.values()
            if t.job.device_uid == device_uid and t.last_run
        ]
        runs += [r.run for key, r in self._pushed.items() if key[1] == device_uid and r.run]
        return runs

    def diagnostics_for_device(self, device_uid: str) -> list[tuple[LastRun, JobStats]]:
        """The last run of each group of a device with the counters of that same group (two
        instances may read the same device with groups of the same name), in the order of
        `last_runs_for_device`."""
        pairs = [
            (t.last_run, t.stats())
            for t in self._tasks.values()
            if t.job.device_uid == device_uid and t.last_run
        ]
        now = self._clock.monotonic()
        pairs += [
            (r.run, r.stats(now))
            for key, r in self._pushed.items()
            if key[1] == device_uid and r.run
        ]
        return pairs

    def profile_runs_for_device(self, device_uid: str) -> list[ProfileRuns]:
        """One entry per instance that reads the device by a profile; pushed values are not
        among them."""
        by_instance: dict[str, list[_Task]] = {}
        for task in self._tasks.values():
            if task.job.device_uid == device_uid:
                by_instance.setdefault(task.job.instance, []).append(task)
        return [
            ProfileRuns(
                instance=instance,
                profile=tasks[0].job.profile,
                variant=tasks[0].job.variant,
                runs=tuple((t.last_run, t.stats()) for t in tasks if t.last_run),
                waiting=tuple(t.job.group.name for t in tasks if not t.last_run),
            )
            for instance, tasks in by_instance.items()
        ]

    def stats_for_device(self, device_uid: str) -> dict[str, JobStats]:
        stats = {
            t.job.group.name: t.stats()
            for t in self._tasks.values()
            if t.job.device_uid == device_uid
        }
        now = self._clock.monotonic()
        stats.update(
            {key[2]: r.stats(now) for key, r in self._pushed.items() if key[1] == device_uid}
        )
        return stats

    # --- internals ---------------------------------------------------------------------------

    def _end(self, entry: _Task) -> None:
        entry.active = False
        if entry.task is not None:
            entry.task.cancel()
            entry.task = None

    def _launch(self, entry: _Task) -> None:
        name = f"read:{entry.job.instance}/{entry.job.group.name}"
        entry.task = asyncio.create_task(self._serve(entry), name=name)

    def _time_changed(self, _delta: float) -> None:
        """The wall clock jumped or became trusted: every group computes its due time again.
        A last clock run far in the future (the clock went back by more than `LAST_CLOCK_SLACK`)
        no longer counts: it would hold back every `at` and `sun` run until then; a smaller
        step back must not repeat a run."""
        now = self._clock.utc_now()
        for entry in self._tasks.values():
            if entry.last_clock is not None and entry.last_clock > now + LAST_CLOCK_SLACK:
                entry.last_clock = now
            entry.generation += 1

    def _spread(self, entry: _Task) -> float:
        shortest = shortest_every(entry.job.group.schedules)
        return (entry.order * self._stagger) % (shortest if shortest else SPREAD_WITHOUT_EVERY)

    def _schedules(self, entry: _Task) -> ScheduleSet:
        schedules = self._schedules_by_day(entry)
        mode = entry.job.night
        if mode is None or self._calendar is None or not self._time_trusted:
            entry.at_night = False
            return schedules
        night = condition_holds(
            mode.night, self._clock.utc_now(), self._calendar, self._zone_or_utc
        )
        if night and not entry.at_night:
            # A new night: a device that answered last stays awake, any other sleeps until it answers.
            last = entry.last_run
            entry.awake = last is not None and last.error is None
        entry.at_night = night
        if night and entry.awake:
            return schedules
        return with_night(schedules, night=mode.night, day=mode.day, interval=mode.interval)

    @property
    def _zone_or_utc(self) -> tzinfo:
        return self._zone if self._zone is not None else UTC

    def _follow_device(self, entry: _Task) -> None:
        """Night mode: an answer at night wakes the group, a timeout sends it to sleep."""
        mode, last = entry.job.night, entry.last_run
        if mode is None or last is None or self._calendar is None or not self._time_trusted:
            return
        if not condition_holds(
            mode.night, self._clock.utc_now(), self._calendar, self._zone_or_utc
        ):
            return
        if last.error is None:
            entry.awake = True
        elif last.error in SLEEP_CODES:
            entry.awake = False

    def _plan(self, entry: _Task) -> tuple[Due, datetime, float] | None:
        """The next due run of a group: the due, its wall time and its monotonic time."""
        schedules = self._schedules(entry)
        missing = _missing_for(schedules, self._zone, self._calendar)
        if missing is not None:
            if not entry.unplannable:
                entry.unplannable = True
                log.warning(
                    "read %s/%s not scheduled: %s",
                    entry.job.instance,
                    entry.job.group.name,
                    missing,
                )
            return None
        now, mono = self._clock.utc_now(), self._clock.monotonic()
        last_interval = None
        if entry.last_due_mono is not None:
            last_interval = now - timedelta(seconds=mono - entry.last_due_mono)
        due = next_due(
            schedules,
            now=now,
            last=entry.last_clock,
            last_interval=last_interval,
            calendar=self._calendar,
            zone=self._zone_or_utc,
            time_trusted=self._time_trusted,
        )
        if due is None:
            return None
        at = due.at + timedelta(seconds=self._spread(entry)) if due.edge else due.at
        return due, at, mono + (at - now).total_seconds()

    async def _wait(self, entry: _Task, until: float, generation: int) -> bool:
        """Sleep until the monotonic time `until`; False if the group ended or the time
        changed on the way (the due time must be computed again)."""
        while True:
            delay = until - self._clock.monotonic()
            if delay <= 0:
                return entry.active and entry.generation == generation
            await self._clock.sleep(min(delay, WAIT_STEP))
            if not entry.active or entry.generation != generation:
                return False

    @staticmethod
    def _count_missed(entry: _Task, due: Due) -> None:
        if entry.last_due_mono is not None and entry.counted_after != entry.last_due_mono:
            entry.skipped += due.missed  # once, in the first plan after a run
            entry.counted_after = entry.last_due_mono

    @staticmethod
    def _mark_due(entry: _Task, due: Due, at: datetime, at_mono: float) -> None:
        entry.last_due, entry.last_due_mono = at, at_mono
        if isinstance(due.schedule.trigger, (At, SunEvent)):
            entry.last_clock = at if entry.last_clock is None else max(entry.last_clock, at)

    async def _serve(self, entry: _Task) -> None:
        """Serve one group until it ends. The run itself contains its failures; a failure
        around it (planning, conditions, counting) must not end the group either: it is logged
        once per type, and the group tries again after a pause."""
        while entry.active:
            try:
                await self._serve_once(entry)
            except Exception as error:  # noqa: BLE001 - nothing may end a group
                name = type(error).__name__
                if name not in entry.serve_failures:
                    entry.serve_failures.add(name)
                    log.warning(
                        "read %s/%s: scheduling failed: %s",
                        entry.job.instance,
                        entry.job.group.name,
                        name,
                    )
                entry.next_run = None
                await self._wait(entry, self._clock.monotonic() + SERVE_RETRY, entry.generation)

    async def _serve_once(self, entry: _Task) -> None:
        """Plan, wait for and run the next due run of a group (or give up on it)."""
        generation = entry.generation
        planned = self._plan(entry)
        if planned is None:
            entry.next_run = None
            await self._wait(entry, self._clock.monotonic() + IDLE_RECHECK, generation)
            return
        due, at, at_mono = planned
        self._count_missed(entry, due)
        entry.next_run = at
        if not await self._wait(entry, at_mono, generation):
            return
        if at - self._clock.utc_now() > WALL_TOLERANCE:
            return  # the wall clock went back unnoticed: not due yet
        self._mark_due(entry, due, at, at_mono)
        if not self._conditions_hold(entry, due.schedule):
            entry.condition_skipped += 1
            return
        entry.active_schedule = due.schedule
        entry.runs += 1
        await self._execute(entry)
        self._follow_device(entry)

    def _conditions_hold(self, entry: _Task, schedule: Schedule) -> bool:
        for condition in schedule.when:
            if isinstance(condition, EntityIs):
                state = None if self._state_of is None else self._state_of(condition.entity_uid)
                if state is None:
                    self._warn_unknown_entity(entry, condition.entity_uid)
                if not _matches(state, condition):
                    return False
        return True

    def _warn_unknown_entity(self, entry: _Task, uid: str) -> None:
        """An entity nobody published since the start grace: the condition never holds."""
        if uid in entry.unknown_entities or self._started is None:
            return
        if self._clock.monotonic() - self._started < ENTITY_GRACE:
            return
        entry.unknown_entities.add(uid)
        log.warning(
            "read %s/%s: schedule_entity_unknown %s", entry.job.instance, entry.job.group.name, uid
        )

    @property
    def _time_trusted(self) -> bool:
        return self._time is None or self._time.trusted

    async def _execute(self, entry: _Task) -> None:
        job = entry.job
        if not self._time_trusted:
            job = replace(job, publish=_uncertain(job.publish))
        try:
            last = await run_once(
                job,
                clock=self._clock,
                requests=entry.turn(),
                last_valid=entry.last_valid,
                levels=entry.levels,
            )
        except (Exception, SystemExit) as error:  # noqa: BLE001 - nothing may end the scheduler
            last = LastRun(
                group=job.group.name,
                started_at=self._clock.utc_now(),
                duration_seconds=0.0,
                error=PROCESSING_FAILED,
                points={},
                error_type=type(error).__name__,
            )
        if not entry.active:
            return  # removed while the run was ending: its result belongs to nobody
        self._count(entry, last)

    def _count(self, entry: _Task, last: LastRun) -> None:
        label = f"{entry.job.instance}/{entry.job.group.name}"
        entry.pass_turn(last)
        entry.last_run = last
        entry.last_duration = last.duration_seconds
        entry.last_error = last.error
        if last.error is None:
            entry.logged_errors.clear()
            busy = last.bus_seconds
            self._measure(entry, last.duration_seconds if busy is None else busy)
        elif self._expected_silence(entry, last):
            entry.expected_offline_failures += 1
        else:
            entry.errors += 1
            if last.error not in entry.logged_errors:
                entry.logged_errors.add(last.error)
                suffix = f" ({last.error_type})" if last.error_type else ""
                log.warning("read %s failed: %s%s", label, last.error, suffix)
        failed = postprocess_failed_points(last)
        self._track_availability(entry, last)
        entry.postprocess_errors += len(failed)
        entry.logged_points &= failed  # a point that works again may be reported again
        for point in sorted(failed - entry.logged_points):
            entry.logged_points.add(point)
            log.warning(
                "postprocess of %s/%s failed: %s",
                label,
                point,
                last.postprocess_failures.get(point, "invalid_result"),
            )

    def _measure(self, entry: _Task, seconds: float) -> None:
        """The moving mean of successful runs; the load check follows it."""
        mean = entry.mean_duration
        entry.mean_duration = seconds if mean is None else mean + DURATION_ALPHA * (seconds - mean)
        self._check_load()

    def load_basis(self) -> list[GroupBasis]:
        """All jobs that read from a resource, with their measured run duration."""
        return [
            GroupBasis(entry.job, entry.mean_duration)
            for entry in self._tasks.values()
            if entry.job.resource is not None
        ]

    def _check_load(self) -> None:
        """Hand the load of every group with a resource to the monitor. Planned by `schedules`,
        not by their night form."""
        if self._load is None:
            return
        groups = []
        for entry in self._tasks.values():
            job = entry.job
            if job.resource is None:
                continue
            seconds = entry.mean_duration
            if seconds is None:
                info = self._load.info(job.resource)
                if info is None:
                    continue  # a kind that is not checked
                seconds = run_estimate(info, len(entry.requests))
            groups.append(
                GroupLoad(
                    job.resource,
                    job.instance,
                    job.group.name,
                    shortest_every(self._schedules_by_day(entry)),
                    seconds,
                    run_pause(job, len(entry.requests)),
                )
            )
        self._load.update(groups)

    def _schedules_by_day(self, entry: _Task) -> ScheduleSet:
        group = entry.job.group
        return group.schedules or frozenset({Schedule(Every(float(group.interval_seconds)))})

    def _expected_silence(self, entry: _Task, last: LastRun) -> bool:
        """A device that is expected to be silent (night) is not a read error. The rule is plugin
        adjacent code and `_count` runs outside the guard of `_execute`: it may not raise. Before
        the time can be trusted, there is no night."""
        check = entry.job.offline_expected
        if check is None or last.error not in SLEEP_CODES or not self._time_trusted:
            return False
        try:
            return bool(check())
        except Exception:  # noqa: BLE001 - a failing rule counts as "not expected"
            return False

    def _track_availability(self, entry: _Task, last: LastRun) -> None:
        """A series of failed runs turns the published points they lack unavailable, once per
        series. A device can answer some requests of a run and not others: a point that was read
        counts as answered even if its run failed."""
        if last.error is None:
            entry.missed.clear()
            return
        for point in last.points:
            entry.missed.pop(point, None)
        if last.error in _NOT_A_DEVICE_FAILURE:
            return  # neither proves nor refutes that the device answers
        lost = []
        for point in entry.job.group.publish:
            if point not in last.points:
                entry.missed[point] = entry.missed.get(point, 0) + 1
                if entry.missed[point] == UNAVAILABLE_AFTER_FAILED_RUNS:
                    lost.append(point)
        self._publish_unavailable(entry.job, lost)

    def _publish_unavailable(self, job: ReadJob, points: Iterable[str]) -> None:
        at = self._clock.utc_now()
        publish = job.publish if self._time_trusted else _uncertain(job.publish)
        for point in points:
            try:
                publish(job.device_key, point, None, at, Quality.UNAVAILABLE)
            except (Exception, SystemExit) as error:  # noqa: BLE001 - publishing is plugin-adjacent
                log.warning(
                    "unavailable of %s/%s not published: %s",
                    job.instance,
                    point,
                    type(error).__name__,
                )


def _missing_for(
    schedules: ScheduleSet, zone: tzinfo | None, calendar: SunCalendar | None
) -> str | None:
    """What the scheduler lacks for these schedules: the zone for clock times, the place for
    the sun; None if nothing."""
    for schedule in schedules:
        sun = isinstance(schedule.trigger, SunEvent) or any(
            isinstance(c, SunUp) for c in schedule.when
        )
        clock = isinstance(schedule.trigger, At) or any(
            isinstance(c, Window) for c in schedule.when
        )
        if sun and calendar is None:
            return "schedule_needs_location"
        if clock and zone is None:
            return "schedule_needs_timezone"
    return None


def _matches(state: Any, condition: EntityIs) -> bool:
    """An entity condition holds for a valid state; any other quality or no state never."""
    if state is None or state.quality is not Quality.VALID:
        return False
    value = state.value
    if condition.op in ("above", "below"):
        if not isinstance(value, Decimal):
            return False
        limit = condition.value
        if not isinstance(limit, Decimal):
            return False  # the parser gives a number; anything else holds never
        return value > limit if condition.op == "above" else value < limit
    wanted = condition.value if condition.op == "in" else (condition.value,)
    if not isinstance(wanted, tuple):
        return False
    return any(
        isinstance(value, bool) == isinstance(item, bool) and value == item for item in wanted
    )


def _warn_self_condition(job: ReadJob) -> None:
    """A group whose condition names a value it publishes itself may never run again."""
    own = {f"{job.device_uid}:{quote(point, safe='')}" for point in job.group.publish}
    for schedule in job.group.schedules:
        for condition in schedule.when:
            if isinstance(condition, EntityIs) and condition.entity_uid in own:
                log.warning("read %s/%s: schedule_self_condition", job.instance, job.group.name)
                return


def _uncertain(publish: Callable[..., bool]) -> Callable[..., bool]:
    """Publish with the flag that the time of the value is not known to be right."""

    def flagged(key: str, point: str, value: Value, at: datetime, quality: Quality) -> bool:
        return publish(key, point, value, at, quality, frozenset({Flag.TIME_UNCERTAIN}))

    return flagged

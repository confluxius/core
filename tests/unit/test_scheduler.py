import asyncio
import dataclasses
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from confluxius.core import scheduler as scheduler_module
from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import CANCEL_GRACE, FakeClock
from confluxius.core.processing import evaluate_group
from confluxius.core.readplan import plan_groups
from confluxius.core.resources import ResourceKind, ResourceManager, ResourceSpec
from confluxius.core.scheduler import ReadJob, Scheduler, run_once
from confluxius.core.session import DeviceTiming, SessionLimits
from confluxius.integrations.modbus.plugin import ModbusAdapter
from confluxius.plugin_api import CommunicationError, Priority, ReadGroup, ReadRequest
from confluxius.plugin_api.reading import ReadSplit
from confluxius.plugin_api.vocabulary import Quality
from confluxius.plugins.connections import ManagedConnection
from confluxius.plugins.profiles import load_profile
from confluxius.simulator.rtu import RtuSimulator
from confluxius.simulator.slave import ModbusSlave
from confluxius.transports.memory import MemoryTransport

EXAMPLE = (
    Path(__file__).resolve().parents[2]
    / "examples"
    / "plugins"
    / "example_device"
    / "profiles"
    / "ex_1000.yaml"
)
ANSWERS = {"ac_power": (500,), "power_scale": (1,), "charge_limit": (50,)}


@pytest.fixture
def profile():
    loaded, problems = load_profile(EXAMPLE, default_catalog(), allow_unverified=False)
    assert problems == []
    return loaded


class FakeConnection:
    """One resource: transactions exclude each other, like the real session's queue."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.transactions = []

    @asynccontextmanager
    async def transaction(self, priority=Priority.SCHEDULED, *, contiguous=False):
        async with self.lock:
            self.transactions.append((priority, contiguous))
            yield "client"


class FakeReader:
    addressing = "register"

    def __init__(self, clock, *, answers=ANSWERS, delay=0.0, fail=None, requests=None):
        self.clock = clock
        self.answers = answers
        self.delay = delay
        self.fail = fail  # an exception to raise, or a callable returning one or None
        self.requests = requests
        self.starts = []
        self.running = 0
        self.max_running = 0
        self.plans = 0
        self.base = clock.monotonic()

    def plan(self, addresses, options):
        self.plans += 1
        if self.requests is not None:
            return self.requests
        return [ReadRequest("all", tuple(a.point for a in addresses), {})]

    async def read(self, client, request):
        self.starts.append(self.clock.monotonic() - self.base)
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        try:
            if self.delay:
                await self.clock.sleep(self.delay)
            failure = self.fail() if callable(self.fail) else self.fail
            if failure is not None:
                raise failure
            return {p: self.answers[p] for p in request.points if p in self.answers}
        finally:
            self.running -= 1


def make_job(
    profile,
    clock,
    reader,
    published,
    *,
    instance="dev",
    points=("ac_power",),
    interval=10,
    contiguous=False,
    connection=None,
    postprocess=None,
):
    variant = profile.variants["modbus"]
    (group,) = plan_groups(
        profile,
        variant,
        [ReadGroup(name="main", points=points, interval_seconds=interval, contiguous=contiguous)],
        default_interval=30,
    )

    def publish(key, point, value, at, quality):
        published.append((point, value, at, quality))
        return True

    return ReadJob(
        instance=instance,
        device_key="SN1",
        device_uid="example_device:SN1",
        group=group,
        profile=profile,
        variant=variant,
        connection=connection or FakeConnection(),
        reader=reader,
        publish=publish,
        postprocess=postprocess,
    )


def serve(clock, *jobs, stagger=0.5):
    """Run a scheduler with `jobs` in a task; returns (scheduler, task)."""
    scheduler = Scheduler(clock, stagger_seconds=stagger)
    for job in jobs:
        scheduler.add(job)
    return scheduler, asyncio.create_task(scheduler.run())


async def stop(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def test_runs_on_a_fixed_grid_with_stagger(profile):
    async def scenario():
        clock = FakeClock()
        readers = [FakeReader(clock), FakeReader(clock)]
        jobs = [make_job(profile, clock, readers[i], [], instance=f"job{i}") for i in range(2)]
        _, task = serve(clock, *jobs)
        await clock.advance(30.6)
        await stop(task)
        assert readers[0].starts == [0.0, 10.0, 20.0, 30.0]
        assert readers[1].starts == [0.5, 10.5, 20.5, 30.5]

    asyncio.run(scenario())


def test_overrunning_group_skips_and_counts(profile):
    async def scenario():
        clock = FakeClock()
        reader = FakeReader(clock, delay=25)
        scheduler, task = serve(clock, make_job(profile, clock, reader, []))
        await clock.advance(39)
        stats = scheduler.stats("dev")["main"]
        await stop(task)
        assert stats.runs == 2  # runs are counted when they start: at 0 and 30
        assert stats.skipped == 2  # grid points 10 and 20
        assert reader.max_running == 1
        assert reader.starts == [0.0, 30.0]

    asyncio.run(scenario())


def test_points_publish_after_their_request_with_its_time(profile):
    class Slow(FakeReader):
        async def read(self, client, request):
            if request.key == "second":
                await self.clock.sleep(3)
            return await super().read(client, request)

    async def scenario():
        clock = FakeClock()
        t0 = clock.utc_now()
        requests = [
            ReadRequest("first", ("ac_power", "power_scale"), {}),
            ReadRequest("second", ("charge_limit",), {}),
        ]
        reader = Slow(clock, requests=requests)
        published = []
        connection = FakeConnection()
        job = make_job(
            profile,
            clock,
            reader,
            published,
            points=("ac_power", "charge_limit"),
            connection=connection,
        )
        scheduler, task = serve(clock, job)
        await clock.advance(0)
        # the first request is through: its points are out before the second one is read
        assert [p[0] for p in published] == ["ac_power"]
        await clock.advance(3.1)
        await stop(task)
        assert [(p, v, at) for p, v, at, _ in published] == [
            ("ac_power", Decimal(5000), t0),
            ("charge_limit", Decimal(50), t0 + timedelta(seconds=3)),
        ]
        assert "power_scale" not in [p[0] for p in published]  # a helper is not published
        assert len(connection.transactions) == 2  # one transaction per request
        (last,) = scheduler.last_runs("dev")
        assert set(last.points) == {"ac_power", "power_scale", "charge_limit"}
        raw, outcome = last.points["ac_power"]
        assert raw == (500,)
        assert [step.stage for step in outcome.steps] == [
            "decode",
            "invalid",
            "combine",
            "plausible",
            "normalize",
        ]

    asyncio.run(scenario())


def evaluated_per_request(profile, monkeypatch, *requests):
    """Run once with `requests` (tuples of points); the points each evaluation was given and
    the values that were published."""
    evaluated, published = [], []

    def counting(profile, variant, raws, **options):
        evaluated.append(set(raws))
        return evaluate_group(profile, variant, raws, **options)

    monkeypatch.setattr(scheduler_module, "evaluate_group", counting)

    async def scenario():
        clock = FakeClock()
        planned = [ReadRequest(str(n), points, {}) for n, points in enumerate(requests)]
        reader = FakeReader(clock, requests=planned)
        job = make_job(profile, clock, reader, published, points=("ac_power", "charge_limit"))
        last = await run_once(job, clock=clock)
        assert last.error is None

    asyncio.run(scenario())
    return evaluated, {point: value for point, value, _, _ in published}


def test_a_request_does_not_evaluate_published_points_again(profile, monkeypatch):
    evaluated, published = evaluated_per_request(
        profile, monkeypatch, ("ac_power", "power_scale"), ("charge_limit",)
    )
    assert evaluated == [{"ac_power", "power_scale"}, {"charge_limit"}]
    assert set(published) == {"ac_power", "charge_limit"}


def test_a_helper_read_earlier_is_evaluated_again_for_its_dependent(profile, monkeypatch):
    evaluated, published = evaluated_per_request(
        profile, monkeypatch, ("power_scale",), ("charge_limit",), ("ac_power",)
    )
    assert evaluated == [{"power_scale"}, {"charge_limit"}, {"ac_power", "power_scale"}]
    assert published["ac_power"] == Decimal(5000)


def test_a_point_waits_for_a_helper_read_later(profile, monkeypatch):
    evaluated, published = evaluated_per_request(
        profile, monkeypatch, ("ac_power",), ("charge_limit",), ("power_scale",)
    )
    assert evaluated[-1] == {"ac_power", "power_scale"}
    assert published["ac_power"] == Decimal(5000)


def test_contiguous_group_reads_all_requests_in_one_transaction(profile):
    async def scenario():
        clock = FakeClock()
        requests = [
            ReadRequest("a", ("ac_power", "power_scale"), {}),
            ReadRequest("b", ("charge_limit",), {}),
        ]
        connection = FakeConnection()
        job = make_job(
            profile,
            clock,
            FakeReader(clock, requests=requests),
            [],
            points=("ac_power", "charge_limit"),
            contiguous=True,
            connection=connection,
        )
        last = await run_once(job, priority=Priority.MANUAL, clock=clock)
        assert last.error is None
        assert connection.transactions == [(Priority.MANUAL, True)]

    asyncio.run(scenario())


def test_communication_error_ends_the_run_and_logs_once(profile, caplog):
    async def scenario():
        clock = FakeClock()
        reader = FakeReader(clock, fail=CommunicationError("response_timeout"))
        scheduler, task = serve(clock, make_job(profile, clock, reader, []))
        await clock.advance(25)
        await stop(task)
        stats = scheduler.stats("dev")["main"]
        assert stats.runs == 3 and stats.errors == 3
        assert stats.last_error == "response_timeout"
        assert stats.last_duration == 0

    with caplog.at_level(logging.WARNING):
        asyncio.run(scenario())
    assert "read dev/main failed: response_timeout" in caplog.text
    assert caplog.text.count("read dev/main failed: response_timeout") == 1


def test_an_error_is_logged_again_after_a_run_succeeded(profile, caplog):
    outcomes = iter(
        [CommunicationError("response_timeout"), None, CommunicationError("frame_error")]
    )

    async def scenario():
        clock = FakeClock()
        reader = FakeReader(clock, fail=lambda: next(outcomes))
        scheduler, task = serve(clock, make_job(profile, clock, reader, []))
        await clock.advance(25)
        await stop(task)
        assert scheduler.stats("dev")["main"].errors == 2

    with caplog.at_level(logging.WARNING):
        asyncio.run(scenario())
    assert caplog.text.count("read dev/main failed: response_timeout") == 1
    assert caplog.text.count("read dev/main failed: frame_error") == 1


def test_implausible_publishes_last_valid_value(profile):
    answers = iter(
        [{"ac_power": (100,), "power_scale": (0,)}, {"ac_power": (20000,), "power_scale": (0,)}]
    )

    async def scenario():
        clock = FakeClock()
        published = []

        class Changing(FakeReader):
            async def read(self, client, request):
                self.answers = self.current
                return await super().read(client, request)

        reader = Changing(clock)
        reader.current = next(answers)
        _, task = serve(clock, make_job(profile, clock, reader, published))
        await clock.advance(0)
        reader.current = next(answers)
        await clock.advance(10)
        await stop(task)
        assert [(p, v, q) for p, v, _, q in published] == [
            ("ac_power", Decimal(100), Quality.VALID),
            ("ac_power", Decimal(100), Quality.IMPLAUSIBLE),
        ]

    asyncio.run(scenario())


def test_failing_reader_ends_only_its_run(profile, caplog):
    async def scenario():
        clock = FakeClock()
        bad = FakeReader(clock, fail=KeyError("secret-value"))
        good = FakeReader(clock)
        scheduler, task = serve(
            clock,
            make_job(profile, clock, bad, [], instance="a"),
            make_job(profile, clock, good, [], instance="b"),
        )
        await clock.advance(25)
        await stop(task)
        assert bad.starts == [0.0, 10.0, 20.0] and good.starts == [0.5, 10.5, 20.5]
        assert scheduler.stats("a")["main"].errors == 3
        assert scheduler.stats("a")["main"].last_error == "reader_failed"
        assert scheduler.stats("b")["main"].runs == 3
        assert scheduler.stats("b")["main"].errors == 0

    with caplog.at_level(logging.WARNING):
        asyncio.run(scenario())
    assert caplog.text.count("read a/main failed: reader_failed (KeyError)") == 1  # not three
    assert "secret-value" not in caplog.text


def test_plan_failure_does_not_add_the_job(profile, caplog):
    clock = FakeClock()
    reader = FakeReader(clock)
    reader.plan = lambda addresses, options: (_ for _ in ()).throw(
        ValueError("read_together_too_far")
    )
    scheduler = Scheduler(clock)
    with caplog.at_level(logging.WARNING):
        scheduler.add(make_job(profile, clock, reader, []))
    assert scheduler.stats("dev") == {}
    assert "read dev/main not planned: ValueError" in caplog.text
    assert "read_together_too_far" not in caplog.text  # the type only


def test_plan_runs_once_when_the_job_is_added(profile):
    async def scenario():
        clock = FakeClock()
        reader = FakeReader(clock)
        _, task = serve(clock, make_job(profile, clock, reader, []))
        await clock.advance(25)
        await stop(task)
        assert len(reader.starts) == 3 and reader.plans == 1

    asyncio.run(scenario())


def test_last_runs_and_stats_are_found_by_device(profile):
    async def scenario():
        clock = FakeClock()
        jobs = [
            dataclasses.replace(
                make_job(profile, clock, FakeReader(clock), [], instance=f"job{i}"),
                device_uid=f"example_device:SN{i}",
            )
            for i in range(2)
        ]
        scheduler, task = serve(clock, *jobs)
        assert scheduler.last_runs_for_device("example_device:SN0") == []
        await clock.advance(5)
        await stop(task)
        (run,) = scheduler.last_runs_for_device("example_device:SN1")
        assert run.group == "main"
        assert scheduler.stats_for_device("example_device:SN1")["main"].runs == 1
        assert scheduler.last_runs_for_device("example_device:nope") == []
        assert scheduler.stats_for_device("example_device:nope") == {}

    asyncio.run(scenario())


def test_remove_cancels_the_jobs_of_an_instance(profile):
    async def scenario():
        clock = FakeClock()
        reader = FakeReader(clock)
        scheduler, task = serve(clock, make_job(profile, clock, reader, []))
        await clock.advance(5)
        scheduler.remove("dev")
        await clock.advance(30)
        await stop(task)
        assert reader.starts == [0.0]
        assert scheduler.stats("dev") == {}

    asyncio.run(scenario())


def test_jobs_added_while_running_start_with_their_offset(profile):
    async def scenario():
        clock = FakeClock()
        first, second = FakeReader(clock), FakeReader(clock)
        scheduler = Scheduler(clock)
        scheduler.add(make_job(profile, clock, first, []))
        task = asyncio.create_task(scheduler.run())
        await clock.advance(0)
        scheduler.add(make_job(profile, clock, second, [], instance="other"))
        await clock.advance(1)
        await stop(task)
        assert first.starts == [0.0] and second.starts == [0.5]  # second job: 1 x 0.5 s

    asyncio.run(scenario())


# --- risk a: remove() while a read is in progress -------------------------------------------


def test_remove_during_a_read_frees_the_resource_for_the_next_job(profile):
    """The real session, a silent unit: job a sits in its transaction when the host removes it;
    job b on the same resource, queued behind it, must still read."""
    limits = SessionLimits(
        response_timeout=30.0, frame_gap=0.0, max_requests=8, contiguous_max_requests=64
    )

    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        ours, theirs = MemoryTransport.pair(clock)
        spec = ResourceSpec(
            id="bus1", kind=ResourceKind.SERIAL, adapter="modbus_rtu", limits=limits
        )
        manager.register(spec, ours)
        await manager.open_all()
        slave = ModbusSlave(1, holding={30775: 500, 30776: 1})  # unit 9 does not exist
        server = asyncio.create_task(RtuSimulator(clock, [slave]).serve(theirs))
        adapter = ModbusAdapter()

        def connection(address):
            return ManagedConnection(
                manager, "bus1", address, "modbus_rtu", adapter, DeviceTiming()
            )

        silent, alive = connection("9"), connection("1")
        published = []
        jobs = [
            make_job(profile, clock, silent.reader(), [], instance="a", connection=silent),
            make_job(profile, clock, alive.reader(), published, instance="b", connection=alive),
        ]
        scheduler, task = serve(clock, *jobs, stagger=0.0)
        try:
            await clock.advance(1)  # a waits for its answer, b waits for the resource
            assert scheduler.stats("a")["main"].runs == 1 and published == []
            scheduler.remove("a")
            await clock.advance(0.1)
            assert [(p, v) for p, v, _, _ in published] == [("ac_power", Decimal(5000))]
            await clock.advance(10)  # b keeps reading on its grid
            assert len(published) == 2
            assert scheduler.stats("b")["main"].errors == 0
        finally:
            await stop(task)
            server.cancel()
            await asyncio.gather(server, return_exceptions=True)
            await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())


# --- risk b: plugin code in postprocess -------------------------------------------------------


def postprocess_profile(profile):
    point = profile.points["ac_power"]
    stages = {"decode": {"type": "s16"}, "postprocess": True}
    points = {**profile.points, "ac_power": dataclasses.replace(point, stages=stages)}
    return dataclasses.replace(profile, points=points)


@pytest.mark.parametrize("error", [SystemExit(3), ValueError("secret-value")])
def test_failing_postprocess_does_not_end_the_scheduler(profile, caplog, error):
    def postprocess(point, values):
        raise error

    async def scenario():
        clock = FakeClock()
        published = []
        a = make_job(
            postprocess_profile(profile),
            clock,
            FakeReader(clock),
            published,
            instance="a",
            postprocess=postprocess,
        )
        other = FakeReader(clock)
        b = make_job(profile, clock, other, [], instance="b")
        scheduler, task = serve(clock, a, b)
        await clock.advance(25)
        assert not task.done()
        await stop(task)
        stats = scheduler.stats("a")["main"]
        assert (stats.runs, stats.postprocess_errors, stats.errors) == (3, 3, 0)
        assert [(p, q) for p, _, _, q in published] == [("ac_power", Quality.IMPLAUSIBLE)] * 3
        assert len(other.starts) == 3  # the other job is untouched

    with caplog.at_level(logging.WARNING):
        asyncio.run(scenario())
    name = type(error).__name__
    assert caplog.text.count(f"postprocess of a/main/ac_power failed: {name}") == 1
    assert "secret-value" not in caplog.text


def test_postprocess_point_without_a_hook_is_logged_as_no_postprocess(profile, caplog):
    async def scenario():
        clock = FakeClock()
        job = make_job(postprocess_profile(profile), clock, FakeReader(clock), [], instance="a")
        scheduler, task = serve(clock, job)
        await clock.advance(1)
        await stop(task)
        assert scheduler.stats("a")["main"].postprocess_errors == 1

    with caplog.at_level(logging.WARNING):
        asyncio.run(scenario())
    assert "postprocess of a/main/ac_power failed: no_postprocess" in caplog.text
    assert "RuntimeError" not in caplog.text


def test_postprocess_runs_after_the_last_request_and_sees_the_whole_group(profile):
    seen = []

    def postprocess(point, values):
        seen.append((point, dict(values)))
        return Decimal(7)

    async def scenario():
        clock = FakeClock()
        published = []
        requests = [
            ReadRequest("first", ("ac_power",), {}),
            ReadRequest("second", ("charge_limit",), {}),
        ]
        job = make_job(
            postprocess_profile(profile),
            clock,
            FakeReader(clock, requests=requests),
            published,
            points=("ac_power", "charge_limit"),
            postprocess=postprocess,
        )
        await run_once(job, clock=clock)
        assert [p[0] for p in published] == ["charge_limit", "ac_power"]
        assert seen == [("ac_power", {"charge_limit": Decimal(50)})]
        assert published[1][1] == Decimal(7)

    asyncio.run(scenario())


# --- risk d: stopping ---------------------------------------------------------------------


def test_stopping_ends_promptly_while_reads_hang(profile):
    async def scenario():
        clock = FakeClock()

        class Hangs(FakeReader):
            async def read(self, client, request):
                await asyncio.Event().wait()

        _, task = serve(clock, make_job(profile, clock, Hangs(clock), []))
        await clock.advance(1)
        task.cancel()
        await clock.advance(0)  # no time passes on the clock: the stop must not need any
        assert task.done()

    asyncio.run(scenario())


def test_stopping_gives_up_on_a_read_that_ignores_cancellation(profile, caplog):
    async def scenario():
        clock = FakeClock()
        swallowed = []

        class Stubborn(FakeReader):
            async def read(self, client, request):
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    swallowed.append(True)
                    await self.clock.sleep(1000)  # keeps going once; a second cancel ends it
                    raise

        _, task = serve(clock, make_job(profile, clock, Stubborn(clock), []))
        await clock.advance(1)
        task.cancel()
        await clock.advance(0)
        assert not task.done()  # waiting for the grace period
        await clock.advance(CANCEL_GRACE + 0.1)
        assert task.done() and swallowed == [True]

    with caplog.at_level(logging.ERROR):
        asyncio.run(scenario())
    assert "read job did not end after cancellation and was abandoned" in caplog.text


def test_diagnostics_pair_each_run_with_its_own_stats(profile):
    async def scenario():
        clock = FakeClock()
        jobs = [
            dataclasses.replace(
                make_job(profile, clock, FakeReader(clock), [], instance=f"job{i}", interval=i),
                device_uid="example_device:SN1",
            )
            for i in (10, 2)
        ]
        scheduler, task = serve(clock, *jobs)
        await clock.advance(5)
        await stop(task)
        pairs = scheduler.diagnostics_for_device("example_device:SN1")
        assert [run.group for run, _ in pairs] == ["main", "main"]
        assert sorted(stats.runs for _, stats in pairs) == [1, 3]
        assert scheduler.diagnostics_for_device("example_device:nope") == []

    asyncio.run(scenario())


def test_postprocess_failures_count_the_same_everywhere():
    from datetime import UTC, datetime

    from confluxius.core.processing import Outcome
    from confluxius.core.scheduler import LastRun, postprocess_failed_points

    failed = Outcome(value=None, quality=Quality.UNAVAILABLE, reason="postprocess_failed", steps=())
    fine = Outcome(value=1, quality=Quality.VALID, reason=None, steps=())
    run = LastRun(
        group="main",
        started_at=datetime(2026, 11, 22, tzinfo=UTC),
        duration_seconds=0.1,
        error=None,
        points={"a": (None, failed), "b": (None, fine), "c": (None, fine)},
        postprocess_failures={"c": "ValueError"},
    )
    assert postprocess_failed_points(run) == {"a", "c"}


# --- the result of each request -----------------------------------------------------------

THREE = [
    ReadRequest("a", ("ac_power",), {}),
    ReadRequest("b", ("power_scale",), {}),
    ReadRequest("c", ("charge_limit",), {}),
]


class ScriptedReader(FakeReader):
    """Answers per request key: an exception to raise, or the values of the points."""

    def __init__(self, clock, script, *, requests=None):
        super().__init__(clock, requests=requests)
        self.script = script

    async def read(self, client, request):
        step = self.script.get(request.key)
        if isinstance(step, BaseException):
            raise step
        if step is not None:
            return step
        return await super().read(client, request)


def _run(profile, script, *, requests=THREE, contiguous=False):
    async def scenario():
        clock = FakeClock()
        job = make_job(
            profile,
            clock,
            ScriptedReader(clock, script, requests=requests),
            [],
            points=("ac_power", "charge_limit"),
            contiguous=contiguous,
        )
        return await run_once(job, clock=clock)

    return asyncio.run(scenario())


def _results(run):
    return [(request.key, request.result) for request in run.requests]


def test_requests_record_ok_and_empty(profile):
    run = _run(profile, {"b": {}})
    assert _results(run) == [("a", "ok"), ("b", "empty"), ("c", "ok")]
    assert [request.points for request in run.requests] == [r.points for r in THREE]


@pytest.mark.parametrize("contiguous", [True, False])
def test_a_split_records_the_block_and_its_parts(profile, contiguous):
    parts = [ReadRequest("a1", ("ac_power",), {}), ReadRequest("a2", ("power_scale",), {})]
    run = _run(profile, {"a": ReadSplit(parts)}, contiguous=contiguous)
    assert _results(run) == [
        ("a", "split"),
        ("a1", "ok"),
        ("a2", "ok"),
        ("b", "ok"),
        ("c", "ok"),
    ]


@pytest.mark.parametrize("contiguous", [True, False])
def test_an_abort_names_the_request_and_marks_the_rest_not_tried(profile, contiguous):
    run = _run(profile, {"a": CommunicationError("response_timeout")}, contiguous=contiguous)
    assert run.error == "response_timeout"
    assert _results(run) == [("a", "response_timeout"), ("b", "not_tried"), ("c", "not_tried")]


def _orders(profile, script, *, runs, contiguous=False, repaired_after=None):
    """The requests each run of the scheduler tried, in their order."""

    async def scenario():
        clock = FakeClock()
        reader = ScriptedReader(clock, script, requests=THREE)
        points = ("ac_power", "charge_limit")
        job = make_job(profile, clock, reader, [], points=points, contiguous=contiguous)
        scheduler, task = serve(clock, job)
        orders = []
        for number in range(runs):
            if number == repaired_after:
                script.clear()
            await clock.advance(1 if number == 0 else 10)
            last = next(iter(scheduler._tasks.values())).last_run
            orders.append("".join(r.key for r in last.requests if r.result != "not_tried"))
        await stop(task)
        return orders

    return asyncio.run(scenario())


def test_the_run_after_an_abort_goes_on_behind_the_failed_request(profile):
    # a request that never works does not keep the others from being read
    script = {"a": CommunicationError("response_timeout")}
    assert _orders(profile, script, runs=3) == ["a", "bca", "bca"]


def test_a_complete_run_begins_at_the_front_again(profile):
    script = {"b": CommunicationError("response_timeout")}
    assert _orders(profile, script, runs=4, repaired_after=1) == ["ab", "cab", "abc", "abc"]


def test_a_silent_device_is_asked_for_one_request_a_run(profile):
    script = dict.fromkeys("abc", CommunicationError("response_timeout"))
    assert _orders(profile, script, runs=4) == ["a", "b", "c", "a"]


def test_a_contiguous_group_always_begins_at_the_front(profile):
    script = {"b": CommunicationError("response_timeout")}
    assert _orders(profile, script, runs=3, contiguous=True) == ["ab", "ab", "ab"]


def test_a_failed_part_of_a_split_counts_as_its_request(profile):
    parts = [ReadRequest("a1", ("ac_power",), {}), ReadRequest("a2", ("power_scale",), {})]
    script = {"a": ReadSplit(parts), "a1": CommunicationError("response_timeout")}
    assert _orders(profile, script, runs=2) == ["aa1", "bcaa1"]


def test_transaction_limit_keeps_what_was_read(profile):
    parts = [ReadRequest("a1", ("power_scale",), {}), ReadRequest("a2", ("ac_power",), {})]
    script = {"a": ReadSplit(parts), "a2": CommunicationError("transaction_limit")}
    run = _run(profile, script, contiguous=True)
    assert run.error == "transaction_limit"
    assert "power_scale" in run.points  # what was read stays
    assert _results(run) == [
        ("a", "split"),
        ("a1", "ok"),
        ("a2", "transaction_limit"),
        ("b", "not_tried"),
        ("c", "not_tried"),
    ]


def test_reader_failure_is_a_code(profile):
    run = _run(profile, {"b": ValueError("secret text")})
    assert run.error == "reader_failed"
    assert _results(run) == [("a", "ok"), ("b", "reader_failed"), ("c", "not_tried")]


def test_planning_failure_leaves_no_requests(profile):
    class Broken(FakeReader):
        def plan(self, addresses, options):
            raise ValueError("no")

    async def scenario():
        clock = FakeClock()
        return await run_once(make_job(profile, clock, Broken(clock), []), clock=clock)

    run = asyncio.run(scenario())
    assert run.error == "reader_failed"
    assert run.requests == ()


def test_profile_runs_name_profile_variant_and_waiting_groups(profile):
    async def scenario():
        clock = FakeClock()
        first = make_job(profile, clock, FakeReader(clock), [])
        second = make_job(profile, clock, FakeReader(clock), [], interval=3600)
        second = dataclasses.replace(second, group=dataclasses.replace(second.group, name="daily"))
        scheduler, task = serve(clock, first, second, stagger=100.0)
        await clock.advance(5)
        await stop(task)
        (entry,) = scheduler.profile_runs_for_device("example_device:SN1")
        assert (entry.instance, entry.profile.key, entry.variant.name) == (
            "dev",
            "ex_1000",
            "modbus",
        )
        assert [run.group for run, _ in entry.runs] == ["main"]
        assert entry.waiting == ("daily",)
        assert scheduler.profile_runs_for_device("example_device:nope") == []

    asyncio.run(scenario())


def test_two_instances_give_two_entries(profile):
    clock = FakeClock()
    scheduler = Scheduler(clock)
    for instance in ("one", "two"):
        scheduler.add(make_job(profile, clock, FakeReader(clock), [], instance=instance))
    entries = scheduler.profile_runs_for_device("example_device:SN1")
    assert [entry.instance for entry in entries] == ["one", "two"]
    assert [entry.runs for entry in entries] == [(), ()]


def test_a_new_level_is_taken_over_after_ten_minutes(profile):
    stages = {**profile.points["charge_limit"].stages, "plausible": {"monotonic": True}}
    point = dataclasses.replace(profile.points["charge_limit"], stages=stages)
    counting = dataclasses.replace(profile, points={**profile.points, "charge_limit": point})

    async def scenario():
        clock, published, answers = FakeClock(), [], {"charge_limit": (9000,)}
        reader = FakeReader(clock, answers=answers)
        job = make_job(counting, clock, reader, published, points=("charge_limit",), interval=60)
        _, task = serve(clock, job)
        await clock.advance(1)
        answers["charge_limit"] = (5,)  # the meter was swapped
        await clock.advance(12 * 60)
        await stop(task)
        return [quality for _, _, _, quality in published]

    qualities = asyncio.run(scenario())
    assert qualities == [Quality.VALID] + [Quality.IMPLAUSIBLE] * 11 + [Quality.VALID]

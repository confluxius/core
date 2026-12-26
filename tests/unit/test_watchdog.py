import asyncio
import json
import logging
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from confluxius.core import watchdog
from confluxius.core.watchdog import (
    STALL_EXIT_CODE,
    HeartbeatThread,
    LoopLagMonitor,
    RestartGuard,
    exit_on_stall,
)


def run_with_heartbeat(body, *, stall_after):
    """Run body(monitor) next to a monitor and a heartbeat; return (alive_count, stalls)."""
    alive = []
    stalls = []

    async def scenario():
        monitor = LoopLagMonitor(interval=0.01)
        monitor_task = asyncio.create_task(monitor.run())
        heartbeat = HeartbeatThread(
            monitor,
            notify_alive=lambda: alive.append(1),
            on_stall=stalls.append,
            stall_after=stall_after,
            period=0.02,
        )
        heartbeat.start()
        try:
            await body(monitor)
        finally:
            heartbeat.stop()
            heartbeat.join(1)
            monitor_task.cancel()

    asyncio.run(scenario())
    return len(alive), stalls


def test_healthy_loop_reports_alive_and_never_stalls():
    async def body(monitor):
        await asyncio.sleep(0.3)

    alive, stalls = run_with_heartbeat(body, stall_after=0.2)
    assert alive >= 3
    assert stalls == []


def test_blocked_loop_is_detected_from_outside_the_loop():
    async def body(monitor):
        await asyncio.sleep(0.1)
        time.sleep(0.6)  # noqa: ASYNC251 - blocks the event loop on purpose

    alive, stalls = run_with_heartbeat(body, stall_after=0.2)
    assert alive >= 1
    assert len(stalls) == 1
    assert stalls[0] >= 0.2


def test_monitor_measures_the_delay_caused_by_a_blocking_call():
    async def scenario():
        monitor = LoopLagMonitor(interval=0.01)
        task = asyncio.create_task(monitor.run())
        await asyncio.sleep(0.05)
        time.sleep(0.2)  # noqa: ASYNC251 - blocks the event loop on purpose
        await asyncio.sleep(0.05)
        task.cancel()
        return monitor.snapshot()

    snapshot = asyncio.run(scenario())
    assert snapshot["lag_max_ms"] >= 150
    assert snapshot["lag_samples"] >= 2
    assert snapshot["lag_p99_ms"] <= snapshot["lag_max_ms"]


def test_the_time_of_the_largest_lag_is_told_by_the_clock_as_it_is_now(monkeypatch):
    now = {"monotonic": 1000.0, "time": 0.0}  # no battery clock: 1970 after a start
    monkeypatch.setattr(watchdog.time, "monotonic", lambda: now["monotonic"])
    monkeypatch.setattr(watchdog.time, "time", lambda: now["time"])
    monitor = LoopLagMonitor()
    assert monitor.snapshot()["lag_max_at"] is None
    monitor.record(0.5, 1000.0)
    now["monotonic"] = 1060.0
    monitor.record(0.2, 1060.0)  # smaller: the time stays
    monitor.record(0.5, 1060.0)  # as large: the first one stays
    now["time"] = datetime(2026, 12, 26, 14, 1, 0, tzinfo=UTC).timestamp()  # the clock is set
    snapshot = monitor.snapshot()
    assert snapshot["lag_max_ms"] == 500.0
    assert snapshot["lag_max_at"] == "2026-12-26T14:00:00Z"


def test_guard_requires_diagnose_after_three_recent_stalls(tmp_path):
    guard = RestartGuard(tmp_path / "watchdog.json", limit=3, window=900)
    guard.record_stall(1000)
    guard.record_stall(1100)
    assert guard.diagnose_required(1150) is False
    guard.record_stall(1200)
    assert guard.diagnose_required(1250) is True


def test_guard_forgets_stalls_older_than_the_window(tmp_path):
    guard = RestartGuard(tmp_path / "watchdog.json", limit=3, window=900)
    for moment in (1000, 1100, 1200):
        guard.record_stall(moment)
    assert guard.diagnose_required(1000 + 901) is False


def test_guard_treats_missing_or_corrupt_file_as_no_stalls(tmp_path):
    path = tmp_path / "watchdog.json"
    guard = RestartGuard(path)
    assert guard.diagnose_required(1000) is False
    path.write_text("{not json", encoding="utf-8")
    assert guard.diagnose_required(1000) is False
    guard.record_stall(1000)
    assert guard.diagnose_required(1001) is False


def test_stall_handler_exits_even_if_the_stall_cannot_be_recorded(tmp_path, monkeypatch):
    exits = []
    monkeypatch.setattr("confluxius.core.watchdog.os._exit", exits.append)
    monkeypatch.setattr("confluxius.core.watchdog.faulthandler.dump_traceback", lambda **_: None)
    guard = RestartGuard(tmp_path / "missing-directory" / "watchdog.json")

    exit_on_stall(guard)(12.5)

    assert exits == [STALL_EXIT_CODE]


def test_guard_replaces_the_file_atomically(tmp_path, monkeypatch):
    calls = []
    real_replace = os.replace

    def recording_replace(source, target):
        calls.append((Path(source).name, Path(target).name))
        real_replace(source, target)

    monkeypatch.setattr(watchdog.os, "replace", recording_replace)
    RestartGuard(tmp_path / "watchdog.json").record_stall(1000.0)
    assert calls == [("watchdog.tmp", "watchdog.json")]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["watchdog.json"]


def test_guard_ignores_stalls_recorded_in_the_future(tmp_path):
    path = tmp_path / "watchdog.json"
    path.write_text(json.dumps([5000.0, 5001.0, 5002.0]), encoding="utf-8")
    assert not RestartGuard(path).diagnose_required(1000.0)


def test_monitor_sets_its_beat_when_it_starts():
    monitor = LoopLagMonitor(interval=0.01)
    monitor.last_beat = 0.0

    async def scenario():
        task = asyncio.create_task(monitor.run())
        await asyncio.sleep(0)
        beat = monitor.last_beat
        task.cancel()
        return beat

    assert asyncio.run(scenario()) > 0.0


def test_heartbeat_survives_a_failing_notification():
    monitor = LoopLagMonitor()
    calls = []

    def notify():
        calls.append(1)
        raise OSError("socket gone")

    thread = HeartbeatThread(
        monitor, notify_alive=notify, on_stall=lambda s: None, stall_after=60, period=0.01
    )
    thread.start()
    deadline = time.monotonic() + 2
    while len(calls) < 3 and time.monotonic() < deadline:
        monitor.last_beat = time.monotonic()
        time.sleep(0.01)
    thread.stop()
    thread.join(1)
    assert len(calls) >= 3


class BlockingHandler(logging.Handler):
    """A log handler that hangs, as one writing to a stalled disk or pipe would."""

    def __init__(self):
        super().__init__()
        self.unblock = threading.Event()

    def emit(self, record):
        self.unblock.wait(5)


def test_stall_handler_exits_and_records_even_if_logging_hangs(tmp_path, monkeypatch):
    exited = threading.Event()
    monkeypatch.setattr(watchdog.os, "_exit", lambda code: exited.set())
    monkeypatch.setattr(watchdog.faulthandler, "dump_traceback", lambda **_: None)
    monkeypatch.setattr(watchdog, "EXIT_DEADLINE", 0.2)
    blocking = BlockingHandler()
    logging.getLogger("confluxius.core.watchdog").addHandler(blocking)
    path = tmp_path / "watchdog.json"
    try:
        thread = threading.Thread(target=exit_on_stall(RestartGuard(path)), args=(12.5,))
        thread.start()
        assert exited.wait(2)
        assert path.exists()  # recorded before the log could hang
    finally:
        blocking.unblock.set()
        logging.getLogger("confluxius.core.watchdog").removeHandler(blocking)
        thread.join(2)


def test_stall_handler_logs_only_the_type_of_a_recording_failure(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(watchdog.os, "_exit", lambda code: None)
    monkeypatch.setattr(watchdog.faulthandler, "dump_traceback", lambda **_: None)
    guard = RestartGuard(tmp_path / "secret-dir-4711" / "watchdog.json")
    caplog.set_level(logging.ERROR)

    exit_on_stall(guard)(12.5)

    assert "FileNotFoundError" in caplog.text
    assert "4711" not in caplog.text

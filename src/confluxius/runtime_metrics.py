"""The runtime figures of the platform, written to a file for an outside measurement."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from confluxius.core.clock import Clock
from confluxius.core.resources import ResourceManager
from confluxius.core.scheduler import Scheduler
from confluxius.storage.database import Database

log = logging.getLogger(__name__)

METRICS_INTERVAL = 5.0


def runtime_metrics(
    resources: ResourceManager | None, scheduler: Scheduler | None, database: Database | None
) -> dict[str, Any]:
    """The figures of the moment of what is running."""
    metrics: dict[str, Any] = {}
    if resources is not None:
        info = resources.info()
        metrics["bus_transactions"] = sum(r.transactions for r in info)
        metrics["resources"] = [
            {
                "id": r.id,
                "status": r.status,
                "waiting": r.waiting,
                "dropped_overdue": r.dropped_overdue,
                "transactions": r.transactions,
                "connections": r.connections,
                "messages": r.messages,
                "sent": r.sent,
                "dropped": r.dropped,
            }
            for r in info
        ]
    if scheduler is not None:
        metrics["scheduler"] = {
            instance: {
                group: {
                    "runs": stats.runs,
                    "skipped": stats.skipped,
                    "errors": stats.errors,
                    "expected_offline_failures": stats.expected_offline_failures,
                    "postprocess_errors": stats.postprocess_errors,
                }
                for group, stats in groups.items()
            }
            for instance, groups in scheduler.all_stats().items()
        }
    if database is not None:
        metrics["db_failed_writes"] = database.failed_writes
        with contextlib.suppress(OSError):
            metrics["db_bytes"] = database.size_bytes()
    return metrics


def _store(metrics: dict, temporary: Path, target: Path, failing: bool) -> bool:
    """Write the metrics file; logs when writing starts to fail or works again. Returns
    whether writing is failing now."""
    try:
        temporary.write_text(json.dumps(metrics), encoding="utf-8")
        os.replace(temporary, target)
    except OSError as error:
        if not failing:
            log.warning("cannot write metrics file %s: %s", target, type(error).__name__)
        return True
    if failing:
        log.info("metrics file %s is writable again", target)
    return False


async def write_metrics(clock: Clock, target: Path, read: Callable[[], dict[str, Any]]) -> None:
    """Publish what `read` gives, again and again; the first write marks readiness.

    `read` runs in the event loop, which owns the figures; the file is written in a thread: an SD
    card that is busy makes even a small write wait, and nothing else would run meanwhile."""
    temporary = target.with_suffix(".tmp")
    failing = False
    while True:
        failing = await asyncio.to_thread(_store, read(), temporary, target, failing)
        await clock.sleep(METRICS_INTERVAL)

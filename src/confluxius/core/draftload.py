"""Load estimate of a configuration draft (R2): would the draft overbook a bus?

The estimate plans the read groups of the draft the way the host would, for the devices
the running scheduler knows. A group that stays as it is keeps its measured duration;
a new or changed group gets the estimate of the load check. Integrations without known
devices cannot be judged before their first start and are reported as unknown.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace

from confluxius.core.loadcheck import GroupLoad, LoadFinding, LoadMonitor, check_load, run_estimate
from confluxius.core.readplan import PlannedGroup, instance_schedules, plan_groups, shortest_every
from confluxius.core.schedule import Every, Schedule
from confluxius.core.scheduler import GroupBasis, ReadJob, Scheduler, plan_requests


@dataclass(frozen=True)
class DraftLoad:
    findings: tuple[LoadFinding, ...]
    # integration ids the estimate could not judge; ("*",) without an estimator
    unknown: tuple[str, ...]


class SchedulerLoadEstimator:
    def __init__(
        self, scheduler: Scheduler, monitor: LoadMonitor, *, default_interval: float
    ) -> None:
        self._scheduler = scheduler
        self._monitor = monitor
        self._default_interval = default_interval

    def estimate(self, config: dict) -> DraftLoad:
        groups, unknown = self._plan(config)
        return DraftLoad(tuple(check_load(groups)), unknown)

    def groups(self, config: dict) -> list[GroupLoad]:
        """The estimated load of every planned group of the draft."""
        return self._plan(config)[0]

    def _plan(self, config: Mapping) -> tuple[list[GroupLoad], tuple[str, ...]]:
        devices: dict[tuple[str, str], list[GroupBasis]] = {}
        for basis in self._scheduler.load_basis():
            devices.setdefault((basis.job.instance, basis.job.device_key), []).append(basis)
        groups: list[GroupLoad] = []
        unknown: list[str] = []
        # the draft's own default interval, not the running one
        default = float(
            (config.get("scheduler") or {}).get("default_interval_seconds", self._default_interval)
        )
        for entry in config.get("integrations", []):
            if not entry.get("enabled", True):
                continue
            identifier = entry["id"]
            known = [(key, jobs) for key, jobs in devices.items() if key[0] == identifier]
            if not known:
                unknown.append(identifier)
                continue
            schedules = instance_schedules(entry)
            for (_, device_key), jobs in known:
                groups += self._device(identifier, device_key, jobs, schedules, default)
        return groups, tuple(unknown)

    def _device(
        self,
        identifier: str,
        device_key: str,
        jobs: list[GroupBasis],
        schedules: dict,
        default_interval: float,
    ) -> list[GroupLoad]:
        template = jobs[0].job
        info = self._monitor.info(template.resource) if template.resource else None
        if info is None or not template.read_groups:
            return []  # a kind that is not checked, or a job without its groups
        planned = plan_groups(
            template.profile,
            template.variant,
            template.read_groups,
            default_interval=default_interval,
            instance=identifier,
            device=schedules["device_schedules"].get(device_key),
            entities=schedules["entity_schedules"],
            integration=schedules["schedules"],
        )
        found = []
        for group in planned:
            seconds = _measured(jobs, group)
            if seconds is None:
                job: ReadJob = replace(template, group=group)
                seconds = run_estimate(info, len(plan_requests(job)), template.min_pause)
            found.append(
                GroupLoad(
                    template.resource,
                    identifier,
                    group.name,
                    shortest_every(_by_day(group)),
                    seconds,
                )
            )
        return found


def _measured(jobs: list[GroupBasis], group: PlannedGroup) -> float | None:
    """The measured duration of a running group with the same points and schedules."""
    for basis in jobs:
        running = basis.job.group
        if (
            basis.mean_duration is not None
            and running.points == group.points
            and _by_day(running) == _by_day(group)
        ):
            return basis.mean_duration
    return None


def _by_day(group: PlannedGroup) -> frozenset[Schedule]:
    """The schedules a group runs by, as the scheduler's load check sees them."""
    return group.schedules or frozenset({Schedule(Every(float(group.interval_seconds)))})

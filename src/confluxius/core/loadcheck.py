"""Load check: whether the read groups of a resource fit into its time.

The load of a resource is the share of time its groups keep it busy: the sum of the duration of a
run divided by its `every` interval. Before a group has run, its duration is estimated from the
kind of resource and the number of requests; afterwards the measured mean takes its place. The
pause a device needs after a request leaves the resource to the others: it counts only for the
device itself. Only `every` triggers count: clock and sun triggers run rarely, and the night pace
is not planned for.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

log = logging.getLogger(__name__)

BITS_PER_BYTE = 10  # start, 8 data bits, stop
BYTES_PER_REQUEST = 64  # request and answer of a typical read
TURNAROUND = 0.05  # seconds a device and the line need per request besides the bytes
TCP_REQUEST = 0.05
HTTP_REQUEST = 0.3
LIMIT = 0.8
CLEAR_LIMIT = 0.75  # an overbooked resource is fine again only below this share


@dataclass(frozen=True, slots=True)
class ResourceInfo:
    kind: str
    baudrate: int | None  # set for a serial line, also behind a network adapter


@dataclass(frozen=True, slots=True)
class GroupLoad:
    resource: str
    instance: str
    group: str
    every: float | None  # the shortest `every` interval; None: only clock or sun triggers
    seconds_per_run: float  # on the resource, without the pauses
    pause_seconds: float = 0.0  # the pauses of the device in one run

    @property
    def run_seconds(self) -> float:
        return self.seconds_per_run + self.pause_seconds


@dataclass(frozen=True, slots=True)
class LoadFinding:
    code: Literal["bus_overbooked", "interval_shorter_than_run"]
    resource: str
    group: str | None  # "<instance>/<group>" for a group finding
    value: float  # the utilization, or the seconds of a run


def request_estimate(info: ResourceInfo) -> float:
    """Seconds one request is expected to take."""
    if info.kind == "http":
        return HTTP_REQUEST
    if info.baudrate:
        return BYTES_PER_REQUEST * BITS_PER_BYTE / info.baudrate + TURNAROUND
    return TCP_REQUEST


def run_estimate(info: ResourceInfo, requests: int) -> float:
    """Seconds a run of `requests` requests is expected to keep the resource busy."""
    return requests * request_estimate(info)


def utilization(groups: Iterable[GroupLoad]) -> dict[str, float]:
    """The share of time each resource is busy, or its busiest device if that is more: a device
    has to fit its own pauses in as well."""
    shares: dict[str, float] = {}
    devices: dict[tuple[str, str], float] = {}
    for group in groups:
        if group.every:
            resource, device = group.resource, (group.resource, group.instance)
            shares[resource] = shares.get(resource, 0.0) + group.seconds_per_run / group.every
            devices[device] = devices.get(device, 0.0) + group.run_seconds / group.every
    for (resource, _instance), share in devices.items():
        shares[resource] = max(shares[resource], share)
    return shares


def check_load(groups: Iterable[GroupLoad], *, limit: float = LIMIT) -> list[LoadFinding]:
    """Resources busy more than `limit`, and groups whose run lasts longer than their interval."""
    groups = list(groups)
    findings = [
        LoadFinding("bus_overbooked", resource, None, share)
        for resource, share in sorted(utilization(groups).items())
        if share > limit
    ]
    findings += [
        LoadFinding(
            "interval_shorter_than_run",
            group.resource,
            f"{group.instance}/{group.group}",
            group.run_seconds,
        )
        for group in groups
        if group.every and group.run_seconds > group.every
    ]
    return findings


class LoadMonitor:
    """Keeps the load of each checked resource and logs each finding once while it lasts."""

    def __init__(self, resource_info: Callable[[str], ResourceInfo | None]) -> None:
        self._info = resource_info
        self._groups: dict[str, list[GroupLoad]] = {}
        self._utilization: dict[str, float] = {}
        self._findings: dict[str, list[LoadFinding]] = {}

    def info(self, resource: str) -> ResourceInfo | None:
        """The resource's kind and baudrate; None for kinds that are not checked."""
        return self._info(resource)

    def _lingering_overbooked(self, found: list[LoadFinding]) -> list[LoadFinding]:
        """A bus that was overbooked stays so until its load falls below `CLEAR_LIMIT`."""
        flagged = {f.resource for f in found if f.code == "bus_overbooked"}
        lingering = []
        for resource, findings in self._findings.items():
            share = self._utilization.get(resource, 0.0)
            if resource in flagged or share <= CLEAR_LIMIT:
                continue
            if any(f.code == "bus_overbooked" for f in findings):
                lingering.append(LoadFinding("bus_overbooked", resource, None, share))
        return lingering

    def _log_changes(self, now: dict[str, list[LoadFinding]]) -> None:
        """Log each finding that is new, and each resource whose findings are gone."""
        for resource, findings in now.items():
            old = {(f.code, f.group) for f in self._findings.get(resource, [])}
            for finding in findings:
                if (finding.code, finding.group) not in old:
                    log.warning(
                        "resource %s: %s%s (%.2f)",
                        resource,
                        finding.code,
                        f" for {finding.group}" if finding.group else "",
                        finding.value,
                    )
        before = {
            finding.resource: finding
            for findings in self._findings.values()
            for finding in findings
        }
        for resource in before.keys() - now.keys():
            log.info("resource %s: load ok", resource)

    def update(self, groups: Iterable[GroupLoad]) -> list[LoadFinding]:
        checked = [group for group in groups if self._info(group.resource) is not None]
        self._groups = {}
        for group in checked:
            self._groups.setdefault(group.resource, []).append(group)
        self._utilization = utilization(checked)
        found = check_load(checked)
        found += self._lingering_overbooked(found)
        now: dict[str, list[LoadFinding]] = {}
        for finding in found:
            now.setdefault(finding.resource, []).append(finding)
        self._log_changes(now)
        self._findings = now
        return found

    def utilization(self, resource: str) -> float | None:
        if resource not in self._groups:
            return None
        return self._utilization.get(resource, 0.0)

    def findings(self, resource: str) -> list[LoadFinding]:
        return list(self._findings.get(resource, []))

    def resources(self) -> list[str]:
        """The checked resources that have groups."""
        return sorted(self._groups)

    def groups(self, resource: str) -> list[GroupLoad]:
        return list(self._groups.get(resource, []))

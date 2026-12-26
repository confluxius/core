"""What the platform looks for again and again while it runs, and tells once in the log: devices
register late, so nothing of it can be checked at the start."""

from __future__ import annotations

import logging
from collections.abc import Callable, Hashable, Iterable, Mapping
from typing import TYPE_CHECKING, Any

from confluxius.core.balance import assign
from confluxius.core.clock import Clock
from confluxius.core.registry import Registry

if TYPE_CHECKING:
    from confluxius.plugins.instance_facts import InstanceFacts

log = logging.getLogger(__name__)

BALANCE_CHECK_SECONDS = 120  # after the start, then again: devices register late
SELECTION_CHECK_SECONDS = 120  # the same for the device ids an export selection names

# what makes a finding the same one as before, and the line for the log
Finding = tuple[Hashable, str]


class PlatformChecks:
    def __init__(
        self,
        clock: Clock,
        *,
        registry: Callable[[], Registry],
        plugins: Callable[[], InstanceFacts | None],
        entries: Callable[[], Mapping[str, Mapping[str, Any]]],
        is_export: Callable[[str], bool],
    ) -> None:
        self._clock = clock
        self._registry = registry  # another one once the database is open
        self._plugins = plugins
        self._entries = entries  # the integration entries the platform runs with
        self._is_export = is_export

    async def balance(self) -> None:
        """Log what keeps the balance from being complete, each finding once."""
        await self._repeat(
            "balance", lambda: BALANCE_CHECK_SECONDS, lambda: self._balance_findings()
        )

    async def export_selections(self) -> None:
        """Name, once each, the device ids of an export selection that no device has: with
        the switch on, a mistyped id lets the device it means send everything."""
        await self._repeat(
            "export selection",
            lambda: SELECTION_CHECK_SECONDS,
            lambda: self._unknown_selected_devices(),
        )

    async def _repeat(
        self, name: str, seconds: Callable[[], float], find: Callable[[], Iterable[Finding]]
    ) -> None:
        logged: set[Hashable] = set()
        while True:
            await self._clock.sleep(seconds())
            try:
                found = list(find())
            except Exception as error:  # noqa: BLE001 - the check must not stop the recording
                log.error("%s check failed: %s", name, type(error).__name__)
                continue
            for key, line in found:
                if key not in logged:
                    logged.add(key)
                    log.warning("%s", line)

    def _unknown_selected_devices(self) -> list[Finding]:
        """Every id of a selection no device has."""
        known = {device.uid for device in self._registry().devices()}
        found: list[Finding] = []
        for instance, entry in self._entries().items():
            selection = entry.get("export_selection")
            if not selection or not self._is_export(entry["plugin"]):
                continue
            for uid in selection.get("devices", {}):
                if uid in known:
                    continue
                follows = "sent" if selection["new_devices"] else "not sent"
                line = (
                    f"export_selection of {instance} names {uid}, but no device has this id; a"
                    f" device without an entry follows new_devices ({follows})"
                )
                found.append(((instance, uid), line))
        return found

    def _balance_findings(self) -> list[Finding]:
        assignment = assign(self._registry().entities())
        plugins = self._plugins()
        lines = []
        if assignment.missing:
            lines.append("balance: missing roles " + ", ".join(assignment.missing))
        for finding in assignment.findings:
            lines.append(f"balance: {finding.code} {finding.entity_uid} {finding.detail}".strip())
        for sources in assignment.sources.values():
            for source in sources:
                if plugins is None or plugins.device_owner(source.device_uid) is None:
                    lines.append(f"balance: source_not_present {source.entity_uid}")
        if plugins is not None:
            for role in plugins.role_findings():
                lines.append(
                    f"balance: {role.code} {role.instance} {role.device_key} {role.point}"
                    f" {role.reason}".strip()
                )
        return [(line, line) for line in lines]

"""A StatusProvider with canned data, and a request helper that sees every escaping exception."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime

import httpx

from confluxius.core.bus import EventBus
from confluxius.core.history import HistoryRead
from confluxius.core.registry import DeviceRecord, EntityRecord
from confluxius.core.state import State
from confluxius.web.provider import GroupDiagnostics, Health, IntegrationInfo, PluginInfo

T0 = datetime(2026, 11, 17, 11, 0, tzinfo=UTC)


def default_health() -> Health:
    return Health(
        status="ok",
        mode="normal",
        version="0.0.0",
        plugin_api_version="1.0",
        started_at=T0,
        uptime_seconds=1.5,
        groups={"web": "running"},
        loop={"max_lag": 0.0},
        database=None,
        config_problems=(),
    )


@dataclass
class FakeProvider:
    device_records: list[DeviceRecord] = field(default_factory=list)
    entity_records: list[EntityRecord] = field(default_factory=list)
    state_records: list[State] = field(default_factory=list)
    plugin_infos: list[PluginInfo] = field(default_factory=list)
    integration_infos: list[IntegrationInfo] = field(default_factory=list)
    device_instance_map: dict[str, str] = field(default_factory=dict)
    removed_devices: list[str] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    log_entries: list[dict[str, str | int]] = field(default_factory=list)
    diagnostics_by_device: dict[str, list[GroupDiagnostics]] = field(default_factory=dict)
    raw_values_by_device: dict[str, dict] = field(default_factory=dict)
    health_value: Health = field(default_factory=default_health)
    history_result: HistoryRead | None = None
    history_ready: bool = True
    history_calls: list = field(default_factory=list)
    keep_days: int = 7
    statistics_result: list | None = None
    statistics_ready: bool = True
    statistics_calls: list = field(default_factory=list)
    statistics_error: Exception | None = None
    fail_health: bool = False
    bus: EventBus = field(default_factory=EventBus)
    configured_roles: set[str] = field(default_factory=set)  # entity uids with a config role
    balance_result: list | None = None
    balance_calls: list = field(default_factory=list)
    balance_error: Exception | None = None
    balance_now_result: object = None
    energy_result: object = None
    energy_calls: list = field(default_factory=list)
    balance_assignment_result: object = None
    closing_rows: list = field(default_factory=list)
    closings_ready: bool = True
    today_day: str = "2026-11-22"
    closings_calls: list = field(default_factory=list)
    displays: dict = field(default_factory=dict)  # device uid -> EffectiveDisplay

    def health(self) -> Health:
        if self.fail_health:
            raise RuntimeError("hidden-value")
        return self.health_value

    def devices(self) -> list[DeviceRecord]:
        return list(self.device_records)

    def device_order(self) -> list[str]:
        return list(self.order)

    def device(self, uid: str) -> DeviceRecord | None:
        return next((d for d in self.device_records if d.uid == uid), None)

    def entities(self, device_uid: str | None = None) -> list[EntityRecord]:
        return [e for e in self.entity_records if device_uid in (None, e.device_uid)]

    def entity(self, entity_id: str) -> EntityRecord | None:
        return next((e for e in self.entity_records if e.entity_id == entity_id), None)

    def entity_by_uid(self, uid: str) -> EntityRecord | None:
        return next((e for e in self.entity_records if e.uid == uid), None)

    def set_entity_name(self, entity_id: str, name: str | None) -> EntityRecord | None:
        record = self.entity(entity_id)
        if record is None:
            return None
        named = replace(record, overrides=replace(record.overrides, name=name))
        self.entity_records[self.entity_records.index(record)] = named
        return named

    def states(self) -> list[State]:
        return list(self.state_records)

    def state(self, entity_uid: str) -> State | None:
        return next((s for s in self.state_records if s.entity_uid == entity_uid), None)

    def plugins(self) -> list[PluginInfo]:
        return list(self.plugin_infos)

    def device_instance(self, uid: str) -> str | None:
        return self.device_instance_map.get(uid)

    def remove_device(self, uid: str) -> None:
        self.removed_devices.append(uid)

    def integrations(self) -> list[IntegrationInfo]:
        return list(self.integration_infos)

    def logs(self, after: int = 0) -> list[dict[str, str | int]]:
        return [e for e in self.log_entries if int(e["seq"]) > after]

    def statistics_available(self):
        return self.statistics_ready

    async def statistics(self, entity_uid, start, end, period):
        self.statistics_calls.append((entity_uid, start, end, period))
        if self.statistics_error is not None:
            raise self.statistics_error
        return self.statistics_result

    def history_available(self):
        return self.history_ready

    async def history(self, entity_uid, start, end, max_points):
        self.history_calls.append((entity_uid, start, end, max_points))
        return self.history_result

    async def balance(self, start, end, period):
        self.balance_calls.append((start, end, period))
        if self.balance_error is not None:
            raise self.balance_error
        return self.balance_result if self.statistics_ready else None

    async def energy_view(self, span, day):
        self.energy_calls.append((span, day))
        return self.energy_result if self.statistics_ready else None

    def local_today(self):
        return date.fromisoformat(self.today_day)

    def balance_now(self):
        return self.balance_now_result

    def balance_assignment(self):
        return self.balance_assignment_result

    def closings_available(self):
        return self.closings_ready

    def closings_today(self):
        return self.today_day

    async def closings_range(self, first_day, last_day, *, all_versions):
        self.closings_calls.append((first_day, last_day, all_versions))
        rows = [r for r in self.closing_rows if first_day <= r.day <= last_day]
        if all_versions:
            return rows
        newest = {}
        for row in rows:
            newest[row.day] = max(newest.get(row.day, row), row, key=lambda r: r.version)
        return sorted(newest.values(), key=lambda r: r.day)

    async def closing_versions(self, day):
        return sorted((r for r in self.closing_rows if r.day == day), key=lambda r: r.version)

    def role_source(self, record: EntityRecord) -> str:
        return "config" if record.uid in self.configured_roles else "profile"

    def device_display(self, uid: str):
        return self.displays.get(uid)

    def raw_keep_days(self, entity_uid):
        return self.keep_days if self.history_ready else None

    def diagnostics(self, device_uid: str) -> list[GroupDiagnostics] | None:
        if self.device(device_uid) is None:
            return None
        return list(self.diagnostics_by_device.get(device_uid, []))

    def raw_values(self, device_uid: str) -> dict | None:
        if self.device(device_uid) is None:
            return None
        return self.raw_values_by_device.get(device_uid, {"kind": "none"})


async def request(
    app,
    path: str,
    *,
    host: str = "127.0.0.1:8470",
    method: str = "GET",
    headers: dict[str, str] | None = None,
    json: object = None,
    content: bytes | None = None,
    client: tuple[str, int] = ("127.0.0.1", 50000),
) -> httpx.Response:
    transport = httpx.ASGITransport(app=app, client=client)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8470") as client_:
        return await client_.request(
            method, path, headers={"Host": host, **(headers or {})}, json=json, content=content
        )

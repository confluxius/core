import dataclasses
from decimal import Decimal

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry, entity_uid
from confluxius.core.scheduler import Scheduler
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.plugin_api import (
    API_VERSION,
    DeviceIntegration,
    DeviceProfile,
    Discovery,
    EntityDescription,
    EntityType,
    PluginError,
    PluginKind,
    PointResult,
    ProfilePoint,
    ProfileVariant,
    Quality,
    Verification,
)
from confluxius.plugins.context import HostContext

SENSOR = EntityDescription(
    point="energy",
    name="Energy",
    entity_type=EntityType.SENSOR,
    measurement_class="energy",
    unit="kWh",
    value_behavior="total_increasing",
)


def stream_profile(variant_name="stream"):
    point = ProfilePoint(
        name="energy",
        entity=SENSOR,
        stages={"decode": {"type": "u16"}, "plausible": {"monotonic": True}},
    )
    variant = ProfileVariant(
        name=variant_name, transport="meter", points={"energy": {"address": 0}}
    )
    return DeviceProfile(
        key="m",
        manufacturer="m",
        model="m",
        firmware_from=None,
        firmware_to=None,
        verification=Verification.UNVERIFIED,
        points={"energy": point},
        variants={variant_name: variant},
        test_cases=(),
    )


def make(with_scheduler=True, kind=PluginKind.DEVICE):
    clock = FakeClock()
    bus = EventBus()
    registry = Registry(default_catalog())
    selector = SourceSelector(clock, bus, hold_seconds=60)
    states = StateManager(clock, bus, observer=selector.observe)
    scheduler = Scheduler(clock)
    ctx = HostContext(
        plugin_id="meter",
        instance_id="m1",
        settings={},
        profiles=(),
        kind=kind,
        clock=clock,
        bus=bus,
        registry=registry,
        states=states,
        sources=selector,
        record_push=scheduler.record_push if with_scheduler else None,
    )
    uid = ctx.register_device(Discovery(device_key="SN1", name="Meter", entities=(SENSOR,)))
    return ctx, states, scheduler, uid


def test_evaluate_returns_results_without_publishing():
    ctx, states, _scheduler, _uid = make()
    result = ctx.evaluate("SN1", stream_profile(), {"energy": (500,)})
    assert result == {"energy": PointResult(Decimal(500), Quality.VALID, None)}
    assert states.get(entity_uid("meter", "SN1", "energy")) is None


def test_evaluate_records_last_run():
    ctx, _states, scheduler, uid = make()
    ctx.evaluate("SN1", stream_profile(), {"energy": (500,)})
    (run,) = scheduler.last_runs_for_device(uid)
    assert run.group == "telegram"
    assert run.error is None
    assert set(run.points) == {"energy"}
    assert run.points["energy"][1].value == Decimal(500)
    assert scheduler.push_runs("m1") == [run]
    stats = scheduler.stats_for_device(uid)["telegram"]
    assert (stats.runs, stats.errors, stats.last_error) == (1, 0, None)
    scheduler.remove("m1")
    assert scheduler.last_runs_for_device(uid) == []


def test_evaluate_keeps_one_run_per_group():
    ctx, _states, scheduler, uid = make()
    ctx.evaluate("SN1", stream_profile(), {"energy": (500,)})
    ctx.evaluate("SN1", stream_profile(), {"energy": (501,)})
    ctx.evaluate("SN1", stream_profile(), {"energy": (502,)}, group="other")
    runs = scheduler.last_runs_for_device(uid)
    assert sorted(r.group for r in runs) == ["other", "telegram"]
    assert scheduler.stats_for_device(uid)["telegram"].runs == 2


def test_evaluate_uses_last_valid():
    ctx, _states, _scheduler, _uid = make()
    ctx.evaluate("SN1", stream_profile(), {"energy": (500,)})
    result = ctx.evaluate("SN1", stream_profile(), {"energy": (400,)})
    assert result["energy"].quality is Quality.IMPLAUSIBLE
    assert result["energy"].value == Decimal(500)
    assert ctx.evaluate("SN1", stream_profile(), {"energy": (600,)})["energy"].value == 600


def test_evaluate_without_scheduler_still_works():
    ctx, _states, _scheduler, _uid = make(with_scheduler=False)
    assert ctx.evaluate("SN1", stream_profile(), {"energy": (1,)})["energy"].value == 1


def test_evaluate_unknown_device():
    ctx, _states, _scheduler, _uid = make()
    with pytest.raises(PluginError) as error:
        ctx.evaluate("other", stream_profile(), {"energy": (1,)})
    assert error.value.code == "unknown_device"


def test_evaluate_needs_stream_variant():
    ctx, _states, _scheduler, _uid = make()
    with pytest.raises(PluginError) as error:
        ctx.evaluate("SN1", stream_profile("read"), {"energy": (1,)})
    assert error.value.code == "no_stream_variant"


def test_evaluate_chain_failure_is_a_plugin_error_without_text(monkeypatch):
    ctx, _states, scheduler, uid = make()

    def boom(*args, **kwargs):
        raise RuntimeError("secret meter 1234")

    monkeypatch.setattr("confluxius.plugins.context.evaluate_group", boom)
    with pytest.raises(PluginError) as error:
        ctx.evaluate("SN1", stream_profile(), {"energy": (1,)})
    assert error.value.code == "processing_failed"
    assert "secret" not in str(error.value) and error.value.__cause__ is None
    (run,) = scheduler.last_runs_for_device(uid)
    assert (run.error, run.error_type) == ("processing_failed", "RuntimeError")


def test_evaluate_after_close():
    ctx, _states, _scheduler, _uid = make()
    ctx.close()
    with pytest.raises(PluginError) as error:
        ctx.evaluate("SN1", stream_profile(), {"energy": (1,)})
    assert error.value.code == "closed"


def test_describe_default_empty():
    class Meter(DeviceIntegration):
        async def setup(self, context):
            pass

        async def discover(self):
            raise NotImplementedError

    assert Meter().describe() == {}


def test_api_version():
    assert API_VERSION == "0.33.2"
    assert dataclasses.is_dataclass(PointResult)


def test_evaluate_after_stop_recording_does_not_record():
    ctx, _states, scheduler, uid = make()
    ctx.evaluate("SN1", stream_profile(), {"energy": (1,)})
    scheduler.remove("m1")
    ctx.stop_recording()
    ctx.evaluate("SN1", stream_profile(), {"energy": (2,)})  # run() still pushing
    assert scheduler.last_runs_for_device(uid) == []
    assert scheduler.push_runs("m1") == []


def test_push_stats_start_at_zero_after_restart():
    ctx, _states, scheduler, uid = make()
    ctx.evaluate("SN1", stream_profile(), {"energy": (1,)})
    scheduler.remove("m1")
    ctx.stop_recording()
    ctx2 = HostContext(**{**ctx_args(ctx), "record_push": scheduler.record_push})
    ctx2.register_device(Discovery(device_key="SN1", name="Meter", entities=(SENSOR,)))
    ctx2.evaluate("SN1", stream_profile(), {"energy": (1,)})
    assert scheduler.stats_for_device(uid)["telegram"].runs == 1


def ctx_args(ctx):
    return {
        "plugin_id": ctx.plugin_id,
        "instance_id": ctx.instance_id,
        "settings": {},
        "profiles": (),
        "kind": ctx.kind,
        "clock": ctx._clock,
        "bus": ctx._bus,
        "registry": ctx._registry,
        "states": ctx._states,
        "sources": ctx._sources,
    }


def test_evaluate_group_conflict_with_interval_group(monkeypatch):
    ctx, _states, scheduler, uid = make()

    class Job:
        device_uid = uid

        class group:
            name = "fast"

    scheduler._tasks[("m1", "fast")] = type("T", (), {"job": Job})()
    with pytest.raises(PluginError) as error:
        ctx.evaluate("SN1", stream_profile(), {"energy": (1,)}, group="fast")
    assert error.value.code == "group_conflict"


def test_evaluate_failure_logs_only_the_type(monkeypatch, caplog):
    ctx, _states, _scheduler, _uid = make()
    monkeypatch.setattr(
        "confluxius.plugins.context.evaluate_group",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("secret")),
    )
    with caplog.at_level("WARNING"), pytest.raises(PluginError):
        ctx.evaluate("SN1", stream_profile(), {"energy": (1,)})
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text


def test_evaluate_failures_are_logged_once_a_minute_with_the_count(monkeypatch, caplog):
    import asyncio
    import logging

    ctx, _states, _scheduler, _uid = make()

    def boom(*args, **kwargs):
        raise RuntimeError("secret meter 1234")

    monkeypatch.setattr("confluxius.plugins.context.evaluate_group", boom)

    def fail(times):
        for _ in range(times):
            with pytest.raises(PluginError):
                ctx.evaluate("SN1", stream_profile(), {"energy": (1,)})

    with caplog.at_level(logging.WARNING):
        fail(50)
        asyncio.run(ctx._clock.advance(61))
        fail(1)
    messages = [r.getMessage() for r in caplog.records if "evaluate failed" in r.getMessage()]
    assert messages == [
        "evaluate failed: RuntimeError count=1",
        "evaluate failed: RuntimeError count=50",
    ]
    assert "secret" not in caplog.text


def test_a_swapped_meter_is_read_again_after_ten_minutes():
    ctx, _states, _scheduler, _uid = make()
    ctx.evaluate("SN1", stream_profile(), {"energy": (9000,)})
    qualities = []
    for minute in range(12):
        ctx._clock._move_to(1000.0 + 60 * minute)
        result = ctx.evaluate("SN1", stream_profile(), {"energy": (minute,)})
        qualities.append(result["energy"].quality)
    assert qualities == [Quality.IMPLAUSIBLE] * 11 + [Quality.VALID]

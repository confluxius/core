import json
import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from confluxius.core.history import HistoryRead, RawPoint
from confluxius.core.registry import DeviceRecord, EntityOverrides, EntityRecord
from confluxius.core.state import State
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType, Flag, Quality
from confluxius.web.provider import (
    ConfigVersionStatus,
    Health,
    IntegrationInfo,
    PluginInfo,
    Problem,
)
from confluxius.web.serialize import (
    device_json,
    entity_json,
    error_body,
    health_json,
    history_json,
    integration_json,
    json_params,
    plugin_json,
    problem_json,
    state_json,
    time_json,
    value_json,
)

T0 = datetime(2026, 11, 17, 11, 0, tzinfo=UTC)

ERROR_CODES = [
    "not_found",
    "method_not_allowed",
    "unknown_device",
    "unknown_entity",
    "invalid_parameter",
    "too_many_streams",
    "host_not_allowed",
    "internal_error",
    "history_unavailable",
    "statistics_unavailable",
]


@pytest.fixture
def translator(tmp_path):
    (tmp_path / "en.json").write_text(
        json.dumps({"entity.ac_power": "AC power", "name": "Demo", "value.ac.idle": "Idle"}),
        encoding="utf-8",
    )
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    result.load_namespace("plugin.demo", tmp_path)
    return result


def _record(**extra):
    return EntityRecord(
        uid="demo:d:ac",
        device_uid="demo:d",
        entity_id="sensor.d_ac",
        description=EntityDescription(
            point="ac",
            name="plugin.demo.entity.ac_power",
            entity_type=EntityType.SENSOR,
            measurement_class="power",
            unit="W",
        ),
        **extra,
    )


def test_decimal_survives_exactly():
    kind, value = value_json(Decimal("0.1000000000000000000001"))
    assert (kind, value) == ("decimal", "0.1000000000000000000001")
    assert Decimal(json.loads(json.dumps(value))) == Decimal("0.1000000000000000000001")


@pytest.mark.parametrize(
    "value, expected",
    [(True, ("bool", True)), ("on", ("text", "on")), (None, ("none", None))],
)
def test_other_value_types(value, expected):
    assert value_json(value) == expected


def test_times_are_utc_with_z():
    moment = datetime(2026, 11, 17, 12, 0, tzinfo=timezone(timedelta(hours=1)))
    assert time_json(moment) == "2026-11-17T11:00:00Z"
    with pytest.raises(ValueError):
        time_json(datetime(2026, 11, 17, 12, 0))


def test_state_json_shape():
    state = State(
        entity_uid="p:d:x",
        value=Decimal("5.0"),
        measured_at=T0,
        received_at=T0,
        quality=Quality.STALE,
        flags=frozenset({Flag.RESTORED}),
    )
    assert state_json(state, "sensor.d_x") == {
        "entity_uid": "p:d:x",
        "entity_id": "sensor.d_x",
        "value_type": "decimal",
        "value": "5.0",
        "measured_at": "2026-11-17T11:00:00Z",
        "received_at": "2026-11-17T11:00:00Z",
        "quality": "stale",
        "flags": ["restored"],
    }


def test_state_json_sorts_flags_and_allows_unknown_entity_id():
    state = State(
        entity_uid="p:d:x",
        value=None,
        measured_at=T0,
        received_at=T0,
        quality=Quality.UNAVAILABLE,
        flags=frozenset({Flag.RESTORED, Flag.PENDING}),
    )
    data = state_json(state, None)
    assert data["flags"] == ["pending", "restored"]
    assert data["entity_id"] is None
    assert (data["value_type"], data["value"]) == ("none", None)


def test_device_json_shape():
    record = DeviceRecord(
        uid="demo:d",
        integration="demo",
        device_key="d",
        name="Inverter",
        manufacturer="Acme",
        model="X1",
        firmware="1.2",
    )
    assert device_json(record) == {
        "uid": "demo:d",
        "integration": "demo",
        "device_key": "d",
        "name": "Inverter",
        "manufacturer": "Acme",
        "model": "X1",
        "firmware": "1.2",
        "instance": None,
        "orphaned": False,
        "display": None,
    }
    assert device_json(record, instance="zaehler", orphaned=True)["instance"] == "zaehler"


def test_entity_json_uses_key_and_english_fallback(translator):
    data = entity_json(_record(), translator)
    assert (data["name"], data["name_key"], data["name_en"]) == (
        None,
        "plugin.demo.entity.ac_power",
        "AC power",
    )


def test_entity_json_full_shape_with_override(translator):
    data = entity_json(
        _record(overrides=EntityOverrides(name="Roof", enabled=False), orphaned=True),
        translator,
    )
    assert data == {
        "uid": "demo:d:ac",
        "entity_id": "sensor.d_ac",
        "device_uid": "demo:d",
        "point": "ac",
        "name": "Roof",
        "name_key": "plugin.demo.entity.ac_power",
        "name_en": "AC power",
        "name_text": "AC power",
        "name_params": {},
        "entity_type": "sensor",
        "measurement_class": "power",
        "unit": "W",
        "value_behavior": "measurement",
        "sign_convention": "none",
        "role": "none",
        "role_source": "profile",
        "source_rank": 1,
        "orphaned": True,
        "enabled": False,
        "value_texts": {},
    }


def test_entity_json_has_the_texts_of_its_values(translator):
    assert entity_json(_record(), translator, "demo")["value_texts"] == {"idle": "Idle"}


def test_error_body_has_code_params_and_english_message(translator):
    body = error_body("unknown_entity", translator, entity_id="sensor.x")
    assert body["error"]["code"] == "unknown_entity"
    assert body["error"]["params"] == {"entity_id": "sensor.x"}
    assert "sensor.x" in body["error"]["message"]


@pytest.mark.parametrize("code", ERROR_CODES)
def test_every_error_code_has_a_message(translator, code):
    params = {"entity_id": "e", "uid": "u", "name": "n", "limit": 4}
    message = error_body(code, translator, **params)["error"]["message"]
    assert message and not message.startswith("core.api.error")


def test_error_keys_exist_in_german_too():
    de = json.loads((CORE_LOCALES / "de.json").read_text(encoding="utf-8"))
    assert all(f"api.error.{code}" in de for code in ERROR_CODES)


def test_json_params_converts_non_primitives_recursively():
    class Odd:
        def __str__(self):
            return "odd"

    result = json_params(
        {"a": 1, "b": "x", "c": None, "d": True, "e": 1.5, "f": Odd(), "g": [Decimal(1), Odd()]}
    )
    assert result == {
        "a": 1,
        "b": "x",
        "c": None,
        "d": True,
        "e": 1.5,
        "f": "odd",
        "g": ["1", "odd"],
    }


def test_problem_json_minimal_and_full(translator):
    minimal = Problem(
        code="not_found", params={"seconds": 5}, message_key="core.api.error.not_found"
    )
    data = problem_json(minimal, translator)
    assert data == {
        "code": "not_found",
        "params": {"seconds": 5},
        "message": translator.translate("core.api.error.not_found", "en"),
    }
    full = Problem(
        code="c",
        params={},
        message_key="core.api.error.not_found",
        path=("a", 2),
        file="x.yaml",
        line=3,
    )
    data = problem_json(full, translator)
    assert (data["path"], data["file"], data["line"]) == (["a", 2], "x.yaml", 3)


def test_plugin_and_integration_json(translator):
    problem = Problem(code="c", params={}, message_key="core.api.error.not_found")
    plugin = PluginInfo(
        id="demo",
        version="1.0",
        kind="integration",
        name_key="plugin.demo.name",
        accepted=False,
        problems=(problem,),
        warnings=(),
    )
    data = plugin_json(plugin, translator)
    assert data["id"] == "demo" and data["accepted"] is False
    assert data["name_key"] == "plugin.demo.name" and data["name_en"] == "Demo"
    assert [p["code"] for p in data["problems"]] == ["c"] and data["warnings"] == []

    info = IntegrationInfo(
        id="i1",
        plugin="demo",
        state="retrying",
        attempts=2,
        next_retry_in=1.5,
        problem=problem,
        issues=(problem,),
    )
    data = integration_json(info, translator)
    assert data["state"] == "retrying" and data["next_retry_in"] == 1.5
    assert data["problem"]["code"] == "c" and len(data["issues"]) == 1
    idle = IntegrationInfo(
        id="i1",
        plugin="demo",
        state="running",
        attempts=0,
        next_retry_in=None,
        problem=None,
        issues=(),
    )
    assert integration_json(idle, translator)["problem"] is None


def test_health_json(translator):
    health = Health(
        status="ok",
        mode=None,
        version="0.1",
        plugin_api_version="0.2.0",
        started_at=T0,
        uptime_seconds=12.5,
        groups={"web": "running"},
        loop={"max": 0.01},
        database={"bytes": 10, "failed_writes": 0},
        config_problems=(),
    )
    assert health_json(health, translator) == {
        "status": "ok",
        "mode": None,
        "version": "0.1",
        "plugin_api_version": "0.2.0",
        "started_at": "2026-11-17T11:00:00Z",
        "uptime_seconds": 12.5,
        "groups": {"web": "running"},
        "loop": {"max": 0.01},
        "database": {"bytes": 10, "failed_writes": 0},
        "config_problems": [],
        "time": None,
        "load": {},
        "history": None,
        "statistics": None,
        "backup": None,
        "commands": None,
        "auth": None,
        "series": None,
        "config_version": None,
    }


def _health(**extra):
    return Health(
        status="ok",
        mode="normal",
        version="0.1",
        plugin_api_version="0.2.0",
        started_at=T0,
        uptime_seconds=1.0,
        groups={},
        loop={},
        database=None,
        config_problems=(),
        **extra,
    )


def test_health_json_carries_the_config_version(translator):
    status = ConfigVersionStatus(3, "2026-11-21T12:00:00Z", 2, 1, True)
    assert health_json(_health(config_version=status), translator)["config_version"] == {
        "active_revision": 3,
        "activated_at": "2026-11-21T12:00:00Z",
        "loaded_revision": 2,
        "drafts": 1,
        "restart_required": True,
    }


def test_health_json_without_versions(translator):
    data = health_json(_health(config_version=None), translator)
    assert data["config_version"] is None
    assert json.loads(json.dumps(data))["config_version"] is None


def test_value_json_rejects_unknown_types():
    with pytest.raises(TypeError):
        value_json(1.5)


def test_json_params_non_finite_and_sets():
    params = json_params({"a": float("nan"), "b": float("inf"), "c": {"y", "x"}, "d": 2.5})
    assert params == {"a": "nan", "b": "inf", "c": ["x", "y"], "d": 2.5}
    json.dumps(params, allow_nan=False)  # must not raise


def test_entity_json_passes_name_params_to_the_text(translator, tmp_path):
    (tmp_path / "en.json").write_text(
        json.dumps({"entity.relay": "Relay {channel}"}), encoding="utf-8"
    )
    translator.load_namespace("plugin.demo", tmp_path)
    record = _record()
    description = replace(
        record.description, name="plugin.demo.entity.relay", name_params={"channel": "2"}
    )
    data = entity_json(replace(record, description=description), translator)
    assert data["name_en"] == "Relay 2" and data["name_params"] == {"channel": "2"}


def test_counters_reach_the_integration_json(translator):
    info = IntegrationInfo(
        id="x1",
        plugin="mqtt_export",
        state="running",
        attempts=1,
        next_retry_in=None,
        problem=None,
        issues=(),
        counters={"sent": 3, "coalesced": 1},
    )
    assert integration_json(info, translator)["counters"] == {"sent": 3, "coalesced": 1}
    plain = IntegrationInfo(
        id="i", plugin="p", state="running", attempts=1, next_retry_in=None, problem=None, issues=()
    )
    assert integration_json(plain, translator)["counters"] == {}


def test_entity_json_looks_the_name_up_in_the_plugin_namespace(translator, tmp_path):
    (tmp_path / "en.json").write_text(json.dumps({"entity.relay": "Relay"}), encoding="utf-8")
    translator.load_namespace("plugin.demo", tmp_path)
    record = _record()
    record = replace(record, description=replace(record.description, name="entity.relay"))
    assert entity_json(record, translator, plugin="demo")["name_en"] == "Relay"
    assert entity_json(record, translator)["name_en"] == "entity.relay"


def test_the_times_of_stored_points_read_like_all_other_times():
    rng = random.Random(5)
    moments = [0, 999, 1000, 86_399_999, 86_400_000, -1, -86_400_000, 951_782_400_000]
    moments += [rng.randrange(-(10**12), 4 * 10**12) for _ in range(500)]
    points = [RawPoint(ts, None, Quality.UNAVAILABLE) for ts in moments]
    now = datetime(2026, 12, 29, tzinfo=UTC)

    body = history_json("sensor.a", now, now, HistoryRead(points, False))

    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    expected = [time_json(epoch + timedelta(milliseconds=ts)) for ts in moments]
    assert [point["t"] for point in body["points"]] == expected

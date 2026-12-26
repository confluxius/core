import asyncio
import inspect
import json
from datetime import timedelta
from decimal import Decimal
from urllib.parse import quote

import pytest
from starlette.exceptions import HTTPException
from starlette.routing import Route
from web_fakes import T0, FakeProvider, request

from confluxius.core.history import HistoryRead, RawPoint
from confluxius.core.processing import Outcome, Step
from confluxius.core.registry import DeviceRecord, EntityRecord
from confluxius.core.scheduler import JobStats, LastRun, RequestOutcome
from confluxius.core.state import State
from confluxius.core.statistics import PeriodStat
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType, Quality
from confluxius.web.api import GuardMiddleware, create_app, host_allowed
from confluxius.web.provider import GroupDiagnostics, IntegrationInfo, PluginInfo, Problem
from confluxius.web.serialize import diagnostics_json

DEVICE_UID = "my%2Fplugin:dev%3A1"


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


def _device(uid=DEVICE_UID):
    return DeviceRecord(uid=uid, integration="demo", device_key="d", name="Inverter")


def _entity(uid="demo:d:ac", device_uid="demo:d", entity_id="sensor.d_ac"):
    return EntityRecord(
        uid=uid,
        device_uid=device_uid,
        entity_id=entity_id,
        description=EntityDescription(
            point="ac",
            name="plugin.demo.entity.ac_power",
            entity_type=EntityType.SENSOR,
            measurement_class="power",
            unit="W",
        ),
    )


def _state(uid="demo:d:ac"):
    return State(
        entity_uid=uid,
        value=Decimal("230.5"),
        measured_at=T0,
        received_at=T0,
        quality=Quality.VALID,
    )


def call(app, path, **kwargs):
    return asyncio.run(request(app, path, **kwargs))


@pytest.fixture
def app(translator):
    return create_app(FakeProvider(), translator)


@pytest.fixture
def app_with_state(translator):
    provider = FakeProvider(entity_records=[_entity()], state_records=[_state()])
    return create_app(provider, translator)


@pytest.fixture
def app_with_device(translator):
    return create_app(FakeProvider(device_records=[_device()]), translator)


@pytest.fixture
def app_with_logs(translator):
    entries = [
        {
            "seq": seq,
            "level": "INFO" if seq % 2 else "WARNING",
            "name": "demo",
            "message": f"entry {seq}",
        }
        for seq in range(1, 11)
    ]
    return create_app(FakeProvider(log_entries=entries), translator)


@pytest.fixture
def app_with_integration(translator):
    info = IntegrationInfo(
        id="demo-1",
        plugin="demo",
        state="running",
        attempts=0,
        next_retry_in=None,
        problem=None,
        issues=(
            Problem(
                code="required",
                params={"field": "host"},
                message_key="core.plugin.error.setup_timeout",
                path=("host",),
            ),
        ),
    )
    return create_app(FakeProvider(integration_infos=[info]), translator)


@pytest.fixture
def app_with_failing_provider(translator):
    return create_app(FakeProvider(fail_health=True), translator)


def test_every_endpoint_is_a_coroutine(app):
    routes = [route for route in app.routes if isinstance(route, Route)]
    assert routes
    for route in routes:
        assert inspect.iscoroutinefunction(route.endpoint), route.path


def test_states_list_values_as_strings(app_with_state):
    response = call(app_with_state, "/api/v1/states")
    assert response.status_code == 200
    assert response.json()["items"][0]["value"] == "230.5"
    assert response.json()["items"][0]["entity_id"] == "sensor.d_ac"


def test_state_of_known_entity_without_state_is_null(translator):
    app = create_app(FakeProvider(entity_records=[_entity()]), translator)
    response = call(app, "/api/v1/states/sensor.d_ac")
    assert response.status_code == 200
    assert response.json() == {"entity_id": "sensor.d_ac", "state": None}


def test_single_state_and_unknown_state_entity(app_with_state):
    assert call(app_with_state, "/api/v1/states/sensor.d_ac").json()["value"] == "230.5"
    response = call(app_with_state, "/api/v1/states/sensor.nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "unknown_entity"


def test_health_devices_entities_plugins(translator):
    plugin = PluginInfo(
        id="demo",
        version="1.0.0",
        kind="integration",
        name_key="plugin.demo.name",
        accepted=True,
        problems=(),
        warnings=(),
    )
    provider = FakeProvider(
        device_records=[_device()],
        entity_records=[_entity(), _entity("demo:x:y", "other", "sensor.x_y")],
        plugin_infos=[plugin],
    )
    app = create_app(provider, translator)
    assert call(app, "/api/v1/health").json()["status"] == "ok"
    assert len(call(app, "/api/v1/devices").json()["items"]) == 1
    assert len(call(app, "/api/v1/entities").json()["items"]) == 2
    items = call(app, "/api/v1/entities?device=demo:d").json()["items"]
    assert [e["entity_id"] for e in items] == ["sensor.d_ac"]
    assert call(app, "/api/v1/entities/sensor.d_ac").json()["uid"] == "demo:d:ac"
    assert call(app, "/api/v1/plugins").json()["items"][0]["id"] == "demo"


def test_unknown_device_is_a_coded_error(app):
    response = call(app, "/api/v1/devices/nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "unknown_device"
    assert response.json()["error"]["params"] == {"uid": "nope"}


def test_unknown_entity_is_a_coded_error(app):
    response = call(app, "/api/v1/entities/sensor.nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "unknown_entity"
    assert response.json()["error"]["params"] == {"entity_id": "sensor.nope"}


def test_device_uid_with_encoded_parts_is_found(app_with_device):
    # device uid "my%2Fplugin:dev%3A1" as stored; the client encodes "%" once more
    response = call(app_with_device, "/api/v1/devices/" + quote(DEVICE_UID, safe=""))
    assert response.status_code == 200
    assert response.json()["uid"] == DEVICE_UID


def test_unknown_route_and_method(app):
    assert call(app, "/api/v1/nothing").json()["error"]["code"] == "not_found"
    assert (
        call(app, "/api/v1/states", method="POST").json()["error"]["code"] == "method_not_allowed"
    )


def test_invalid_parameter_does_not_echo_input(app):
    response = call(app, "/api/v1/logs?limit=secret-looking-value")
    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "invalid_parameter",
        "params": {"name": "limit"},
        "message": response.json()["error"]["message"],
    }
    assert "secret-looking-value" not in response.text


def test_logs_returns_newest_limit_entries_ascending_filtered_by_level(app_with_logs):
    # fake logs: seq 1..10, odd seq INFO, even seq WARNING
    data = call(app_with_logs, "/api/v1/logs?after=2&limit=3&level=WARNING").json()
    assert [e["seq"] for e in data["items"]] == [6, 8, 10]
    assert data["last_seq"] == 10


def test_logs_defaults_and_empty(app_with_logs, app):
    data = call(app_with_logs, "/api/v1/logs").json()
    assert len(data["items"]) == 10
    assert call(app, "/api/v1/logs").json() == {"items": [], "last_seq": 0}


def test_integrations_never_contain_settings(app_with_integration):
    # IntegrationInfo has no settings field; guard against any value leaking into the response
    response = call(app_with_integration, "/api/v1/integrations")
    item = response.json()["items"][0]
    assert set(item) == {
        "attachment",
        "feedback",
        "id",
        "plugin",
        "state",
        "attempts",
        "next_retry_in",
        "problem",
        "issues",
        "counters",
        "editable",
        "value_problems",
        "link",
        "profile_check_state",
        "profile_file",
        "profile_newer",
        "profile_check",
        "profile_in_use",
        "title",
        "expects_device",
    }
    assert item["value_problems"] == []
    assert item["editable"] is False  # no integration service: nothing can be changed
    assert item["issues"][0]["code"] == "required"
    assert "hidden-value" not in response.text


def test_internal_error_hides_the_message(app_with_failing_provider, caplog):
    response = call(app_with_failing_provider, "/api/v1/health")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "hidden-value" not in response.text and "hidden-value" not in caplog.text
    assert "api request failed: RuntimeError /api/v1/health" in caplog.text


def test_foreign_host_header_is_rejected(app):
    response = call(app, "/api/v1/health", host="evil.example")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "host_not_allowed"


@pytest.mark.parametrize(
    "header", ["[::1]:8470", "[::1]", "LOCALHOST:8470", "127.0.0.1", "127.0.0.2:8470"]
)
def test_ipv6_loopback_host_header_is_accepted(header):
    assert host_allowed(header)


@pytest.mark.parametrize(
    "header", ["", "evil.example", "192.168.1.5:8470", "[::]:8470", "127.0.0.1.evil.example"]
)
def test_other_host_headers_are_refused(header):
    assert not host_allowed(header)


def test_no_documentation_pages(app):
    # /docs and /redoc are routes of the web UI now (its start page, or the notice that it is
    # not built); what must not exist are the generated pages
    for path in ("/openapi.json", "/api/v1/openapi.json"):
        assert call(app, path).status_code == 404
    for path in ("/docs", "/redoc"):
        text = call(app, path).text.lower()
        assert "swagger" not in text and "redoc.standalone" not in text


@pytest.mark.parametrize("query", ["limit=0", "limit=2001", "after=-1", "level=TRACE"])
def test_parameters_out_of_range_are_invalid(app, query):
    response = call(app, "/api/v1/logs?" + query)
    assert response.status_code == 422
    assert response.json()["error"]["params"] == {"name": query.split("=")[0]}


def test_responses_are_plain_json(app_with_state):
    response = call(app_with_state, "/api/v1/states")
    assert response.headers["content-type"].startswith("application/json")
    json.loads(response.text)


def _scope(kind="http"):
    return {"type": kind, "headers": [(b"host", b"127.0.0.1:8470")], "path": "/x"}


def test_guard_never_raises_after_the_response_has_started(translator):
    async def broken(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise RuntimeError("hidden-value")

    sent = []

    async def send(message):
        sent.append(message["type"])

    async def receive():
        return {"type": "http.disconnect"}

    guarded = GuardMiddleware(broken, translator)
    asyncio.run(guarded(_scope(), receive, send))
    assert sent == ["http.response.start"]


def test_guard_swallows_a_failing_send_while_answering(translator):
    async def broken(scope, receive, send):
        raise RuntimeError("hidden-value")

    async def send(message):
        raise OSError("client gone")

    async def receive():
        return {"type": "http.disconnect"}

    guarded = GuardMiddleware(broken, translator)
    asyncio.run(guarded(_scope(), receive, send))  # 500 path
    asyncio.run(guarded({**_scope(), "headers": [(b"host", b"evil.example")]}, receive, send))


def test_guard_passes_other_scope_types_through(translator):
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    guarded = GuardMiddleware(inner, translator)
    asyncio.run(guarded({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]


@pytest.mark.parametrize(
    "header", ["localhost", "localhost:8470", "127.0.0.1:1", "[::1]", "[::1]:8470"]
)
def test_host_allowed_accepts(header):
    assert host_allowed(header)


@pytest.mark.parametrize(
    "header",
    [
        "localhost]x",
        "[::1]x",
        "[::1]:",
        "[::1]:abc",
        "127.0.0.1:abc",
        "127.0.0.1:123456",
        "::1",
        "[::ffff:127.0.0.1]",
        "localhost:",
        "",
    ],
)
def test_host_allowed_rejects(header):
    assert not host_allowed(header)


@pytest.mark.parametrize(
    ("raised", "status", "code"), [(400, 400, "http_error"), (503, 500, "internal_error")]
)
def test_other_http_errors_keep_client_status_with_own_code(translator, raised, status, code):
    app = create_app(FakeProvider(), translator)

    async def boom(request):
        raise HTTPException(raised)

    app.router.routes.append(Route("/api/v1/boom", boom, methods=["GET"]))
    response = call(app, "/api/v1/boom")
    assert response.status_code == status
    error = response.json()["error"]
    assert error["code"] == code
    assert error["params"] == ({"status": 400} if code == "http_error" else {})


def _diagnostics(points, *, error=None):
    run = LastRun(
        group="main",
        started_at=T0,
        duration_seconds=0.25,
        error=error,
        points=points,
        error_type="RuntimeError" if error else None,
    )
    stats = JobStats(
        runs=1, skipped=0, errors=0, postprocess_errors=0, last_duration=0.25, last_error=error
    )
    return GroupDiagnostics(run=run, stats=stats)


def _app_with_diagnostics(translator, uid, points, **kwargs):
    record = DeviceRecord(uid=uid, integration="example_device", device_key="sn1", name="Inverter")
    provider = FakeProvider(
        device_records=[record], diagnostics_by_device={uid: [_diagnostics(points, **kwargs)]}
    )
    return create_app(provider, translator)


def test_diagnostics_shows_raw_steps_and_value(translator):
    steps = tuple(
        Step(stage, Decimal(value))
        for stage, value in [
            ("decode", "500"),
            ("invalid", "500"),
            ("combine", "500"),
            ("plausible", "500"),
            ("normalize", "5000"),
        ]
    )
    outcome = Outcome(Decimal(5000), Quality.VALID, None, steps)
    app = _app_with_diagnostics(translator, "example_device:sn1", {"ac_power": ((500,), outcome)})
    body = call(app, "/api/v1/devices/example_device%3Asn1/diagnostics").json()
    group = body["items"][0]
    assert group["group"] == "main"
    assert group["started_at"] == "2026-11-17T11:00:00Z"
    assert group["duration_seconds"] == 0.25
    assert group["error"] is None
    point = group["points"]["ac_power"]
    assert point["raw"] == [500]
    assert point["truncated"] is False
    assert [s["stage"] for s in point["steps"]] == [
        "decode",
        "invalid",
        "combine",
        "plausible",
        "normalize",
    ]
    assert point["steps"][-1]["value"] == "5000"
    assert point["value"] == "5000"
    assert point["quality"] == "valid"
    assert point["reason"] is None
    assert group["stats"]["runs"] == 1


def test_diagnostics_raw_forms(translator):
    outcome = Outcome(None, Quality.UNAVAILABLE, "undecodable", ())
    points = {
        "a": (b"\x01\xab", outcome),
        "b": ("text", outcome),
        "c": (Decimal("1.50"), outcome),
        "d": (None, outcome),
        "e": ((True, False), outcome),
    }
    app = _app_with_diagnostics(translator, "x:y", points)
    shown = call(app, "/api/v1/devices/x%3Ay/diagnostics").json()["items"][0]["points"]
    assert shown["a"]["raw"] == "01ab"
    assert shown["b"]["raw"] == "text"
    assert shown["c"]["raw"] == "1.50"
    assert shown["d"]["raw"] is None
    assert shown["e"]["raw"] == [True, False]
    assert shown["a"]["value"] is None
    assert shown["a"]["reason"] == "undecodable"


@pytest.mark.parametrize(
    "raw",
    ["x" * 1000, b"\x00" * 1000, tuple(range(1000))],
    ids=["text", "bytes", "registers"],
)
def test_diagnostics_truncates_long_raw(translator, raw):
    outcome = Outcome(None, Quality.UNAVAILABLE, "undecodable", ())
    app = _app_with_diagnostics(translator, "x:y", {"name": (raw, outcome)})
    point = call(app, "/api/v1/devices/x%3Ay/diagnostics").json()["items"][0]["points"]["name"]
    assert len(point["raw"]) == 256
    assert point["truncated"] is True


def test_diagnostics_raw_of_exactly_the_limit_is_not_truncated(translator):
    outcome = Outcome(None, Quality.UNAVAILABLE, "undecodable", ())
    app = _app_with_diagnostics(translator, "x:y", {"name": ("x" * 256, outcome)})
    point = call(app, "/api/v1/devices/x%3Ay/diagnostics").json()["items"][0]["points"]["name"]
    assert len(point["raw"]) == 256
    assert point["truncated"] is False


def test_diagnostics_exposes_the_error_code_only(translator):
    app = _app_with_diagnostics(translator, "x:y", {}, error="reader_failed")
    group = call(app, "/api/v1/devices/x%3Ay/diagnostics").json()["items"][0]
    assert group["error"] == "reader_failed"
    assert "RuntimeError" not in json.dumps(group)


def test_diagnostics_unknown_device(app):
    response = call(app, "/api/v1/devices/nope/diagnostics")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "unknown_device"
    assert response.json()["error"]["params"] == {"uid": "nope"}


def test_diagnostics_device_without_plan(app_with_device):
    uid = quote(DEVICE_UID, safe="")
    response = call(app_with_device, f"/api/v1/devices/{uid}/diagnostics")
    assert response.status_code == 200
    assert response.json() == {"items": []}


def _history_app(translator, result):
    provider = FakeProvider(entity_records=[_entity()], history_result=result)
    return create_app(provider, translator), provider


def test_history_returns_points_with_exact_values(translator):
    points = [
        RawPoint(1_700_000_000_000, Decimal("1E+400"), Quality.VALID),
        RawPoint(1_700_000_001_000, None, Quality.UNAVAILABLE),
    ]
    app, provider = _history_app(translator, HistoryRead(points, True))

    response = call(
        app,
        "/api/v1/history/sensor.d_ac?from=2026-11-21T00:00:00Z&to=2026-11-21T03:00:00%2B01:00"
        "&max_points=300&resolution=raw",
    )

    body = response.json()
    assert response.status_code == 200
    assert body["level"] == "raw"
    assert body["thinned"] is True and body["returned"] == 2
    assert body["points"][0] == {
        "t": "2023-11-14T22:13:20Z",
        "value_type": "decimal",
        "value": "1E+400",
        "quality": "valid",
    }
    assert body["points"][1]["quality"] == "unavailable"
    entity_uid, start, end, max_points = provider.history_calls[0]
    assert (entity_uid, max_points) == ("demo:d:ac", 300)
    assert start.isoformat() == "2026-11-21T00:00:00+00:00"
    assert end.utcoffset() is not None


def test_history_without_a_range_means_the_last_24_hours(translator):
    app, provider = _history_app(translator, HistoryRead([], False))

    response = call(app, "/api/v1/history/sensor.d_ac")

    _, start, end, max_points = provider.history_calls[0]
    assert response.status_code == 200 and response.json()["points"] == []
    assert end - start == timedelta(hours=24)
    assert max_points == 1000


def test_history_rejects_bad_parameters_and_unknown_or_unavailable(translator):
    app, _ = _history_app(translator, None)

    bad = [
        "from=gestern",
        "from=2026-11-21T00:00:00",
        "max_points=2",
        "max_points=5001",
        "from=2026-11-21T02:00:00Z&to=2026-11-21T01:00:00Z",
    ]
    for query in bad:
        assert call(app, f"/api/v1/history/sensor.d_ac?{query}").status_code == 422, query
    assert call(app, "/api/v1/history/sensor.nobody").status_code == 404
    unavailable = call(app, "/api/v1/history/sensor.d_ac")
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "history_unavailable"


def test_health_has_a_history_block(translator):
    from dataclasses import replace

    provider = FakeProvider()
    app = create_app(provider, translator)
    assert call(app, "/api/v1/health").json()["history"] is None

    provider.health_value = replace(provider.health_value, history={"written": 3, "dropped": 0})
    assert call(app, "/api/v1/health").json()["history"] == {"written": 3, "dropped": 0}


def test_history_accepts_a_plus_in_the_time_zone_as_written_in_the_docs(translator):
    app, provider = _history_app(translator, HistoryRead([], False))

    response = call(
        app,
        "/api/v1/history/sensor.d_ac?from=2026-11-21T01:00:00+01:00&to=2026-11-21T03:00:00+01:00"
        "&resolution=raw",
    )

    assert response.status_code == 200
    assert provider.history_calls[0][1].isoformat() == "2026-11-21T00:00:00+00:00"


def test_an_unavailable_history_answers_503_even_for_an_entity_the_registry_lacks(translator):
    provider = FakeProvider(history_ready=False, statistics_ready=False)
    app = create_app(provider, translator)

    response = call(app, "/api/v1/history/sensor.nobody")
    raw = call(
        create_app(FakeProvider(history_ready=False), translator),
        "/api/v1/history/sensor.nobody?resolution=raw",
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "history_unavailable"
    assert raw.status_code == 503
    assert raw.json()["error"]["code"] == "history_unavailable"


def _period(start="2026-11-21", **changes):
    values = {
        "hours": 24,
        "valid_seconds": 86400,
        "mean": Decimal("12.5"),
        "minimum": Decimal(1),
        "maximum": None,
        "increase": Decimal("2.5"),
        "energy_positive": None,
        "energy_negative": None,
    }
    values.update(changes)
    return PeriodStat(start=start, **values)


def _statistics_app(translator, result):
    provider = FakeProvider(entity_records=[_entity()], statistics_result=result)
    return create_app(provider, translator), provider


def test_statistics_returns_periods_with_exact_values(translator):
    app, provider = _statistics_app(translator, [_period(mean=Decimal("1E+400"))])

    response = call(
        app,
        "/api/v1/statistics/sensor.d_ac?period=day&from=2026-11-01T00:00:00Z"
        "&to=2026-11-22T00:00:00Z",
    )

    body = response.json()
    assert response.status_code == 200
    assert (body["entity_id"], body["period"]) == ("sensor.d_ac", "day")
    assert body["from"] == "2026-11-01T00:00:00Z" and body["to"] == "2026-11-22T00:00:00Z"
    assert body["items"] == [
        {
            "start": "2026-11-21",
            "hours": 24,
            "valid_seconds": 86400,
            "mean": "1E+400",
            "minimum": "1",
            "maximum": None,
            "increase": "2.5",
            "energy_positive": None,
            "energy_negative": None,
        }
    ]
    uid, start, end, period = provider.statistics_calls[0]
    assert (uid, period) == ("demo:d:ac", "day")
    assert start.isoformat() == "2026-11-01T00:00:00+00:00" and end.utcoffset() is not None


def test_statistics_defaults_depend_on_the_period(translator):
    expected = {"hour": 48 / 24, "day": 31, "month": 366}
    for period, days in expected.items():
        app, provider = _statistics_app(translator, [])

        response = call(app, f"/api/v1/statistics/sensor.d_ac?period={period}")

        _, start, end, _ = provider.statistics_calls[0]
        assert response.status_code == 200
        assert (end - start).total_seconds() == days * 86400, period
    app, provider = _statistics_app(translator, [])
    call(app, "/api/v1/statistics/sensor.d_ac?period=year")
    assert provider.statistics_calls[0][1].year == 1970
    app, provider = _statistics_app(translator, [])
    call(app, "/api/v1/statistics/sensor.d_ac")  # without a period: days
    assert provider.statistics_calls[0][3] == "day"


def test_statistics_rejects_bad_parameters_unknown_entities_and_no_statistics(translator):
    app, _ = _statistics_app(translator, [])

    bad = [
        "period=week",
        "period=day&from=gestern",
        "period=day&from=2026-11-21T00:00:00",
        "period=day&from=2026-11-21T02:00:00Z&to=2026-11-21T01:00:00Z",
        "period=hour&from=2020-01-01T00:00:00Z&to=2026-01-01T00:00:00Z",  # far above 10 000 hours
    ]
    for query in bad:
        assert call(app, f"/api/v1/statistics/sensor.d_ac?{query}").status_code == 422, query
    assert call(app, "/api/v1/statistics/sensor.nobody").status_code == 404

    off = create_app(FakeProvider(statistics_ready=False), translator)
    response = call(off, "/api/v1/statistics/sensor.nobody")  # not even looked up
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "statistics_unavailable"
    no_result, _ = _statistics_app(translator, None)
    assert call(no_result, "/api/v1/statistics/sensor.d_ac").status_code == 503


def test_health_has_a_statistics_block(translator):
    from dataclasses import replace

    provider = FakeProvider()
    app = create_app(provider, translator)
    assert call(app, "/api/v1/health").json()["statistics"] is None

    provider.health_value = replace(provider.health_value, statistics={"rows": 4, "errors": 0})
    assert call(app, "/api/v1/health").json()["statistics"] == {"rows": 4, "errors": 0}


def test_statistics_of_too_many_hourly_rows_answer_422(translator):
    from confluxius.core.statistics import TooManyRows

    provider = FakeProvider(entity_records=[_entity()], statistics_error=TooManyRows())
    app = create_app(provider, translator)

    response = call(app, "/api/v1/statistics/sensor.d_ac?period=day")

    assert response.status_code == 422
    assert response.json()["error"]["params"] == {"name": "from"}


def _iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _window(hours):
    from datetime import UTC, datetime

    end = datetime.now(UTC).replace(microsecond=0)
    return f"from={_iso(end - timedelta(hours=hours))}&to={_iso(end)}"


def _level_app(translator, **changes):
    values = {
        "entity_records": [_entity()],
        "history_result": HistoryRead([], False),
        "statistics_result": [_period()],
    }
    values.update(changes)
    provider = FakeProvider(**values)
    return create_app(provider, translator), provider


def test_history_auto_short_window_is_raw_with_level(translator):
    app, provider = _level_app(translator)

    body = call(app, f"/api/v1/history/sensor.d_ac?{_window(12)}").json()

    assert body["level"] == "raw" and body["points"] == []
    assert provider.statistics_calls == [] and len(provider.history_calls) == 1


def test_history_auto_long_window_uses_statistics(translator):
    app, provider = _level_app(translator)

    response = call(app, f"/api/v1/history/sensor.d_ac?{_window(30 * 24)}")

    body = response.json()
    assert response.status_code == 200
    assert (body["level"], body["period"], body["entity_id"]) == ("hour", "hour", "sensor.d_ac")
    assert body["items"][0]["mean"] == "12.5"
    assert provider.history_calls == []
    assert provider.statistics_calls[0][3] == "hour"


def test_history_auto_picks_a_coarser_period_for_few_points(translator):
    app, provider = _level_app(translator)

    body = call(app, f"/api/v1/history/sensor.d_ac?{_window(30 * 24)}&max_points=100").json()

    assert body["level"] == "day" and provider.statistics_calls[0][3] == "day"


def test_history_auto_without_raw_history_uses_statistics_for_a_short_window(translator):
    app, provider = _level_app(translator, history_ready=False)

    body = call(app, f"/api/v1/history/sensor.d_ac?{_window(1)}").json()

    assert body["level"] == "hour" and provider.history_calls == []


def test_history_raw_resolution_keeps_long_windows_raw(translator):
    app, provider = _level_app(translator)

    body = call(app, f"/api/v1/history/sensor.d_ac?{_window(30 * 24)}&resolution=raw").json()

    assert body["level"] == "raw" and len(provider.history_calls) == 1
    assert provider.statistics_calls == []


def test_history_explicit_period(translator):
    app, provider = _level_app(translator)

    body = call(app, f"/api/v1/history/sensor.d_ac?{_window(12)}&resolution=month").json()

    assert (body["level"], body["period"]) == ("month", "month")
    assert provider.statistics_calls[0][3] == "month" and provider.history_calls == []


def test_history_rejects_an_unknown_resolution(translator):
    app, _ = _level_app(translator)

    response = call(app, "/api/v1/history/sensor.d_ac?resolution=minute")

    assert response.status_code == 422
    assert response.json()["error"]["params"] == {"name": "resolution"}


def test_history_auto_without_statistics_for_a_long_window_is_503(translator):
    app, provider = _level_app(translator, statistics_ready=False)

    response = call(app, f"/api/v1/history/sensor.d_ac?{_window(30 * 24)}")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "statistics_unavailable"
    assert provider.history_calls == []


def test_history_auto_too_long_for_max_points_is_422(translator):
    app, _ = _level_app(translator)

    response = call(app, f"/api/v1/history/sensor.d_ac?{_window(20 * 365 * 24)}&max_points=3")

    assert response.status_code == 422
    assert response.json()["error"]["params"] == {"name": "from"}


def test_history_explicit_period_with_too_many_rows_is_422(translator):
    from confluxius.core.statistics import TooManyRows

    app, _ = _level_app(translator, statistics_error=TooManyRows())

    response = call(app, "/api/v1/history/sensor.d_ac?resolution=day")

    assert response.status_code == 422
    assert response.json()["error"]["params"] == {"name": "from"}


def test_history_auto_of_a_switch_stays_raw_for_a_long_window(translator):
    switch = EntityRecord(
        uid="demo:d:sw",
        device_uid="demo:d",
        entity_id="switch.d_sw",
        description=EntityDescription(
            point="sw",
            name="plugin.demo.entity.sw",
            entity_type=EntityType.SWITCH,
            measurement_class="other",
            unit=None,
        ),
    )
    app, provider = _level_app(translator, entity_records=[switch])

    body = call(app, f"/api/v1/history/switch.d_sw?{_window(365 * 24)}").json()

    assert body["level"] == "raw" and provider.statistics_calls == []


def test_history_auto_with_too_many_hourly_rows_is_422(translator):
    from confluxius.core.statistics import TooManyRows

    app, provider = _level_app(translator, statistics_error=TooManyRows())

    response = call(app, f"/api/v1/history/sensor.d_ac?{_window(6 * 365 * 24)}&max_points=5000")

    assert response.status_code == 422
    assert response.json()["error"]["params"] == {"name": "from"}
    assert provider.statistics_calls[0][3] == "day"


def _sensor_without_unit():
    return EntityRecord(
        uid="demo:d:status",
        device_uid="demo:d",
        entity_id="sensor.d_status",
        description=EntityDescription(
            point="status",
            name="plugin.demo.entity.status",
            entity_type=EntityType.SENSOR,
            measurement_class="other",
            unit=None,
        ),
    )


def test_history_auto_of_a_sensor_without_unit_stays_raw(translator):
    app, provider = _level_app(translator, entity_records=[_sensor_without_unit()])

    body = call(app, f"/api/v1/history/sensor.d_status?{_window(30 * 24)}").json()

    assert body["level"] == "raw" and provider.statistics_calls == []


def test_history_auto_follows_the_retention_of_the_entity(translator):
    app, _ = _level_app(translator, keep_days=1)

    inside = call(app, f"/api/v1/history/sensor.d_ac?{_window(24)}").json()
    outside = call(app, f"/api/v1/history/sensor.d_ac?{_window(25)}").json()

    assert (inside["level"], outside["level"]) == ("raw", "hour")


def test_history_auto_of_a_switch_without_raw_history_is_503(translator):
    switch = replace_entity_type(_sensor_without_unit(), EntityType.SWITCH)
    app, _ = _level_app(translator, entity_records=[switch], history_ready=False)

    response = call(app, f"/api/v1/history/{switch.entity_id}?{_window(1)}")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "history_unavailable"


def test_history_explicit_period_without_statistics_is_503(translator):
    for history_ready in (True, False):
        app, provider = _level_app(translator, statistics_ready=False, history_ready=history_ready)

        response = call(app, "/api/v1/history/sensor.d_ac?resolution=day")

        assert response.status_code == 503, history_ready
        assert response.json()["error"]["code"] == "statistics_unavailable", history_ready
        assert provider.history_calls == []


def test_history_auto_short_window_before_retention_without_statistics_is_503(translator):
    from datetime import UTC, datetime

    app, _ = _level_app(translator, statistics_ready=False)
    end = datetime.now(UTC).replace(microsecond=0) - timedelta(days=10)
    window = f"from={_iso(end - timedelta(hours=2))}&to={_iso(end)}"

    response = call(app, f"/api/v1/history/sensor.d_ac?{window}")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "statistics_unavailable"


def replace_entity_type(record, entity_type):
    from dataclasses import replace

    description = replace(record.description, entity_type=entity_type)
    return replace(record, entity_id="switch.d_status", description=description)


def test_entity_name_en_comes_from_the_plugin_of_its_device(translator, tmp_path):
    (tmp_path / "en.json").write_text(json.dumps({"entity.ac": "AC power"}), encoding="utf-8")
    translator.load_namespace("plugin.demo", tmp_path)
    entity = _entity(device_uid=DEVICE_UID)
    entity = EntityRecord(
        uid=entity.uid,
        device_uid=DEVICE_UID,
        entity_id=entity.entity_id,
        description=EntityDescription(
            point="ac",
            name="entity.ac",
            entity_type=EntityType.SENSOR,
            measurement_class="power",
            unit="W",
        ),
    )
    app = create_app(FakeProvider(device_records=[_device()], entity_records=[entity]), translator)
    [listed] = call(app, "/api/v1/entities").json()["items"]
    assert listed["name_en"] == "AC power"
    assert call(app, "/api/v1/entities/sensor.d_ac").json()["name_en"] == "AC power"


def test_entity_name_text_is_in_the_language_of_the_platform(translator, tmp_path):
    (tmp_path / "en.json").write_text(
        json.dumps({"entity.ac": "AC power {channel}"}), encoding="utf-8"
    )
    (tmp_path / "de.json").write_text(
        json.dumps({"entity.ac": "Leistung {channel}"}), encoding="utf-8"
    )
    translator.load_namespace("plugin.demo", tmp_path)
    base = _entity(device_uid=DEVICE_UID)
    entity = EntityRecord(
        uid=base.uid,
        device_uid=DEVICE_UID,
        entity_id=base.entity_id,
        description=EntityDescription(
            point="ac",
            name="entity.ac",
            entity_type=EntityType.SENSOR,
            measurement_class="power",
            unit="W",
            name_params={"channel": "2"},
        ),
    )
    provider = FakeProvider(device_records=[_device()], entity_records=[entity])
    app = create_app(provider, translator, language=lambda: "de")
    [listed] = call(app, "/api/v1/entities").json()["items"]
    assert (listed["name_text"], listed["name_en"]) == ("Leistung 2", "AC power 2")


def test_entity_shows_where_its_role_comes_from(translator):
    entity = _entity(device_uid=DEVICE_UID)
    provider = FakeProvider(
        device_records=[_device()], entity_records=[entity], configured_roles={entity.uid}
    )
    app = create_app(provider, translator)
    [listed] = call(app, "/api/v1/entities").json()["items"]
    assert (listed["role"], listed["role_source"]) == ("none", "config")
    provider.configured_roles.clear()
    assert call(app, "/api/v1/entities/sensor.d_ac").json()["role_source"] == "profile"


def _balance_period():
    from confluxius.core.balance import BalancePeriod, Kpi, Quantity

    values = {q: Quantity(None, "not_assigned") for q in ("battery_charge", "battery_discharge")}
    values["pv_production"] = Quantity(
        Decimal("2.4"),
        "partial",
        missing_hours=1,
        first_missing=["2026-11-21T03:00:00Z"],
        coverage=Decimal("0.9583"),
        valid_share=Decimal("0.9"),
        reason="location_missing",
    )
    values["grid_import"] = Quantity(
        Decimal("1.5"), "complete", catch_up_hours=["2026-11-21T05:00:00Z"]
    )
    values["grid_export"] = Quantity(Decimal("0.5"), "complete")
    values["house_consumption"] = Quantity(Decimal("3.4"), "partial", "calculated")
    kpis = {
        "self_consumption": Kpi(Decimal("1.9"), "partial"),
        "self_consumption_rate": Kpi(None, "no_production"),
        "autarky": Kpi(Decimal("0.558824")),
    }
    return BalancePeriod("2026-11-21", 24, values, kpis, complete=False)


def test_balance_returns_periods_with_values_figures_and_coverage(translator):
    provider = FakeProvider(balance_result=[_balance_period()])
    app = create_app(provider, translator)

    response = call(
        app, "/api/v1/balance?period=day&from=2026-11-21T00:00:00Z&to=2026-11-22T00:00:00Z"
    )

    body = response.json()
    assert response.status_code == 200
    assert (body["period"], body["from"], body["to"]) == (
        "day",
        "2026-11-21T00:00:00Z",
        "2026-11-22T00:00:00Z",
    )
    (item,) = body["items"]
    assert (item["start"], item["hours"], item["complete"]) == ("2026-11-21", 24, False)
    assert item["values"]["pv_production"] == {
        "energy_kwh": "2.4",
        "status": "partial",
        "origin": "measured",
        "missing_hours": 1,
        "first_missing": ["2026-11-21T03:00:00Z"],
        "catch_up_hours": [],
        "coverage": "0.9583",
        "valid_share": "0.9",
        "reason": "location_missing",
    }
    assert item["values"]["grid_import"]["catch_up_hours"] == ["2026-11-21T05:00:00Z"]
    assert item["values"]["house_consumption"]["origin"] == "calculated"
    assert item["values"]["battery_charge"]["status"] == "not_assigned"
    assert item["kpis"] == {
        "self_consumption": {"value": "1.9", "reason": "partial"},
        "self_consumption_rate": {"value": None, "reason": "no_production"},
        "autarky": {"value": "0.558824", "reason": None},
    }
    _, _, period = provider.balance_calls[0]
    assert period == "day"


def test_balance_defaults_limits_and_no_statistics(translator):
    from confluxius.core.statistics import TooManyRows

    provider = FakeProvider(balance_result=[])
    app = create_app(provider, translator)
    assert call(app, "/api/v1/balance").status_code == 200
    start, end, period = provider.balance_calls[0]
    assert (period, (end - start).days) == ("day", 31)
    call(app, "/api/v1/balance?period=year")
    start, end, _ = provider.balance_calls[1]
    assert (end - start).days == 5 * 366  # within the hours one request may read
    assert call(app, "/api/v1/balance?period=week").status_code == 422
    late = "from=2026-11-22T00:00:00Z&to=2026-11-21T00:00:00Z"
    assert call(app, f"/api/v1/balance?{late}").status_code == 422
    refused = FakeProvider(balance_error=TooManyRows())
    response = call(create_app(refused, translator), "/api/v1/balance?period=year")
    assert response.status_code == 422
    for path in ("/api/v1/balance", "/api/v1/balance/now", "/api/v1/balance/assignment"):
        off = call(create_app(FakeProvider(statistics_ready=False), translator), path)
        assert (off.status_code, off.json()["error"]["code"]) == (503, "statistics_unavailable")


def test_balance_now_in_watts(translator):
    from confluxius.core.balance import NowBalance, NowQuantity

    values = {
        "pv_production": NowQuantity(Decimal(2000), "valid"),
        "grid_import": NowQuantity(None, "not_available"),
        "house_consumption": NowQuantity(None, "not_computable", "calculated"),
    }
    provider = FakeProvider(balance_now_result=NowBalance(values, complete=False))

    body = call(create_app(provider, translator), "/api/v1/balance/now").json()

    assert body == {
        "complete": False,
        "values": {
            "pv_production": {"power_w": "2000", "status": "valid", "origin": "measured"},
            "grid_import": {"power_w": None, "status": "not_available", "origin": "measured"},
            "house_consumption": {
                "power_w": None,
                "status": "not_computable",
                "origin": "calculated",
            },
        },
    }


def test_balance_assignment_names_entities_devices_and_findings(translator):
    from confluxius.core.balance import Assignment, AssignmentFinding, Source
    from confluxius.web.provider import BalanceAssignment, RoleProblem

    source = Source(
        entity_uid="demo:d:ac",
        entity_id="sensor.d_ac",
        device_uid="demo:d",
        quantity="pv_production",
        role="pv_production",
        kind="power",
        unit="W",
        rank=1,
        field="energy_positive",
        factor=Decimal("0.001"),
    )
    sources = {"pv_production": [source], "grid_import": [], "grid_export": []}
    assignment = Assignment(
        sources=sources,
        missing=["grid_import", "grid_export"],
        findings=[AssignmentFinding("unit_unconvertible", "demo:d:x", "demo:d", "VA", "sensor.x")],
    )
    view = BalanceAssignment(
        assignment=assignment,
        role_problems=(
            RoleProblem(
                instance="inv",
                device_key="SN1",
                point="p",
                code="role_rejected",
                reason="role_class_mismatch",
            ),
        ),
        owners={"demo:d": "inv"},
        role_sources={"demo:d:ac": "config"},
    )
    provider = FakeProvider(balance_assignment_result=view)

    body = call(create_app(provider, translator), "/api/v1/balance/assignment").json()

    assert body["missing_roles"] == ["grid_import", "grid_export"]
    assert body["quantities"]["pv_production"] == [
        {
            "entity_id": "sensor.d_ac",
            "device_uid": "demo:d",
            "integration": "inv",
            "role": "pv_production",
            "role_source": "config",
            "kind": "power",
            "unit": "W",
        }
    ]
    assert body["quantities"]["grid_import"] == []
    assert body["findings"] == [
        {
            "code": "unit_unconvertible",
            "entity_id": "sensor.x",
            "device_uid": "demo:d",
            "detail": "VA",
        },
        {
            "code": "role_rejected",
            "integration": "inv",
            "device_key": "SN1",
            "point": "p",
            "reason": "role_class_mismatch",
        },
    ]


def test_health_reports_the_backup_state(translator):
    from dataclasses import replace

    provider = FakeProvider()
    app = create_app(provider, translator)
    assert call(app, "/api/v1/health").json()["backup"] is None

    provider.health_value = replace(
        provider.health_value,
        backup={"enabled": True, "last_success": "2026-11-22T03:30:00Z", "last_error": None},
    )

    assert call(app, "/api/v1/health").json()["backup"] == {
        "enabled": True,
        "last_success": "2026-11-22T03:30:00Z",
        "last_error": None,
    }


def test_health_reports_the_command_core(translator):
    from dataclasses import replace

    provider = FakeProvider()
    app = create_app(provider, translator)
    assert call(app, "/api/v1/health").json()["commands"] is None

    status = {
        "available": True,
        "recovered": {"failed": 0, "unknown": 1},
        "states": {"rejected": 2},
        "rejections": {"out_of_range": 2},
        "unknown": 1,
        "oldest_open": None,
    }
    provider.health_value = replace(provider.health_value, commands=status)

    assert call(app, "/api/v1/health").json()["commands"] == status


def test_devices_name_their_instance_and_say_when_they_are_orphaned(translator):

    from confluxius.core.registry import DeviceRecord, EntityRecord
    from confluxius.plugin_api.vocabulary import EntityDescription, EntityType

    def device(key):
        return DeviceRecord(
            uid=f"meter:{key}",
            integration="meter",
            device_key=key,
            name=key,
            manufacturer="",
            model="",
            firmware="",
        )

    def entity(device_uid, orphaned):
        return EntityRecord(
            uid=f"{device_uid}:p",
            device_uid=device_uid,
            entity_id=f"sensor.{device_uid.split(':')[1]}",
            description=EntityDescription(
                point="p",
                name="P",
                entity_type=EntityType.SENSOR,
                measurement_class="power",
                unit="W",
            ),
            orphaned=orphaned,
        )

    provider = FakeProvider(
        device_records=[device("a"), device("b"), device("c")],
        entity_records=[entity("meter:a", False), entity("meter:b", True)],
        device_instance_map={"meter:a": "zaehler_eins"},
    )
    app = create_app(provider, translator)
    rows = {d["uid"]: d for d in call(app, "/api/v1/devices").json()["items"]}
    assert (rows["meter:a"]["instance"], rows["meter:a"]["orphaned"]) == ("zaehler_eins", False)
    assert (rows["meter:b"]["instance"], rows["meter:b"]["orphaned"]) == (None, True)
    assert rows["meter:c"]["orphaned"] is False  # no entity yet: not orphaned, just new
    one = call(app, "/api/v1/devices/meter:a").json()
    assert one["instance"] == "zaehler_eins"


@pytest.mark.parametrize(
    ("raw", "ok"),
    [
        ("2026-11-19", True),
        ("2026-02-30", False),
        ("2026-1-19", False),
        ("20261119", False),
        ("2026-11-19 ", False),
        ("٢٠٢٦-11-19", False),
        ("２０２６-11-19", False),
        ("+2026-11-19", False),
    ],
)
def test_parse_day_takes_only_ascii_yyyy_mm_dd(raw, ok):
    from confluxius.web.api import InvalidParameter, parse_day

    if ok:
        assert parse_day(raw, "from").isoformat() == raw
    else:
        with pytest.raises(InvalidParameter):
            parse_day(raw, "from")


def test_diagnostics_lists_the_requests(translator):
    run = LastRun(
        group="main",
        started_at=T0,
        duration_seconds=0.25,
        error=None,
        points={},
        requests=(
            RequestOutcome("holding:40", ("a", "b"), "ok"),
            RequestOutcome("holding:70", ("c",), "not_tried"),
        ),
    )
    shown = diagnostics_json(GroupDiagnostics(run, _diagnostics({}).stats))
    assert shown["requests"] == [
        {"key": "holding:40", "points": ["a", "b"], "result": "ok"},
        {"key": "holding:70", "points": ["c"], "result": "not_tried"},
    ]


def test_diagnostics_without_requests_has_an_empty_list():
    assert diagnostics_json(_diagnostics({}))["requests"] == []


def _raw_values_app(translator, answers):
    record = DeviceRecord(uid="x:y", integration="x", device_key="y", name="D")
    provider = FakeProvider(device_records=[record], raw_values_by_device=answers)
    return create_app(provider, translator)


def test_raw_values_unknown_device_is_404(translator):
    reply = call(_raw_values_app(translator, {}), "/api/v1/devices/no%3Ane/raw-values")
    assert reply.status_code == 404
    assert reply.json()["error"]["code"] == "unknown_device"


def test_raw_values_are_passed_through(translator):
    answer = {"kind": "profile", "blocks": [{"points": []}]}
    app = _raw_values_app(translator, {"x:y": answer})
    assert call(app, "/api/v1/devices/x%3Ay/raw-values").json() == answer


def _named_app(translator):
    provider = FakeProvider(device_records=[_device()], entity_records=[_entity()])
    return provider, create_app(provider, translator)


def test_put_name_sets_and_clears_the_name_of_a_value(translator):
    provider, app = _named_app(translator)
    path = "/api/v1/entities/sensor.d_ac/name"
    response = call(app, path, method="PUT", json={"name": "  South roof  "})
    assert response.status_code == 200
    assert response.json()["name"] == "South roof"
    assert provider.entity("sensor.d_ac").overrides.name == "South roof"
    for empty in (None, "", "   "):
        response = call(app, path, method="PUT", json={"name": empty})
        assert response.status_code == 200
        assert response.json()["name"] is None
    assert call(app, path, method="PUT", json={"name": "x" * 64}).status_code == 200


@pytest.mark.parametrize(
    "body",
    [{"name": "x" * 65}, {"name": 5}, {"name": "a\nb"}, {}, {"name": "x", "more": 1}, ["x"]],
)
def test_put_name_rejects_bad_bodies(translator, body):
    provider, app = _named_app(translator)
    response = call(app, "/api/v1/entities/sensor.d_ac/name", method="PUT", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_parameter"
    assert provider.entity("sensor.d_ac").overrides.name is None


def test_put_name_of_an_unknown_value_is_a_coded_error(translator):
    _, app = _named_app(translator)
    response = call(app, "/api/v1/entities/sensor.nope/name", method="PUT", json={"name": "x"})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "unknown_entity"

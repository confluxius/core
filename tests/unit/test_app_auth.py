import asyncio
import copy
import json
import logging

from net import free_port, raw_get, wait_until
from test_app import T0, RecordingPlatform, run_app

from confluxius.auth import SETUP_CODE_FILE, AuthService
from confluxius.config import default_settings
from confluxius.core.clock import FakeClock
from confluxius.status import AppStatus
from confluxius.storage.auth import AUTH_DB, AUTH_MIGRATIONS
from confluxius.storage.database import Database

PASSWORD = "correct horse"


def web_config(platform, port, host="127.0.0.1", extra=""):
    (platform.config_dir / "confluxius.yaml").write_text(
        f'web:\n  host: "{host}"\n  port: {port}\n{extra}', encoding="utf-8"
    )


def seed_operator(platform, name="admin"):
    """An auth.db of an earlier run with one operator (created through the service)."""

    async def scenario():
        platform.data_dir.mkdir(parents=True, exist_ok=True)
        db = Database(
            platform.data_dir / AUTH_DB,
            migrations=AUTH_MIGRATIONS,
            thread_name="seed-auth",
            recover=False,
        )
        await db.open(T0)
        try:
            service = AuthService(db, FakeClock(T0), session_hours=12, data_dir=platform.data_dir)
            await service.start()
            code = (platform.data_dir / SETUP_CODE_FILE).read_text(encoding="utf-8")
            await service.setup(code, name, PASSWORD)
        finally:
            await db.close()

    asyncio.run(scenario())


def test_first_start_writes_setup_code_and_the_api_is_open_on_loopback(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port)
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["devices"] = (await raw_get(port, "/api/v1/devices"))[0]
        seen["health"] = json.loads((await raw_get(port, "/api/v1/health"))[1])
        seen["code_file"] = (platform.data_dir / SETUP_CODE_FILE).exists()

    _, code, _, _ = run_app(platform, during, start_web=True)

    assert code == 0
    assert seen["devices"] == 200 and seen["code_file"]
    assert seen["health"]["auth"]["setup_pending"] is True
    assert seen["health"]["auth"]["enforcing"] is False


def test_network_host_without_user_binds_loopback_and_reports_fallback(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port, host="0.0.0.0")
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["host"] = app.web._host
        seen["health"] = AppStatus(app).health().auth

    with caplog.at_level(logging.WARNING):
        _, code, _, _ = run_app(platform, during, start_web=True)

    assert code == 0 and seen["host"] == "127.0.0.1"
    assert seen["health"]["binding_fallback"] is True and seen["health"]["network_binding"] is False
    assert any("auth_required_for_network" in r.getMessage() for r in caplog.records)


def test_setup_from_network_serves_only_the_setup_until_the_first_user(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port, host="0.0.0.0", extra="  setup_from_network: true\n  tls: false\n")
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["host"] = app.web._host
        seen["devices"] = (await raw_get(port, "/api/v1/devices"))[0]
        seen["start"] = (await raw_get(port, "/api/v1/ui/start"))[0]
        seen["health"] = AppStatus(app).health().auth

    with caplog.at_level(logging.WARNING):
        _, code, _, _ = run_app(platform, during, start_web=True)

    assert code == 0 and seen["host"] == "0.0.0.0"
    assert (seen["devices"], seen["start"]) == (403, 200)
    assert seen["health"]["setup_mode"] is True and seen["health"]["network_binding"] is True
    assert any("web_setup_from_network" in r.getMessage() for r in caplog.records)


def test_without_the_switch_a_network_host_has_no_setup_mode(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port, host="0.0.0.0")
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["health"] = AppStatus(app).health().auth

    run_app(platform, during, start_web=True)

    assert seen["health"]["setup_mode"] is False


def test_network_host_with_user_binds_the_configured_host_and_enforces_login(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port, host="0.0.0.0", extra="  tls: false\n")
    seed_operator(platform)
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["host"] = app.web._host
        seen["anonymous"] = (await raw_get(port, "/api/v1/devices"))[0]
        seen["health"] = json.loads((await raw_get(port, "/api/v1/health"))[1])
        seen["flags"] = AppStatus(app).health().auth

    with caplog.at_level(logging.WARNING):
        _, code, _, _ = run_app(platform, during, start_web=True)

    assert code == 0 and seen["host"] == "0.0.0.0"
    assert seen["anonymous"] == 401
    assert set(seen["health"]) == {"status", "auth"}
    assert seen["flags"]["network_binding"] is True and seen["flags"]["enforcing"] is True
    assert any("web_network_binding" in r.getMessage() for r in caplog.records)


def test_damaged_auth_db_leaves_the_platform_running(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port, host="0.0.0.0")
    garbage = platform.data_dir / AUTH_DB
    garbage.parent.mkdir(parents=True, exist_ok=True)
    garbage.write_bytes(b"this is not a database" * 100)
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["host"] = app.web._host
        seen["health"] = AppStatus(app).health().auth
        seen["status"] = (await raw_get(port, "/api/v1/devices"))[0]

    with caplog.at_level(logging.WARNING):
        _, code, _, _ = run_app(platform, during, start_web=True)

    assert code == 0
    assert seen["host"] == "127.0.0.1" and seen["status"] == 200
    assert seen["health"]["available"] is False
    assert garbage.read_bytes().startswith(b"this is not a database")
    assert any("cannot open auth" in r.getMessage() for r in caplog.records)


def test_users_and_tokens_survive_a_restart(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port)
    seed_operator(platform)
    seen = {}

    async def first(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        token, _, _ = await app.auth.login("admin", PASSWORD)
        seen["token"] = token
        seen["with"] = (await raw_get(port, "/api/v1/devices", token=token))[0]

    run_app(platform, first, start_web=True)

    async def second(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["again"] = (await raw_get(port, "/api/v1/devices", token=seen["token"]))[0]
        seen["anonymous"] = (await raw_get(port, "/api/v1/devices"))[0]

    run_app(platform, second, start_web=True)

    assert seen["with"] == 200 and seen["again"] == 200 and seen["anonymous"] == 401


def test_health_auth_block_has_no_secrets(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port)
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["body"] = (await raw_get(port, "/api/v1/health"))[1]
        seen["code"] = (platform.data_dir / SETUP_CODE_FILE).read_text(encoding="utf-8").strip()

    run_app(platform, during, start_web=True)

    assert seen["code"] not in seen["body"]
    assert set(json.loads(seen["body"])["auth"]) == {
        "available",
        "users",
        "tokens",
        "setup_pending",
        "enforcing",
        "network_binding",
        "binding_fallback",
        "setup_mode",
        "tls",
        "tls_fallback",
    }


def test_diagnose_mode_has_auth(tmp_path, monkeypatch):
    port = free_port()
    defaults = default_settings()
    defaults["web"]["port"] = port
    monkeypatch.setattr("confluxius.app.default_settings", lambda: copy.deepcopy(defaults))
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("lifecycle: klingon\n", encoding="utf-8")
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["mode"] = app.mode.value
        seen["auth"] = AppStatus(app).health().auth

    run_app(platform, during, start_web=True)

    assert seen["mode"] == "diagnose" and seen["auth"]["available"] is True


def test_no_web_no_auth_files(tmp_path):
    platform = RecordingPlatform(tmp_path)
    run_app(platform)
    assert not (platform.data_dir / AUTH_DB).exists()
    assert not (platform.data_dir / SETUP_CODE_FILE).exists()


def test_setup_from_network_with_a_damaged_auth_db_listens_on_loopback_only(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port, host="0.0.0.0", extra="  setup_from_network: true\n  tls: false\n")
    garbage = platform.data_dir / AUTH_DB
    garbage.parent.mkdir(parents=True, exist_ok=True)
    garbage.write_bytes(b"this is not a database" * 100)
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["host"] = app.web._host
        seen["health"] = AppStatus(app).health().auth
        seen["status"] = (await raw_get(port, "/api/v1/devices"))[0]

    run_app(platform, during, start_web=True)

    assert seen["host"] == "127.0.0.1" and seen["status"] == 200
    assert seen["health"]["setup_mode"] is False and seen["health"]["network_binding"] is False


def test_health_stops_saying_setup_mode_with_the_first_user(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port, host="0.0.0.0", extra="  setup_from_network: true\n  tls: false\n")
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["before"] = AppStatus(app).health().auth["setup_mode"]
        code = (platform.data_dir / SETUP_CODE_FILE).read_text(encoding="utf-8").strip()
        await app.auth.setup(code, "admin", PASSWORD)
        seen["after"] = AppStatus(app).health().auth["setup_mode"]

    run_app(platform, during, start_web=True)

    assert (seen["before"], seen["after"]) == (True, False)

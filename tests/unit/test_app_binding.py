"""HTTPS of the status API: when it is on, where the certificate comes from, and what happens
when it cannot be had."""

import logging
from datetime import UTC, datetime

from net import free_port, raw_get, wait_until
from test_app import RecordingPlatform, run_app
from test_app_auth import seed_operator, web_config

from confluxius.status import AppStatus
from confluxius.web import tls

NOW = datetime.now(UTC)


def tls_dir(platform):
    return platform.config_dir / "tls"


def serve(platform, port, *, cafile=None, path="/api/v1/devices"):
    """Start the app, ask once, return what the app and the answer say."""
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["host"] = app.web._host
        seen["status"] = (await raw_get(port, path, cafile=cafile))[0]
        seen["tls"] = dict(app.tls)
        seen["health"] = AppStatus(app).health().auth

    _, code, _, _ = run_app(platform, during, start_web=True)
    assert code == 0
    return seen


def test_a_network_binding_speaks_https_with_a_certificate_it_made(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port, host="0.0.0.0")
    seed_operator(platform)
    cafile = tls_dir(platform) / "server.crt"
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["status"] = (await raw_get(port, "/api/v1/devices", cafile=cafile))[0]
        seen["tls"] = dict(app.tls)
        seen["health"] = AppStatus(app).health().auth

    with caplog.at_level(logging.INFO):
        run_app(platform, during, start_web=True)

    assert seen["status"] == 401
    assert seen["tls"]["enabled"] is True and seen["tls"]["generated"] is True
    assert seen["health"]["tls"] is True and seen["health"]["tls_fallback"] is False
    assert any("tls_certificate" in r.getMessage() for r in caplog.records)
    assert not any("BEGIN" in r.getMessage() for r in caplog.records)


def test_the_second_start_keeps_the_certificate(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port, host="0.0.0.0")
    seed_operator(platform)

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)

    run_app(platform, during, start_web=True)
    files = tls_dir(platform)
    before = ((files / "server.crt").read_bytes(), (files / "server.key").read_bytes())
    run_app(platform, during, start_web=True)
    after = ((files / "server.crt").read_bytes(), (files / "server.key").read_bytes())
    assert after == before


def test_tls_off_and_a_loopback_host_stay_plain_http(tmp_path):
    for host, extra in (("0.0.0.0", "  tls: false\n"), ("127.0.0.1", "")):
        (tmp_path / host).mkdir()
        platform = RecordingPlatform(tmp_path / host)
        port = free_port()
        web_config(platform, port, host=host, extra=extra)
        seed_operator(platform)
        seen = serve(platform, port)
        assert seen["status"] in (200, 401)
        assert seen["tls"]["enabled"] is False and not tls_dir(platform).exists()


def test_an_own_certificate_is_used_and_never_written(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    own = tls.ensure_certificate(tmp_path / "own", ["localhost", "127.0.0.1"], NOW)
    before = (own.cert.read_bytes(), own.key.read_bytes())
    web_config(
        platform,
        port,
        host="127.0.0.1",
        extra=f'  tls_cert: "{own.cert.as_posix()}"\n  tls_key: "{own.key.as_posix()}"\n',
    )
    seen = serve(platform, port, cafile=own.cert)
    assert seen["status"] in (200, 401) and seen["tls"]["enabled"] is True
    assert seen["tls"]["fingerprint"] == own.fingerprint and seen["tls"]["generated"] is False
    after = (own.cert.read_bytes(), own.key.read_bytes())
    assert after == before
    assert not tls_dir(platform).exists()


def test_a_broken_own_certificate_falls_back_to_loopback_and_never_to_plain_network(
    tmp_path, caplog
):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    one = tls.ensure_certificate(tmp_path / "one", ["localhost"], NOW)
    two = tls.ensure_certificate(tmp_path / "two", ["localhost"], NOW)
    web_config(
        platform,
        port,
        host="0.0.0.0",
        extra=f'  tls_cert: "{one.cert.as_posix()}"\n  tls_key: "{two.key.as_posix()}"\n',
    )
    seed_operator(platform)
    with caplog.at_level(logging.WARNING):
        seen = serve(platform, port)
    assert seen["host"] == "127.0.0.1" and seen["status"] == 401  # plain HTTP, loopback only
    assert seen["tls"]["enabled"] is False and seen["tls"]["fallback"] is True
    assert seen["health"]["tls_fallback"] is True and seen["health"]["network_binding"] is False
    assert any("tls_unavailable" in r.getMessage() for r in caplog.records)


def test_the_setup_from_the_network_is_encrypted_too(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port, host="0.0.0.0", extra="  setup_from_network: true\n")
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        cafile = tls_dir(platform) / "server.crt"
        seen["devices"] = (await raw_get(port, "/api/v1/devices", cafile=cafile))[0]
        seen["start"] = (await raw_get(port, "/api/v1/ui/start", cafile=cafile))[0]

    run_app(platform, during, start_web=True)
    assert (seen["devices"], seen["start"]) == (403, 200)


def test_a_broken_own_certificate_leaves_a_loopback_host_where_it_is(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    one = tls.ensure_certificate(tmp_path / "one", ["localhost"], NOW)
    two = tls.ensure_certificate(tmp_path / "two", ["localhost"], NOW)
    web_config(
        platform,
        port,
        host="127.0.0.2",
        extra=f'  tls_cert: "{one.cert.as_posix()}"\n  tls_key: "{two.key.as_posix()}"\n',
    )
    seen = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        seen["host"] = app.web._host
        seen["health"] = AppStatus(app).health().auth

    run_app(platform, during, start_web=True)

    assert seen["host"] == "127.0.0.2"
    assert seen["health"]["binding_fallback"] is False and seen["health"]["tls_fallback"] is True

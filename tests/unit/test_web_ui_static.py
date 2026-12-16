"""The delivery of the built web UI (phase 10a): files, the fallback for browser routes, the
security headers and the guard against paths that leave the folder."""

import asyncio

import pytest
from test_web_access import FakeGate
from web_fakes import FakeProvider, request

from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app

INDEX = "<!doctype html><title>confluxius</title><script type=module src=/assets/app.js></script>"


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


@pytest.fixture
def dist(tmp_path):
    folder = tmp_path / "ui_dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text(INDEX, encoding="utf-8")
    (folder / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (folder / "assets" / "font.woff2").write_bytes(b"wOF2")
    (folder / "theme-init.js").write_text("/* theme */", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("top secret", encoding="utf-8")
    return folder


def get(translator, path, dist, *, method="GET", gate=None):
    app = create_app(FakeProvider(), translator, auth=gate, ui_dist=dist)
    return asyncio.run(request(app, path, method=method))


def test_index_served_for_unknown_route(translator, dist):
    for path in ("/", "/geraete", "/einrichtung/schritt-2"):
        reply = get(translator, path, dist)
        assert reply.status_code == 200 and reply.text == INDEX
        assert reply.headers["content-type"].startswith("text/html")
        assert reply.headers["cache-control"] == "no-store"


def test_api_unknown_path_is_json_404(translator, dist):
    reply = get(translator, "/api/v1/nope", dist)
    assert reply.status_code == 404
    assert reply.json()["error"]["code"] == "not_found"


def test_missing_file_with_extension_is_404_not_the_index(translator, dist):
    assert get(translator, "/assets/missing.js", dist).status_code == 404
    assert get(translator, "/nothing.png", dist).status_code == 404


def test_asset_cache_headers_and_types(translator, dist):
    js = get(translator, "/assets/app.js", dist)
    assert js.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert js.headers["content-type"].startswith("text/javascript")
    assert get(translator, "/assets/font.woff2", dist).headers["content-type"] == "font/woff2"
    theme = get(translator, "/theme-init.js", dist)
    assert theme.text == "/* theme */" and theme.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("path", ["/", "/assets/app.js", "/theme-init.js", "/geraete"])
def test_security_headers_on_every_static_response(translator, dist, path):
    headers = get(translator, path, dist).headers
    policy = headers["content-security-policy"]
    assert "default-src 'none'" in policy and "script-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy
    # the one address outside: the website takes feedback reports, sent only on a click
    assert "connect-src 'self' https://www.confluxius.com;" in policy
    assert policy.count("https://") == 1
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"


@pytest.mark.parametrize(
    "path",
    [
        "/assets/../../secret.txt",
        "/assets/%2e%2e/%2e%2e/secret.txt",
        "/assets/..%2f..%2fsecret.txt",
        "/..%2fsecret.txt",
        r"/assets/..\..\secret.txt",
        "/assets/%5c..%5c..%5csecret.txt",
        "//secret.txt",
        "/%2fsecret.txt",
        "/assets/app.js%00.txt",
    ],
)
def test_path_traversal_variants_never_leave_dist(translator, dist, path):
    reply = get(translator, path, dist)
    assert "top secret" not in reply.text


def test_a_symlink_that_leaves_dist_is_not_followed(translator, dist, tmp_path):
    link = dist / "assets" / "leak.txt"
    try:
        link.symlink_to(tmp_path / "secret.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not available")
    reply = get(translator, "/assets/leak.txt", dist)
    assert reply.status_code == 404 and "top secret" not in reply.text


def test_not_built_page_when_dist_is_missing(translator, tmp_path):
    reply = get(translator, "/", tmp_path / "nothing-here")
    assert reply.status_code == 503
    assert "npm --prefix ui run build" in reply.text
    assert "content-security-policy" in reply.headers
    assert get(translator, "/api/v1/health", tmp_path / "nothing-here").status_code == 200


def test_static_files_are_public_with_login_required(translator, dist):
    gate = FakeGate()
    assert get(translator, "/", dist, gate=gate).status_code == 200
    assert get(translator, "/assets/app.js", dist, gate=gate).status_code == 200
    assert get(translator, "/api/v1/devices", dist, gate=gate).status_code == 401


def test_head_request_answers_without_body(translator, dist):
    reply = get(translator, "/", dist, method="HEAD")
    assert reply.status_code == 200 and reply.content == b""


def test_other_methods_on_unknown_paths_stay_404(translator, dist):
    assert get(translator, "/geraete", dist, method="POST").status_code in (404, 405)

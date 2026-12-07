import asyncio
from dataclasses import dataclass, field

import pytest
from starlette.routing import Route
from web_fakes import FakeProvider, request

from confluxius.auth import Principal
from confluxius.core.credentials import Role
from confluxius.core.diagnostics import is_private_host
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.access import POLICY, AccessMiddleware, bearer_token, effective_bind
from confluxius.web.api import create_app, network_host_allowed

VIEWER = "cx_viewer"
OPERATOR = "cx_operator"


@dataclass
class FakeGate:
    enforcing: bool = True
    available: bool = True
    tokens: dict[str, Principal] = field(
        default_factory=lambda: {
            VIEWER: Principal(1, "v", Role.VIEWER),
            OPERATOR: Principal(2, "o", Role.OPERATOR),
        }
    )

    def authenticate(self, token):
        return self.tokens.get(token)

    def is_live(self, token_id):
        return True


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


def make_app(translator, gate=None, **kwargs):
    return create_app(FakeProvider(), translator, auth=gate, **kwargs)


def get(app, path, token=None, **kwargs):
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, path, headers=headers, **kwargs))


def concrete(pattern: str) -> str:
    for name, value in (
        ("uid", "x"),
        ("entity_id", "sensor.x"),
        ("day", "2026-11-22"),
        ("name", "anna"),
        ("id", "1"),
    ):
        pattern = pattern.replace("{" + name + "}", value)
    return pattern


def test_policy_covers_every_route(translator):
    app = make_app(translator, FakeGate())
    routes = {(m, r.path) for r in app.routes if isinstance(r, Route) for m in r.methods or ()}
    routes = {(m, p) for m, p in routes if m != "HEAD"}
    assert routes == set(POLICY), "every route needs exactly one policy entry"


def test_open_without_users(translator):
    app = make_app(translator, FakeGate(enforcing=False))
    for pattern in ("/api/v1/health", "/api/v1/devices", "/api/v1/plugins"):
        assert get(app, pattern).status_code == 200


def test_no_gate_is_open_as_before(translator):
    assert get(make_app(translator), "/api/v1/devices").status_code == 200


def protected_routes():
    return sorted(
        (method, path, access)
        for (method, path), access in POLICY.items()
        if access in ("viewer", "operator")
    )


@pytest.mark.parametrize(("method", "pattern", "access"), protected_routes())
def test_every_protected_route_by_role(translator, method, pattern, access):
    app = make_app(translator, FakeGate())
    path = concrete(pattern)
    if path == "/api/v1/events":
        pytest.skip("a stream: only the refusals are checked below")
    none = get(app, path, method=method)
    assert none.status_code == 401 and none.headers["www-authenticate"] == "Bearer"
    assert get(app, path, "cx_bogus", method=method).status_code == 401
    viewer = get(app, path, VIEWER, method=method)
    assert (viewer.status_code != 403) == (access == "viewer")
    assert get(app, path, OPERATOR, method=method).status_code != 403


def test_stream_refusals(translator):
    app = make_app(translator, FakeGate())
    assert get(app, "/api/v1/events").status_code == 401
    assert get(app, "/api/v1/events", "cx_bogus").status_code == 401


def test_unknown_route_is_404_not_401(translator):
    assert get(make_app(translator, FakeGate()), "/api/v1/nothing").status_code == 404


def test_route_without_policy_entry_is_locked(translator, monkeypatch):
    monkeypatch.delitem(POLICY, ("GET", "/api/v1/plugins"))
    app = make_app(translator, FakeGate())
    response = get(app, "/api/v1/plugins", OPERATOR)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "role_forbidden"


def test_health_without_login_is_reduced(translator):
    app = make_app(translator, FakeGate())
    anonymous = get(app, "/api/v1/health").json()
    assert set(anonymous) == {"status", "auth"}
    full = get(app, "/api/v1/health", VIEWER).json()
    assert "groups" in full and "version" in full
    assert get(app, "/api/v1/health", "cx_bogus").json().keys() == {"status", "auth"}


def test_health_is_full_without_users(translator):
    assert "groups" in get(make_app(translator, FakeGate(enforcing=False)), "/api/v1/health").json()


def test_error_bodies_are_coded(translator):
    body = get(make_app(translator, FakeGate()), "/api/v1/devices").json()["error"]
    assert body["code"] == "unauthorized" and body["message"]


def test_bearer_token_parsing():
    assert bearer_token({b"authorization": b"Bearer abc"}) == "abc"
    assert bearer_token({b"authorization": b"bearer  abc "}) == "abc"
    assert bearer_token({b"authorization": b"Basic abc"}) is None
    assert bearer_token({b"authorization": b"Bearer "}) is None
    assert bearer_token({}) is None


def test_network_bind_accepts_any_host_and_allowed_hosts_restricts(translator):
    open_app = make_app(translator, FakeGate(enforcing=False), network_bind=True)
    assert get(open_app, "/api/v1/devices", host="192.168.1.5:8470").status_code == 200
    narrow = make_app(
        translator, FakeGate(enforcing=False), network_bind=True, allowed_hosts=["pi.local"]
    )
    assert get(narrow, "/api/v1/devices", host="PI.local:8470").status_code == 200
    assert get(narrow, "/api/v1/devices", host="evil.example").status_code == 400


def test_loopback_bind_still_rejects_foreign_host(translator):
    app = make_app(translator, FakeGate(enforcing=False))
    assert get(app, "/api/v1/devices", host="192.168.1.5:8470").status_code == 400


def test_network_host_allowed_rejects_malformed_headers():
    assert not network_host_allowed("fe80::1", ())
    assert not network_host_allowed("[::1", ())
    assert network_host_allowed("[fe80::1]:8470", ())


@pytest.mark.parametrize(
    ("host", "users", "expected"),
    [
        ("127.0.0.1", False, ("127.0.0.1", False)),
        ("localhost", True, ("localhost", False)),
        ("::1", False, ("::1", False)),
        ("0.0.0.0", False, ("127.0.0.1", False)),
        ("0.0.0.0", True, ("0.0.0.0", True)),
        ("::", True, ("::", True)),
        ("192.168.1.5", False, ("127.0.0.1", False)),
        ("192.168.1.5", True, ("192.168.1.5", True)),
    ],
)
def test_effective_bind_table(host, users, expected):
    assert effective_bind(host, has_users=users) == expected


def test_access_middleware_class_is_exported():
    assert AccessMiddleware


def test_head_follows_the_get_policy(translator):
    app = make_app(translator, FakeGate())
    assert get(app, "/api/v1/devices", method="HEAD").status_code == 401
    assert get(app, "/api/v1/devices", VIEWER, method="HEAD").status_code == 200
    assert get(app, "/api/v1/health", method="HEAD").status_code == 200


def test_anonymous_health_shows_only_the_public_auth_fields(translator):
    class Provider(FakeProvider):
        def health(self):
            from dataclasses import replace

            return replace(
                super().health(),
                auth={
                    "available": True,
                    "users": 3,
                    "tokens": 5,
                    "setup_pending": False,
                    "enforcing": True,
                    "network_binding": True,
                    "binding_fallback": False,
                },
            )

    app = create_app(Provider(), translator, auth=FakeGate())
    anonymous = get(app, "/api/v1/health").json()["auth"]
    assert set(anonymous) == {"available", "setup_pending", "network_binding"}
    assert get(app, "/api/v1/health", VIEWER).json()["auth"]["users"] == 3


def test_a_stream_ends_when_its_token_dies(translator):
    gate = FakeGate()
    seen = []

    async def scenario():
        from confluxius.web.stream import event_stream

        provider = FakeProvider()
        alive = {"value": True}
        stream = event_stream(provider, keepalive=0.01, alive=lambda: alive["value"])
        seen.append(await anext(stream))  # retry
        seen.append(await anext(stream))  # snapshot
        alive["value"] = False
        rest = [chunk async for chunk in stream]
        return rest

    rest = asyncio.run(scenario())
    assert len(rest) <= 1 and gate  # at most one keepalive slipped out, then it ended


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("localhost", True),
        ("127.0.0.1", True),
        ("::1", True),
        ("192.168.1.5", True),
        ("10.0.0.1", True),
        ("172.16.0.1", True),
        ("172.31.255.1", True),
        ("172.32.0.1", False),
        ("169.254.1.1", True),
        ("fe80::1", True),
        ("fd12:3456::1", True),
        ("8.8.8.8", False),
        ("2001:db8::1", False),
        ("::ffff:192.168.1.5", False),
        ("example.com", False),
        ("", False),
    ],
)
def test_is_private_host_table(host, expected):
    assert is_private_host(host) is expected


def test_effective_bind_listens_on_the_network_in_setup_mode_only_when_asked_for():
    assert effective_bind("0.0.0.0", has_users=False, setup_from_network=True) == ("0.0.0.0", True)
    assert effective_bind("192.168.1.5", has_users=False, setup_from_network=True) == (
        "192.168.1.5",
        True,
    )
    assert effective_bind("0.0.0.0", has_users=False, setup_from_network=False) == (
        "127.0.0.1",
        False,
    )
    assert effective_bind("127.0.0.1", has_users=False, setup_from_network=True) == (
        "127.0.0.1",
        False,
    )

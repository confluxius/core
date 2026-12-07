import asyncio
import json
from datetime import UTC, datetime

import pytest
from web_fakes import FakeProvider, request

from confluxius.auth import SETUP_CODE_FILE, AuthService
from confluxius.core.clock import FakeClock
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.storage import auth as store
from confluxius.storage.database import Database
from confluxius.web.api import create_app

START = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
PASSWORD = "correct horse"


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


class Rig:
    def __init__(self, tmp_path, translator, setup_mode=False):
        self.tmp_path = tmp_path
        self.database = Database(
            tmp_path / store.AUTH_DB,
            migrations=store.AUTH_MIGRATIONS,
            thread_name="web-auth-test",
            recover=False,
            synchronous="FULL",
        )
        self.service = AuthService(
            self.database, FakeClock(START), session_hours=12, data_dir=tmp_path
        )
        self.app = create_app(
            FakeProvider(),
            translator,
            auth=self.service,
            network_bind=setup_mode,
            setup_mode=setup_mode,
        )

    async def start(self):
        await self.database.open(START)
        await self.service.start()

    @property
    def code(self) -> str:
        return (self.tmp_path / SETUP_CODE_FILE).read_text(encoding="utf-8").strip()

    async def call(self, method, path, token=None, **kwargs):
        headers = dict(kwargs.pop("headers", {}))
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return await request(self.app, path, method=method, headers=headers, **kwargs)

    async def operator(self):
        reply = await self.call(
            "POST",
            "/api/v1/auth/setup",
            json={"code": self.code, "name": "admin", "password": PASSWORD},
        )
        assert reply.status_code == 201
        return await self.login("admin", PASSWORD)

    async def login(self, name, password):
        reply = await self.call(
            "POST", "/api/v1/auth/login", json={"name": name, "password": password}
        )
        assert reply.status_code == 200, reply.text
        return reply.json()["token"]


def scenario(tmp_path, translator, body, setup_mode=False):
    async def main():
        rig = Rig(tmp_path, translator, setup_mode)
        await rig.start()
        try:
            await body(rig)
        finally:
            await rig.database.close()

    asyncio.run(main())


def test_setup_login_me_logout_roundtrip(tmp_path, translator):
    async def body(rig):
        token = await rig.operator()
        me = await rig.call("GET", "/api/v1/auth/me", token)
        assert me.json()["name"] == "admin" and me.json()["role"] == "operator"
        assert (await rig.call("POST", "/api/v1/auth/logout", token)).status_code == 204
        assert (await rig.call("GET", "/api/v1/auth/me", token)).status_code == 401

    scenario(tmp_path, translator, body)


def test_setup_refuses_forwarded_headers_and_remote_peer(tmp_path, translator):
    async def body(rig):
        payload = {"code": rig.code, "name": "admin", "password": PASSWORD}
        forwarded = await rig.call(
            "POST", "/api/v1/auth/setup", json=payload, headers={"X-Forwarded-For": "10.0.0.2"}
        )
        assert forwarded.status_code == 403
        assert forwarded.json()["error"]["code"] == "setup_not_local"
        remote = await rig.call(
            "POST", "/api/v1/auth/setup", json=payload, client=("192.168.1.9", 5000)
        )
        assert remote.status_code == 403
        assert (await rig.call("POST", "/api/v1/auth/setup", json=payload)).status_code == 201

    scenario(tmp_path, translator, body)


def test_setup_only_while_no_user_exists_and_with_the_code(tmp_path, translator):
    async def body(rig):
        wrong = await rig.call(
            "POST",
            "/api/v1/auth/setup",
            json={"code": "AAAA-AAAA-AAAA", "name": "x", "password": PASSWORD},
        )
        assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "setup_code_invalid"
        await rig.operator()
        again = await rig.call(
            "POST",
            "/api/v1/auth/setup",
            json={"code": "AAAA-AAAA-AAAA", "name": "y", "password": PASSWORD},
        )
        assert again.status_code == 409

    scenario(tmp_path, translator, body)


def test_no_user_can_be_created_without_login_before_setup(tmp_path, translator):
    async def body(rig):
        for method, path, payload in (
            (
                "POST",
                "/api/v1/auth/users",
                {"name": "evil", "password": PASSWORD, "role": "operator"},
            ),
            ("GET", "/api/v1/auth/users", None),
            ("POST", "/api/v1/auth/tokens", {"role": "operator"}),
        ):
            reply = await rig.call(method, path, json=payload)
            assert reply.status_code == 401, path
        assert len(await rig.service.list_users()) == 0

    scenario(tmp_path, translator, body)


def test_login_wrong_and_unknown_same_body(tmp_path, translator):
    async def body(rig):
        await rig.operator()
        wrong = await rig.call(
            "POST", "/api/v1/auth/login", json={"name": "admin", "password": "nope nope nope"}
        )
        unknown = await rig.call(
            "POST", "/api/v1/auth/login", json={"name": "ghost", "password": PASSWORD}
        )
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json()

    scenario(tmp_path, translator, body)


def test_bad_bodies_are_422(tmp_path, translator):
    async def body(rig):
        for payload in ({"name": 5, "password": "x"}, {"name": "a"}, [1, 2]):
            reply = await rig.call("POST", "/api/v1/auth/login", json=payload)
            assert reply.status_code == 422, payload
        raw = await rig.call(
            "POST", "/api/v1/auth/login", headers={"Content-Type": "application/json"}
        )
        assert raw.status_code == 422

    scenario(tmp_path, translator, body)


def test_viewer_cannot_manage_users_or_tokens(tmp_path, translator):
    async def body(rig):
        op = await rig.operator()
        await rig.call(
            "POST",
            "/api/v1/auth/users",
            op,
            json={"name": "view", "password": PASSWORD, "role": "viewer"},
        )
        viewer = await rig.login("view", PASSWORD)
        assert (await rig.call("GET", "/api/v1/devices", viewer)).status_code == 200
        for method, path in (
            ("GET", "/api/v1/auth/users"),
            ("POST", "/api/v1/auth/users"),
            ("PATCH", "/api/v1/auth/users/view"),
            ("DELETE", "/api/v1/auth/users/view"),
            ("GET", "/api/v1/auth/tokens"),
            ("POST", "/api/v1/auth/tokens"),
            ("DELETE", "/api/v1/auth/tokens/1"),
        ):
            reply = await rig.call(method, path, viewer, json={})
            assert reply.status_code == 403, (method, path)
            assert reply.json()["error"]["code"] == "role_forbidden"

    scenario(tmp_path, translator, body)


def test_operator_creates_user_and_machine_token_shown_once(tmp_path, translator):
    async def body(rig):
        op = await rig.operator()
        created = await rig.call(
            "POST",
            "/api/v1/auth/tokens",
            op,
            json={"role": "viewer", "label": "grafana", "expires_in_days": 30},
        )
        assert created.status_code == 201
        machine = created.json()["token"]
        assert (await rig.call("GET", "/api/v1/devices", machine)).status_code == 200
        listing = (await rig.call("GET", "/api/v1/auth/tokens", op)).json()["items"]
        assert all("token" not in item for item in listing)
        assert {item["label"] for item in listing} >= {"grafana"}
        token_id = created.json()["id"]
        assert (await rig.call("DELETE", f"/api/v1/auth/tokens/{token_id}", op)).status_code == 204
        assert (await rig.call("GET", "/api/v1/devices", machine)).status_code == 401
        assert (await rig.call("DELETE", f"/api/v1/auth/tokens/{token_id}", op)).status_code == 404

    scenario(tmp_path, translator, body)


def test_user_management_and_last_operator(tmp_path, translator):
    async def body(rig):
        op = await rig.operator()
        made = await rig.call(
            "POST",
            "/api/v1/auth/users",
            op,
            json={"name": "anna", "password": PASSWORD, "role": "viewer"},
        )
        assert made.status_code == 201
        dup = await rig.call(
            "POST",
            "/api/v1/auth/users",
            op,
            json={"name": "ANNA", "password": PASSWORD, "role": "viewer"},
        )
        assert dup.status_code == 409
        short = await rig.call(
            "POST", "/api/v1/auth/users", op, json={"name": "b", "password": "x", "role": "viewer"}
        )
        assert short.status_code == 422 and short.json()["error"]["code"] == "password_too_short"
        assert (
            await rig.call("PATCH", "/api/v1/auth/users/anna", op, json={"role": "operator"})
        ).status_code == 204
        last = await rig.call("DELETE", "/api/v1/auth/users/admin", op)
        assert last.status_code == 204  # anna is an operator now
        again = await rig.call(
            "DELETE", "/api/v1/auth/users/anna", await rig.login("anna", PASSWORD)
        )
        assert again.status_code == 409 and again.json()["error"]["code"] == "last_operator"
        assert (
            await rig.call(
                "PATCH",
                "/api/v1/auth/users/ghost",
                await rig.login("anna", PASSWORD),
                json={"disabled": True},
            )
        ).status_code == 404

    scenario(tmp_path, translator, body)


def test_revoked_token_gets_401_on_next_request(tmp_path, translator):
    async def body(rig):
        op = await rig.operator()
        await rig.call(
            "POST",
            "/api/v1/auth/users",
            op,
            json={"name": "anna", "password": PASSWORD, "role": "viewer"},
        )
        anna = await rig.login("anna", PASSWORD)
        assert (await rig.call("GET", "/api/v1/devices", anna)).status_code == 200
        await rig.call("PATCH", "/api/v1/auth/users/anna", op, json={"disabled": True})
        assert (await rig.call("GET", "/api/v1/devices", anna)).status_code == 401

    scenario(tmp_path, translator, body)


def test_responses_never_contain_secrets(tmp_path, translator):
    async def body(rig):
        op = await rig.operator()
        replies = [
            await rig.call("GET", "/api/v1/auth/users", op),
            await rig.call("GET", "/api/v1/auth/tokens", op),
            await rig.call("GET", "/api/v1/auth/me", op),
            await rig.call("GET", "/api/v1/health", op),
        ]
        text = "".join(r.text for r in replies)
        assert PASSWORD not in text and "scrypt" not in text and op not in text
        assert "sha256" not in text.lower()
        rows = await rig.database.call(store.list_tokens)
        assert all(r.hash not in text for r in rows)

    scenario(tmp_path, translator, body)


def test_without_a_service_every_auth_route_is_unavailable(translator):
    app = create_app(FakeProvider(), translator)
    reply = asyncio.run(
        request(app, "/api/v1/auth/login", method="POST", json={"name": "a", "password": "b"})
    )
    assert reply.status_code == 503 and reply.json()["error"]["code"] == "auth_unavailable"


def test_every_auth_error_code_has_english_and_german_text(translator):
    codes = [
        "unauthorized",
        "role_forbidden",
        "login_invalid",
        "password_too_short",
        "user_exists",
        "unknown_user",
        "last_operator",
        "unknown_token",
        "setup_code_invalid",
        "already_set_up",
        "auth_unavailable",
        "busy",
        "setup_not_local",
        "setup_only",
    ]
    for code in codes:
        key = f"core.api.error.{code}"
        assert translator.translate(key, "en") != key
        assert translator.translate(key, "de") != translator.translate(key, "en")
    assert json  # json imported for parity with other web tests


def test_every_route_but_login_and_setup_needs_a_login_before_setup(tmp_path, translator):
    async def body(rig):
        for method, path in (
            ("POST", "/api/v1/auth/logout"),
            ("GET", "/api/v1/auth/me"),
            ("GET", "/api/v1/auth/users"),
            ("POST", "/api/v1/auth/users"),
            ("PATCH", "/api/v1/auth/users/x"),
            ("DELETE", "/api/v1/auth/users/x"),
            ("GET", "/api/v1/auth/tokens"),
            ("POST", "/api/v1/auth/tokens"),
            ("DELETE", "/api/v1/auth/tokens/1"),
        ):
            reply = await rig.call(method, path, json={})
            assert reply.status_code == 401, (method, path)
            assert reply.json()["error"]["code"] == "unauthorized", (method, path)

    scenario(tmp_path, translator, body)


def test_bad_values_of_users_and_tokens(tmp_path, translator):
    async def body(rig):
        op = await rig.operator()
        for method, path, payload, name in (
            ("PATCH", "/api/v1/auth/users/admin", {"disabled": "yes"}, "disabled"),
            ("PATCH", "/api/v1/auth/users/admin", {"role": "boss"}, "role"),
            ("PATCH", "/api/v1/auth/users/admin", {"password": 5}, "password"),
            ("POST", "/api/v1/auth/tokens", {"role": "viewer", "expires_in_days": True}, None),
            ("POST", "/api/v1/auth/tokens", {"role": "viewer", "expires_in_days": "1"}, None),
            ("POST", "/api/v1/auth/tokens", {"role": "viewer", "expires_in_days": 0}, None),
            ("POST", "/api/v1/auth/tokens", {"role": "viewer", "expires_in_days": 3651}, None),
            ("POST", "/api/v1/auth/tokens", {"role": "viewer", "label": 5}, None),
            ("POST", "/api/v1/auth/tokens", {}, None),
        ):
            reply = await rig.call(method, path, op, json=payload)
            assert reply.status_code == 422, payload
            assert reply.json()["error"]["code"] == "invalid_parameter", payload
            if name is not None:
                assert name in reply.text, payload
        days = await rig.call(
            "POST", "/api/v1/auth/tokens", op, json={"role": "viewer", "expires_in_days": 3650}
        )
        assert days.status_code == 201
        unknown = await rig.call("DELETE", "/api/v1/auth/tokens/abc", op)
        assert unknown.status_code == 404
        assert unknown.json()["error"]["code"] == "unknown_token"
        gone = await rig.call("DELETE", "/api/v1/auth/users/nobody", op)
        assert gone.status_code == 404
        assert gone.json()["error"]["code"] == "unknown_user"

    scenario(tmp_path, translator, body)


NEW_PASSWORD = "a different secret"


async def _viewer(rig, operator_token, name="anna"):
    made = await rig.call(
        "POST",
        "/api/v1/auth/users",
        operator_token,
        json={"name": name, "password": PASSWORD, "role": "viewer"},
    )
    assert made.status_code == 201, made.text
    return await rig.login(name, PASSWORD)


def test_a_viewer_changes_the_own_password(tmp_path, translator):
    async def body(rig):
        viewer = await _viewer(rig, await rig.operator())
        changed = await rig.call(
            "POST",
            "/api/v1/auth/password",
            viewer,
            json={"current": PASSWORD, "new": NEW_PASSWORD},
        )
        assert changed.status_code == 204, changed.text
        await rig.login("anna", NEW_PASSWORD)

    scenario(tmp_path, translator, body)


def test_wrong_current_password_is_403_and_keeps_the_session(tmp_path, translator):
    async def body(rig):
        token = await rig.operator()
        wrong = await rig.call(
            "POST",
            "/api/v1/auth/password",
            token,
            json={"current": "not the password", "new": NEW_PASSWORD},
        )
        assert wrong.status_code == 403
        assert wrong.json()["error"]["code"] == "password_wrong"
        assert (await rig.call("GET", "/api/v1/auth/me", token)).status_code == 200

    scenario(tmp_path, translator, body)


def test_password_change_answers_with_coded_errors(tmp_path, translator):
    async def body(rig):
        token = await rig.operator()

        async def send(payload):
            return await rig.call("POST", "/api/v1/auth/password", token, json=payload)

        short = await send({"current": PASSWORD, "new": "short"})
        same = await send({"current": PASSWORD, "new": PASSWORD})
        missing = await send({"current": PASSWORD})
        assert (short.status_code, short.json()["error"]["code"]) == (422, "password_too_short")
        assert (same.status_code, same.json()["error"]["code"]) == (422, "password_unchanged")
        assert (missing.status_code, missing.json()["error"]["code"]) == (422, "invalid_parameter")

    scenario(tmp_path, translator, body)


def test_the_other_session_ends_after_the_change(tmp_path, translator):
    async def body(rig):
        here = await rig.operator()
        elsewhere = await rig.login("admin", PASSWORD)
        changed = await rig.call(
            "POST",
            "/api/v1/auth/password",
            here,
            json={"current": PASSWORD, "new": NEW_PASSWORD},
        )
        assert changed.status_code == 204
        assert (await rig.call("GET", "/api/v1/auth/me", here)).status_code == 200
        assert (await rig.call("GET", "/api/v1/auth/me", elsewhere)).status_code == 401

    scenario(tmp_path, translator, body)


def test_a_machine_token_cannot_change_a_password(tmp_path, translator):
    async def body(rig):
        operator = await rig.operator()
        made = await rig.call(
            "POST", "/api/v1/auth/tokens", operator, json={"role": "operator", "label": "machine"}
        )
        machine = made.json()["token"]
        refused = await rig.call(
            "POST",
            "/api/v1/auth/password",
            machine,
            json={"current": PASSWORD, "new": NEW_PASSWORD},
        )
        assert refused.status_code == 403
        assert refused.json()["error"]["code"] == "role_forbidden"

    scenario(tmp_path, translator, body)


HOME = {"client": ("192.168.1.9", 5000), "host": "192.168.1.5:8470"}


def test_setup_mode_lets_only_the_setup_through(tmp_path, translator):
    async def body(rig):
        for path in ("/api/v1/devices", "/api/v1/health", "/api/v1/states", "/api/v1/events"):
            reply = await rig.call("GET", path, **HOME)
            assert (reply.status_code, reply.json()["error"]["code"]) == (403, "setup_only"), path
        assert (await rig.call("GET", "/api/v1/ui/start", **HOME)).status_code == 200
        assert (await rig.call("GET", "/", **HOME)).status_code != 403
        payload = {"code": rig.code, "name": "admin", "password": PASSWORD}
        assert (
            await rig.call("POST", "/api/v1/auth/setup", json=payload, **HOME)
        ).status_code == 201

    scenario(tmp_path, translator, body, setup_mode=True)


def test_setup_mode_ends_with_the_first_user_without_a_restart(tmp_path, translator):
    async def body(rig):
        payload = {"code": rig.code, "name": "admin", "password": PASSWORD}
        await rig.call("POST", "/api/v1/auth/setup", json=payload, **HOME)
        reply = await rig.call("GET", "/api/v1/devices", **HOME)
        assert (reply.status_code, reply.json()["error"]["code"]) == (401, "unauthorized")
        again = await rig.call("POST", "/api/v1/auth/setup", json=payload, **HOME)
        assert again.json()["error"]["code"] != "setup_only"

    scenario(tmp_path, translator, body, setup_mode=True)


def test_setup_mode_refuses_public_and_forwarded_peers_even_on_the_setup_routes(
    tmp_path, translator
):
    async def body(rig):
        payload = {"code": rig.code, "name": "admin", "password": PASSWORD}
        for kwargs in (
            {"client": ("8.8.8.8", 5000), "host": "192.168.1.5:8470"},
            {**HOME, "headers": {"X-Forwarded-For": "10.0.0.2"}},
        ):
            for method, path in (
                ("GET", "/api/v1/ui/start"),
                ("POST", "/api/v1/auth/setup"),
                ("GET", "/api/v1/restore"),
                ("GET", "/api/v1/devices"),
            ):
                reply = await rig.call(method, path, json=payload, **kwargs)
                assert (reply.status_code, reply.json()["error"]["code"]) == (
                    403,
                    "setup_not_local",
                )

    scenario(tmp_path, translator, body, setup_mode=True)


def test_ui_start_tells_whether_this_peer_may_set_up(tmp_path, translator):
    async def body(rig):
        reply = await rig.call("GET", "/api/v1/ui/start", **HOME)
        assert reply.json()["setup_local"] is True
        local = await rig.call("GET", "/api/v1/ui/start", host="127.0.0.1:8470")
        assert local.json()["setup_local"] is True

    scenario(tmp_path, translator, body, setup_mode=True)

    async def plain(rig):
        reply = await rig.call("GET", "/api/v1/ui/start")
        assert reply.json()["setup_local"] is True

    scenario(tmp_path, translator, plain)

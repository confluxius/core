"""The restore routes of the first setup: who may use them, and the way through them."""

import asyncio

import httpx
import pytest
import test_backup
from test_restore_pending import PASSWORD, package
from test_web_auth import START, translator
from web_fakes import FakeProvider

from confluxius.auth import SETUP_CODE_FILE, AuthService
from confluxius.core.clock import FakeClock
from confluxius.restore_service import RestoreService
from confluxius.storage import auth as store
from confluxius.storage.database import Database
from confluxius.web.api import create_app

dirs = test_backup.dirs
__all__ = ["package", "translator"]

ROUTES = [
    ("GET", "/api/v1/restore"),
    ("PUT", "/api/v1/restore/file"),
    ("POST", "/api/v1/restore/check"),
    ("POST", "/api/v1/restore/confirm"),
    ("DELETE", "/api/v1/restore"),
]


class Rig:
    def __init__(self, tmp_path, translator, *, under_service=False):
        self.data = tmp_path / "web"
        self.data.mkdir()
        self.database = Database(
            self.data / store.AUTH_DB,
            migrations=store.AUTH_MIGRATIONS,
            thread_name="web-restore-test",
            recover=False,
        )
        self.auth = AuthService(
            self.database, FakeClock(START), session_hours=12, data_dir=self.data
        )
        self.restore = RestoreService(data_dir=self.data, clock=FakeClock(START), version="0.1.0")
        self.restarts = []
        self.app = create_app(
            FakeProvider(),
            translator,
            auth=self.auth,
            restore=self.restore,
            restart=lambda: self.restarts.append(True),
            restart_available=lambda: under_service,
        )

    @property
    def code(self):
        return (self.data / SETUP_CODE_FILE).read_text(encoding="utf-8").strip()

    async def call(self, method, path, *, code="", client=("127.0.0.1", 50000), **kwargs):
        headers = {"Host": "127.0.0.1:8470", **kwargs.pop("headers", {})}
        if code:
            headers["X-Setup-Code"] = code
        transport = httpx.ASGITransport(app=self.app, client=client)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8470") as c:
            return await c.request(method, path, headers=headers, **kwargs)


def scenario(tmp_path, translator, body, **kwargs):
    async def main():
        rig = Rig(tmp_path, translator, **kwargs)
        await rig.database.open(START)
        await rig.auth.start()
        try:
            await body(rig)
        finally:
            await rig.restore.close(5)
            await rig.database.close()

    asyncio.run(main())


def code_of(reply):
    return reply.json()["error"]["code"]


def test_without_the_code_nothing_is_read(tmp_path, translator):
    async def body(rig):
        read = []

        async def content():
            read.append(True)
            yield b"x"

        reply = await rig.call(
            "PUT", "/api/v1/restore/file", code="AAAA-AAAA-AAAA", content=content()
        )
        assert (reply.status_code, code_of(reply)) == (401, "setup_code_invalid")
        assert read == [] and not (rig.data / "restore-pending").exists()
        for method, path in ROUTES:
            assert code_of(await rig.call(method, path)) == "setup_code_invalid", path

    scenario(tmp_path, translator, body)


@pytest.mark.parametrize(
    "who",
    [{"client": ("192.168.1.5", 4000)}, {"headers": {"X-Forwarded-For": "127.0.0.1"}}],
    ids=["from the network", "through a proxy"],
)
def test_only_from_the_device_itself(tmp_path, translator, who):
    async def body(rig):
        for method, path in ROUTES:
            reply = await rig.call(method, path, code=rig.code, **dict(who))
            assert (reply.status_code, code_of(reply)) == (403, "setup_not_local"), path

    scenario(tmp_path, translator, body)


def test_nothing_of_it_with_a_user(tmp_path, translator):
    async def body(rig):
        code = rig.code
        await rig.auth.setup(code, "admin", PASSWORD)
        token, _, _ = await rig.auth.login("admin", PASSWORD)
        for method, path in ROUTES:
            reply = await rig.call(
                method, path, code=code, headers={"Authorization": f"Bearer {token}"}
            )
            assert (reply.status_code, code_of(reply)) == (409, "already_set_up"), path

    scenario(tmp_path, translator, body)


async def through_the_api(rig, package):
    code = rig.code
    sent = await rig.call("PUT", "/api/v1/restore/file", code=code, content=package.read_bytes())
    assert (sent.status_code, sent.json()["state"]) == (201, "uploaded"), sent.text
    started = await rig.call(
        "POST", "/api/v1/restore/check", code=code, json={"password": PASSWORD}
    )
    assert started.status_code == 202, started.text
    for _ in range(500):
        status = (await rig.call("GET", "/api/v1/restore", code=code)).json()
        if status["state"] != "checking":
            break
        await asyncio.sleep(0.02)
    assert (status["state"], status["problem"]) == ("checked", None)
    assert status["info"]["operators"] == ["admin"]
    return await rig.call("POST", "/api/v1/restore/confirm", code=code)


@pytest.mark.parametrize("under_service", [True, False])
def test_the_whole_way_and_a_restart_only_under_a_service(
    tmp_path, translator, package, under_service
):
    async def body(rig):
        done = await through_the_api(rig, package)
        assert done.status_code == 202
        assert done.json() == {"restarting": under_service}
        assert rig.restarts == ([True] if under_service else [])
        status = (await rig.call("GET", "/api/v1/restore", code=rig.code)).json()
        assert status["state"] == "confirmed"
        assert status["restart_available"] is under_service
        start = (await rig.call("GET", "/api/v1/ui/start")).json()
        assert start["restore"] == {"confirmed": True, "failed": None, "applied": False}
        away = await rig.call("GET", "/api/v1/ui/start", client=("192.168.1.5", 4000))
        assert "restore" not in away.json()
        gone = await rig.call("DELETE", "/api/v1/restore", code=rig.code)
        assert gone.status_code == 204 and not rig.restore.is_confirmed()

    scenario(tmp_path, translator, body, under_service=under_service)


def test_refusals_carry_their_status(tmp_path, translator):
    async def body(rig):
        code = rig.code
        nothing = await rig.call("POST", "/api/v1/restore/confirm", code=code)
        assert (nothing.status_code, code_of(nothing)) == (409, "restore_nothing")
        bad = await rig.call("POST", "/api/v1/restore/check", code=code, json={"password": 5})
        assert (bad.status_code, code_of(bad)) == (422, "invalid_parameter")
        huge = await rig.call(
            "PUT",
            "/api/v1/restore/file",
            code=code,
            headers={"Content-Length": str(5 * 1024**3)},
            content=b"",
        )
        assert (huge.status_code, code_of(huge)) == (413, "too_large")

    scenario(tmp_path, translator, body)


def test_without_the_service_the_routes_say_so(tmp_path, translator):
    async def body(rig):
        app = create_app(FakeProvider(), translator, auth=rig.auth)
        rig.app = app
        reply = await rig.call("GET", "/api/v1/restore", code=rig.code)
        assert (reply.status_code, code_of(reply)) == (503, "restore_unavailable")

    scenario(tmp_path, translator, body)


@pytest.mark.parametrize(
    "code",
    [
        "restore_pending",
        "restore_busy",
        "restore_nothing",
        "restore_unavailable",
        "too_large",
        "no_space",
        "upload_interrupted",
    ],
)
def test_every_code_has_a_text_in_both_languages(translator, code):
    key = f"core.api.error.{code}"
    assert translator.translate(key, "en") != key
    assert translator.translate(key, "de") != translator.translate(key, "en")

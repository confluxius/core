"""The backup API end to end: HTTP, login, role, configuration versions, files."""

import json

import httpx
import pytest
import yaml
from net import free_port, wait_until
from test_app import RecordingPlatform, run_app
from test_app_auth import PASSWORD, seed_operator

from confluxius.storage.auth import AUTH_DB

OLD = "confluxius-backup-20000101T000000Z.cfxbackup"


class Client:
    def __init__(self, port):
        self.http = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}/api/v1", timeout=15)

    async def call(self, method, path, token=None, **kwargs):
        headers = {} if token is None else {"Authorization": f"Bearer {token}"}
        return await self.http.request(method, path, headers=headers, **kwargs)

    async def login(self, name="admin"):
        reply = await self.call("POST", "/auth/login", json={"name": name, "password": PASSWORD})
        return reply.json()["token"]

    async def close(self):
        await self.http.aclose()


def run(tmp_path, scenario, extra="", platform=None):
    if platform is None:
        platform = RecordingPlatform(tmp_path)
        seed_operator(platform)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        f"web: {{port: {port}}}\n{extra}", encoding="utf-8"
    )
    out = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        client = Client(port)
        try:
            out["result"] = await scenario(app, client)
        finally:
            await client.close()

    _app, code, _events, _logs = run_app(platform, during, start_web=True)
    assert code == 0
    return platform, out["result"]


async def signed_in(app, client):
    """An operator, after the backup the first sign-in starts."""
    token = await client.login()
    await wait_until(lambda: not app.backup.running)
    return token


async def viewer(client, operator):
    body = {"name": "anna", "password": PASSWORD, "role": "viewer"}
    assert (await client.call("POST", "/auth/users", operator, json=body)).status_code == 201
    return await client.login("anna")


async def state_of(client, token):
    reply = await client.call("GET", "/backups", token)
    assert reply.status_code == 200, reply.text
    return reply.json()


async def save(client, token, values, base=None):
    if base is None:
        base = (await state_of(client, token))["revision"]
    body = {"base_revision": base, "values": values}
    return await client.call("PUT", "/backups/settings", token, json=body)


def test_without_a_token_nothing_is_open(tmp_path):
    async def scenario(app, client):
        calls = [
            ("GET", "/backups"),
            ("POST", "/backups"),
            ("PUT", "/backups/settings"),
            ("GET", f"/backups/{OLD}"),
        ]
        return [(await client.call(method, path)).status_code for method, path in calls]

    assert run(tmp_path, scenario)[1] == [401, 401, 401, 401]


def test_a_viewer_reads_without_paths_and_changes_nothing(tmp_path):
    async def scenario(app, client):
        token = await viewer(client, await signed_in(app, client))
        body = await state_of(client, token)
        refused = [
            (await client.call("POST", "/backups", token)).status_code,
            (await client.call("PUT", "/backups/settings", token, json={})).status_code,
            (await client.call("GET", f"/backups/{body['items'][0]['name']}", token)).status_code,
        ]
        return body, refused

    platform, (body, refused) = run(tmp_path, scenario)

    assert refused == [403, 403, 403]
    assert body["folder"] is None and body["settings"]["target"] == ""
    assert str(platform.data_dir.parent.name) not in json.dumps(body)


def test_the_operator_sees_the_state_runs_a_backup_and_downloads_it(tmp_path):
    async def scenario(app, client):
        token = await signed_in(app, client)
        started = await client.call("POST", "/backups", token)
        await wait_until(lambda: not app.backup.running)
        body = await state_of(client, token)
        name = body["items"][0]["name"]
        file = await client.call("GET", f"/backups/{name}", token)
        stored = (app.backup.target / name).read_bytes()
        return started, body, file, stored, str(app.backup.target)

    _, (started, body, file, stored, folder) = run(tmp_path, scenario)

    assert (started.status_code, started.json()) == (202, {"ok": True})
    assert body["state"] == "ok" and body["enabled"] is True and body["running"] is False
    assert body["folder"] == folder and body["last_success"] and body["last_error"] is None
    assert body["next_run"] > body["last_success"]
    assert isinstance(body["same_device"], bool)
    assert body["owner"]["name"] == "admin" and body["owner"]["since"]
    assert [sorted(item) for item in body["items"]] == [["created", "name", "size"]]
    assert body["settings"] == {"enabled": True, "time": "03:30", "keep": 7, "target": ""}
    assert body["settings_editable"] is True and body["restart_required"] is False
    assert file.status_code == 200 and file.content == stored
    assert body["items"][0]["name"] in file.headers["content-disposition"]
    assert file.headers["content-disposition"].startswith("attachment")


@pytest.mark.parametrize("name", ["..%2Fauth.db", "backup-key.json", AUTH_DB, OLD])
def test_only_the_listed_files_can_be_downloaded(tmp_path, name):
    async def scenario(app, client):
        return await client.call("GET", f"/backups/{name}", await signed_in(app, client))

    reply = run(tmp_path, scenario)[1]

    assert reply.status_code == 404
    if "%2F" not in name:  # a slash never reaches the route
        assert reply.json()["error"]["code"] == "unknown_backup"


def test_a_second_run_at_once_is_refused(tmp_path, monkeypatch):
    import threading

    from confluxius import backup_service

    release = threading.Event()
    real = backup_service.create_package

    def held(*args, **kwargs):
        release.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(backup_service, "create_package", held)

    async def scenario(app, client):
        token = await client.login()  # starts the first backup
        reply = await client.call("POST", "/backups", token)
        release.set()
        await wait_until(lambda: not app.backup.running)
        return reply

    reply = run(tmp_path, scenario)[1]

    assert reply.status_code == 409 and reply.json()["error"]["code"] == "backup_running"


def test_saving_keeps_the_other_settings_of_the_version_and_adds_no_others(tmp_path):
    async def scenario(app, client):
        token = await signed_in(app, client)
        versions = app.config_versions
        content = {"storage": {"backup": {"pause_ms": 33}}}
        base = versions.active_revision
        draft = await versions.save_draft(content, base, origin="test")
        assert (await versions.activate(draft.revision, base)).ok
        reply = await save(client, token, {"keep": 3})
        _info, stored = await versions.get(versions.active_revision)
        return reply, stored, await state_of(client, token)

    platform, (reply, stored, body) = run(tmp_path, scenario)

    assert reply.status_code == 200 and reply.json()["restart_required"] is True
    assert stored["storage"] == {"backup": {"pause_ms": 33, "keep": 3}}
    assert body["settings"]["keep"] == 3 and body["restart_required"] is True

    async def again(app, client):
        return app.settings["storage"]["backup"]

    settings = run(tmp_path, again, platform=platform)[1]
    assert settings["keep"] == 3 and settings["pause_ms"] == 33 and settings["enabled"] is True


def test_a_storage_section_in_the_file_is_read_only(tmp_path):
    async def scenario(app, client):
        token = await signed_in(app, client)
        return await save(client, token, {"keep": 3}), await state_of(client, token)

    extra = yaml.safe_dump({"storage": {"backup": {"keep": 5}}})
    reply, body = run(tmp_path, scenario, extra)[1]

    assert reply.status_code == 409
    assert reply.json()["error"]["code"] == "section_owned_by_yaml"
    assert body["settings_editable"] is False and body["settings"]["keep"] == 5


def test_another_part_of_storage_in_the_file_leaves_the_backup_editable(tmp_path):
    extra = yaml.safe_dump({"storage": {"history": {"bundle_seconds": 300}}})

    async def scenario(app, client):
        token = await signed_in(app, client)
        before = await state_of(client, token)
        return before, await save(client, token, {"keep": 3}), await state_of(client, token)

    platform, (before, reply, body) = run(tmp_path, scenario, extra)

    assert before["settings_editable"] is True
    assert reply.status_code == 200, reply.text
    assert body["settings"]["keep"] == 3

    async def again(app, client):
        return app.settings["storage"]

    storage = run(tmp_path, again, extra, platform)[1]  # after a restart both hold
    assert (storage["history"]["bundle_seconds"], storage["backup"]["keep"]) == (300, 3)


def test_a_wrong_time_is_reported_as_an_issue(tmp_path):
    async def scenario(app, client):
        token = await signed_in(app, client)
        return await save(client, token, {"time": "25:00"})

    reply = run(tmp_path, scenario)[1]

    assert reply.status_code == 422
    assert reply.json()["issues"][0]["path"] == ["storage", "backup", "time"]


@pytest.mark.parametrize(
    "values", [{"pages": 5}, {}, {"target": 5}], ids=["unknown", "empty", "type"]
)
def test_other_bodies_are_refused(tmp_path, values):
    async def scenario(app, client):
        return await save(client, await signed_in(app, client), values)

    reply = run(tmp_path, scenario)[1]

    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_parameter"


def test_a_target_must_exist_outside_the_data_directory(tmp_path):
    async def scenario(app, client):
        token = await signed_in(app, client)
        stick = tmp_path / "stick"
        stick.mkdir()
        codes = []
        for target in (app.platform.data_dir / "x", tmp_path / "missing", "relative/folder"):
            reply = await save(client, token, {"target": str(target)})
            codes.append((reply.status_code, reply.json()["error"]["code"]))
        good = await save(client, token, {"target": f"  {stick}  "})
        return codes, good, (await state_of(client, token))["settings"]["target"], str(stick)

    codes, good, shown, stick = run(tmp_path, scenario)[1]

    assert codes == [
        (422, "backup_target_inside_data"),
        (422, "backup_target_missing"),
        (422, "backup_target_missing"),
    ]
    assert good.status_code == 200 and shown == stick


def test_without_users_the_state_says_it_waits(tmp_path):
    platform = RecordingPlatform(tmp_path)

    async def scenario(app, client):
        reply = await client.call("POST", "/backups")
        return reply, await state_of(client, None)

    reply, body = run(tmp_path, scenario, platform=platform)[1]

    assert reply.status_code == 409
    assert reply.json()["error"]["code"] == "backup_waiting_for_password"
    assert body["state"] == "waiting_for_password" and body["owner"] is None

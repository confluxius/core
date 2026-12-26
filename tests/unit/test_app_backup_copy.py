"""The copy of the backups to another server end to end: page, settings, checks, the copy after
a backup. OpenSSH is replaced by a recorder; nothing leaves the machine."""

import json
import logging

import pytest
import yaml
from net import wait_until
from test_app import RecordingPlatform
from test_app_auth import seed_operator
from test_app_backup_api import run, save, signed_in, state_of, viewer
from test_backup_remote import HOST_KEY

from confluxius import app as app_module
from confluxius import platform_backup
from confluxius.storage import backup_remote

REMOTE = {
    "enabled": True,
    "host": "nas.fritz.box",
    "port": 22,
    "user": "sicherung",
    "folder": "backups",
    "host_key": HOST_KEY,
}


WORD = "geheim-123"
LOGIN = {**REMOTE, "auth": "password"}
ENTRY = "backup_copy_password"


class Ssh:
    def __init__(self):
        self.calls = []
        self.envs = []
        self.fail = None

    async def __call__(self, args, given, cwd, env=None):
        self.calls.append((args[0], given.decode()))
        self.envs.append(env)
        if self.fail is not None:
            return 255, b"", self.fail
        if args[0] == "ssh-keyscan":
            return 0, f"{args[-1]} {HOST_KEY}\n".encode(), b""
        return 0, b"", b""


@pytest.fixture
def ssh(monkeypatch):
    fake = Ssh()
    monkeypatch.setattr(backup_remote, "run_process", fake)
    monkeypatch.setattr(platform_backup, "remote_available", lambda: True)
    return fake


def test_the_operator_sees_the_key_a_viewer_not_where_it_goes(tmp_path, ssh):
    async def scenario(app, client):
        token = await signed_in(app, client)
        assert (await save(client, token, {"remote": REMOTE})).status_code == 200
        return await state_of(client, token), await state_of(client, await viewer(client, token))

    _, (operator, seen) = run(tmp_path, scenario)

    remote = operator["remote"]
    assert remote["available"] is True
    assert remote["public_key"].startswith("ssh-ed25519 ")
    assert remote["settings"] == {**REMOTE, "auth": "key"}
    assert remote["fingerprint"].startswith("SHA256:")
    assert remote["device_folder"].startswith("backups/confluxius-")
    hidden = seen["remote"]
    assert hidden["settings"]["enabled"] is True
    assert hidden["public_key"] is None and hidden["fingerprint"] is None
    assert "nas.fritz.box" not in json.dumps(seen) and "sicherung" not in json.dumps(seen)


def test_saved_it_applies_at_once_and_the_next_backup_is_copied(tmp_path, ssh):
    async def scenario(app, client):
        token = await signed_in(app, client)
        reply = await save(client, token, {"remote": REMOTE})
        await client.call("POST", "/backups", token)
        await wait_until(lambda: app.backup_copier.status()["last_copy"] is not None)
        return reply, await state_of(client, token)

    _, (reply, body) = run(tmp_path, scenario)

    assert reply.status_code == 200 and reply.json()["restart_required"] is False
    assert body["remote"]["active"] is True and body["remote"]["last_error"] is None
    batches = [given for program, given in ssh.calls if program == "sftp"]
    assert any("\nput confluxius-backup-" in b for b in batches)


def test_a_failed_copy_shows_its_kind_and_leaves_the_backup_good(tmp_path, ssh):
    ssh.fail = b"sicherung@nas.fritz.box: Permission denied (publickey)."

    async def scenario(app, client):
        token = await signed_in(app, client)
        await save(client, token, {"remote": REMOTE})
        await client.call("POST", "/backups", token)
        await wait_until(lambda: app.backup_copier.status()["last_error"] is not None)
        await wait_until(lambda: not app.backup.running)
        return await state_of(client, token)

    body = run(tmp_path, scenario)[1]

    assert body["remote"]["last_error"] == "copy_auth_failed"
    assert body["state"] == "ok"


def test_scan_and_test_answer_with_the_key_or_the_kind(tmp_path, ssh):
    async def scenario(app, client):
        token = await signed_in(app, client)
        scanned = await client.call(
            "POST", "/backups/remote/scan", token, json={"host": "nas", "port": 22}
        )
        bad_host = await client.call(
            "POST", "/backups/remote/scan", token, json={"host": "-oProxyCommand=x", "port": 22}
        )
        typed = {k: v for k, v in REMOTE.items() if k != "enabled"}
        good = await client.call("POST", "/backups/remote/test", token, json=typed)
        ssh.fail = b"ssh: connect to host nas port 22: Connection refused"
        bad = await client.call("POST", "/backups/remote/test", token, json=typed)
        return scanned, bad_host, good, bad

    scanned, bad_host, good, bad = run(tmp_path, scenario)[1]

    assert scanned.status_code == 200
    assert scanned.json()["host_key"] == HOST_KEY
    assert scanned.json()["fingerprint"].startswith("SHA256:")
    assert (bad_host.status_code, bad_host.json()["error"]["code"]) == (
        422,
        "backup_remote_host_invalid",
    )
    assert good.status_code == 200
    assert (bad.status_code, bad.json()["error"]["code"]) == (422, "copy_unreachable")


def test_a_viewer_may_neither_scan_nor_test_nor_copy(tmp_path, ssh):
    async def scenario(app, client):
        token = await viewer(client, await signed_in(app, client))
        return [
            (await client.call("POST", f"/backups/remote/{name}", token, json={})).status_code
            for name in ("scan", "test", "copy")
        ]

    assert run(tmp_path, scenario)[1] == [403, 403, 403]
    assert ssh.calls == []


@pytest.mark.parametrize(
    ("remote", "code"),
    [
        ({**REMOTE, "host_key": ""}, "backup_remote_incomplete"),
        ({**REMOTE, "user": "-oX"}, "backup_remote_user_invalid"),
        ({**REMOTE, "folder": 'a"b'}, "backup_remote_folder_invalid"),
        ({**REMOTE, "port": "22"}, "invalid_parameter"),
        ({**REMOTE, "extra": 1}, "invalid_parameter"),
        ("nas", "invalid_parameter"),
    ],
)
def test_wrong_copy_settings_are_refused(tmp_path, ssh, remote, code):
    async def scenario(app, client):
        return await save(client, await signed_in(app, client), {"remote": remote})

    reply = run(tmp_path, scenario)[1]

    assert reply.status_code == 422 and reply.json()["error"]["code"] == code


def test_copy_now_is_refused_while_the_copy_is_off(tmp_path, ssh):
    async def scenario(app, client):
        token = await signed_in(app, client)
        return await client.call("POST", "/backups/remote/copy", token)

    reply = run(tmp_path, scenario)[1]

    assert (reply.status_code, reply.json()["error"]["code"]) == (409, "backup_copy_off")


def test_copy_now_copies_the_newest_backup(tmp_path, ssh):
    async def scenario(app, client):
        token = await signed_in(app, client)
        await save(client, token, {"remote": REMOTE})
        reply = await client.call("POST", "/backups/remote/copy", token)
        await wait_until(lambda: app.backup_copier.status()["last_copy"] is not None)
        return reply

    assert run(tmp_path, scenario)[1].status_code == 202
    assert any("put confluxius-backup-" in given for program, given in ssh.calls)


def secrets_of(platform_or_app):
    folder = getattr(platform_or_app, "config_dir", None) or platform_or_app.config_file.parent
    path = folder / "secrets.yaml"
    return (yaml.safe_load(path.read_text("utf-8")) or {}) if path.exists() else {}


def entries(app):
    return {name: value for name, value in secrets_of(app).items() if name.startswith(ENTRY)}


async def stored(app):
    versions = app.config_versions
    return (await versions.get(versions.active_revision))[1]["storage"]["backup"]["remote"]


def code_of(reply):
    return reply.status_code, reply.json()["error"]["code"]


def with_password(tmp_path, scenario, platform=None):
    """`scenario` after the operator has saved the login with a password."""

    async def whole(app, client):
        token = await signed_in(app, client)
        reply = await save(client, token, {"remote": {**LOGIN, "password": WORD}})
        assert reply.status_code == 200, reply.text
        return await scenario(app, client, token)

    return run(tmp_path, whole, platform=platform)


def test_a_password_is_stored_as_a_reference(tmp_path, ssh, caplog):
    caplog.set_level(logging.DEBUG)

    async def scenario(app, client, token):
        return await stored(app), entries(app), await state_of(client, token)

    remote, held, body = with_password(tmp_path, scenario)[1]

    name = remote["password"]["$secret"]
    assert name.startswith(f"{ENTRY}_") and held == {name: WORD}
    assert body["remote"]["password_set"] is True
    assert body["remote"]["settings"] == LOGIN
    assert body["restart_required"] is False
    assert WORD not in json.dumps(body) and WORD not in caplog.text


def test_an_unnamed_password_stays(tmp_path, ssh):
    async def scenario(app, client, token):
        replies = [
            await save(client, token, {"remote": {**LOGIN, "folder": "other"}}),
            await save(client, token, {"remote": {**LOGIN, "folder": "third", "password": ""}}),
            await save(client, token, {"time": "04:10"}),
        ]
        return replies, await stored(app), entries(app), app.backup_copier.settings.password

    replies, remote, held, running = with_password(tmp_path, scenario)[1]

    assert [reply.status_code for reply in replies] == [200, 200, 200]
    assert remote["folder"] == "third"
    assert held == {remote["password"]["$secret"]: WORD} and running == WORD


@pytest.mark.parametrize("change", [{"host": "foreign"}, {"port": 2222}, {"user": "other"}])
def test_another_server_needs_the_password_again(tmp_path, ssh, change):
    async def scenario(app, client, token):
        ssh.calls.clear()
        other = {**LOGIN, **change}
        saved = await save(client, token, {"remote": other})
        tried = await client.call("POST", "/backups/remote/test", token, json=other)
        kept = await stored(app)
        off = await save(client, token, {"remote": {**other, "enabled": False}})
        return saved, tried, kept, off, await stored(app), entries(app)

    saved, tried, kept, off, last, held = with_password(tmp_path, scenario)[1]

    assert code_of(saved) == code_of(tried) == (422, "backup_remote_password_needed")
    assert ssh.calls == [] and kept["host"] == LOGIN["host"]
    # switched off it may be saved, but the password of the first server does not go along
    assert off.status_code == 200 and "password" not in last and held == {}


def test_the_test_uses_the_stored_password(tmp_path, ssh):
    async def scenario(app, client, token):
        ssh.envs.clear()
        first = await client.call("POST", "/backups/remote/test", token, json=LOGIN)
        typed = {**LOGIN, "password": "typed"}
        second = await client.call("POST", "/backups/remote/test", token, json=typed)
        return first, second

    first, second = with_password(tmp_path, scenario)[1]

    assert first.status_code == second.status_code == 200
    assert [env[backup_remote.PASSWORD_ENV] for env in ssh.envs] == [WORD, "typed"]


def test_a_new_password_replaces_the_old_entry(tmp_path, ssh):
    async def scenario(app, client, token):
        reply = await save(client, token, {"remote": {**LOGIN, "password": "new"}})
        return reply, await stored(app), entries(app), app.backup_copier.settings.password

    reply, remote, held, running = with_password(tmp_path, scenario)[1]

    assert reply.status_code == 200 and list(held.values()) == ["new"]
    assert remote["password"] == {"$secret": next(iter(held))} and running == "new"


def test_the_key_login_drops_the_password(tmp_path, ssh):
    async def scenario(app, client, token):
        reply = await save(client, token, {"remote": {**REMOTE, "auth": "key"}})
        return reply, await stored(app), entries(app), await state_of(client, token)

    reply, remote, held, body = with_password(tmp_path, scenario)[1]

    assert reply.status_code == 200 and "password" not in remote and held == {}
    assert body["remote"]["password_set"] is False


def test_a_stale_revision_leaves_no_secret(tmp_path, ssh):
    async def scenario(app, client, token):
        reply = await save(client, token, {"remote": {**LOGIN, "password": "new"}}, base=0)
        return reply, entries(app)

    reply, held = with_password(tmp_path, scenario)[1]

    assert code_of(reply) == (409, "stale_revision") and list(held.values()) == [WORD]


def test_a_version_that_cannot_be_saved_leaves_no_secret(tmp_path, ssh, monkeypatch):
    async def scenario(app, client, token):
        async def broken(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(app.config_versions, "save_draft", broken)
        reply = await save(client, token, {"remote": {**LOGIN, "password": "new"}})
        return reply, entries(app)

    reply, held = with_password(tmp_path, scenario)[1]

    assert reply.status_code >= 500 and list(held.values()) == [WORD]


def test_a_secrets_file_that_cannot_be_written_is_told(tmp_path, ssh, monkeypatch):
    async def scenario(app, client):
        async def broken(self, base, value):
            raise OSError("read only")

        token = await signed_in(app, client)
        monkeypatch.setattr("confluxius.config.secret_store.SecretStore.put_new", broken)
        return await save(client, token, {"remote": {**LOGIN, "password": WORD}})

    assert code_of(run(tmp_path, scenario)[1]) == (503, "secret_store_unavailable")


def test_after_a_restart_the_copy_has_the_password(tmp_path, ssh):
    async def nothing(app, client, token):
        return None

    platform, _ = with_password(tmp_path, nothing)

    async def again(app, client):
        return app.backup_copier.settings.password, app.backup_copier.active

    assert run(tmp_path, again, platform=platform)[1] == (WORD, True)


def test_the_name_of_an_entry_is_never_used_again(tmp_path, ssh):
    """An older version must not find the password of another server under the name it knows."""

    async def scenario(app, client, token):
        names = list(entries(app))
        for number in range(3):
            values = {**LOGIN, "host": f"nas{number}", "password": f"word{number}"}
            assert (await save(client, token, {"remote": values})).status_code == 200
            names += entries(app)
        return names

    names = with_password(tmp_path, scenario)[1]

    assert len(names) == len(set(names)) == 4


def test_without_its_password_only_the_copy_stands_still(tmp_path, ssh):
    """As after a restore of the data without secrets.yaml."""

    async def nothing(app, client, token):
        return None

    platform, _ = with_password(tmp_path, nothing)
    (platform.config_dir / "secrets.yaml").write_text("other: x\n", encoding="utf-8")

    async def again(app, client):
        token = await signed_in(app, client)
        first = await state_of(client, token)
        other = await save(client, token, {"time": "04:10"})
        repaired = await save(client, token, {"remote": {**LOGIN, "password": "new"}})
        return app.mode, first, other, repaired, app.backup_copier.active

    mode, first, other, repaired, active = run(tmp_path, again, platform=platform)[1]

    assert mode is app_module.Mode.NORMAL
    assert first["remote"]["active"] is False and first["remote"]["password_set"] is False
    assert first["remote"]["settings"]["host"] == LOGIN["host"]
    assert other.status_code == repaired.status_code == 200 and active is True


def test_a_viewer_learns_nothing_of_the_login(tmp_path, ssh):
    async def scenario(app, client, token):
        return await state_of(client, await viewer(client, token))

    remote = with_password(tmp_path, scenario)[1]["remote"]

    assert remote["password_set"] is False and remote["settings"]["auth"] == "key"


def test_a_password_in_the_file_is_used_for_the_test_and_not_shown(tmp_path, ssh):
    platform = RecordingPlatform(tmp_path)
    seed_operator(platform)
    (platform.config_dir / "secrets.yaml").write_text(f"mine: {WORD}\n", encoding="utf-8")
    lines = [f"    {name}: {json.dumps(value)}" for name, value in LOGIN.items()]
    extra = "\n".join(
        ["storage:", "  backup:", "   remote:", *lines, "    password: !secret mine", ""]
    )

    async def scenario(app, client):
        token = await signed_in(app, client)
        ssh.envs.clear()
        tried = await client.call("POST", "/backups/remote/test", token, json=LOGIN)
        return tried, await state_of(client, token)

    tried, body = run(tmp_path, scenario, extra, platform)[1]

    assert tried.status_code == 200, tried.text
    assert ssh.envs[-1][backup_remote.PASSWORD_ENV] == WORD
    assert body["remote"]["password_set"] is True and WORD not in json.dumps(body)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"password": "a\nb"}, "backup_remote_password_invalid"),
        ({"password": ""}, "backup_remote_password_needed"),
        ({"password": 7}, "invalid_parameter"),
        ({"password": {"$secret": "mqtt_password"}}, "invalid_parameter"),
        ({"password": "x", "auth": "agent"}, "invalid_parameter"),
    ],
)
def test_a_wrong_password_setting_is_refused(tmp_path, ssh, change, code):
    async def scenario(app, client):
        token = await signed_in(app, client)
        return await save(client, token, {"remote": {**LOGIN, **change}}), entries(app)

    reply, held = run(tmp_path, scenario)[1]

    assert code_of(reply) == (422, code) and held == {}

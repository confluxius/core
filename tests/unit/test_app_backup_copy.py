"""The copy of the backups to another server end to end: page, settings, checks, the copy after
a backup. OpenSSH is replaced by a recorder; nothing leaves the machine."""

import json

import pytest
from net import wait_until
from test_app_backup_api import run, save, signed_in, state_of, viewer
from test_backup_remote import HOST_KEY

from confluxius import app as app_module
from confluxius.storage import backup_remote

REMOTE = {
    "enabled": True,
    "host": "nas.fritz.box",
    "port": 22,
    "user": "sicherung",
    "folder": "backups",
    "host_key": HOST_KEY,
}


class Ssh:
    def __init__(self):
        self.calls = []
        self.fail = None

    async def __call__(self, args, given, cwd):
        self.calls.append((args[0], given.decode()))
        if self.fail is not None:
            return 255, b"", self.fail
        if args[0] == "ssh-keyscan":
            return 0, f"{args[-1]} {HOST_KEY}\n".encode(), b""
        return 0, b"", b""


@pytest.fixture
def ssh(monkeypatch):
    fake = Ssh()
    monkeypatch.setattr(backup_remote, "run_process", fake)
    monkeypatch.setattr(app_module, "remote_available", lambda: True)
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
    assert remote["settings"] == REMOTE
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

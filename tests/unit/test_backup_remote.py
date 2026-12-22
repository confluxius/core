import asyncio
import base64
import hashlib
import os
import stat
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from confluxius.plugin_api import Secret
from confluxius.storage import backup_remote
from confluxius.storage.backup_remote import (
    ALIAS,
    RemoteCopy,
    RemoteError,
    RemoteSettings,
    fingerprint,
    folder_problem,
    host_problem,
    kind_of,
    public_key,
    settings_problem,
    user_problem,
)

BLOB = base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519" + bytes(36)).decode()
HOST_KEY = f"ssh-ed25519 {BLOB}"
NAME = "confluxius-backup-20261217T023000Z.cfxbackup"
PASSWORD = ' ä$"\\% x '


def settings(**changes):
    values = {
        "enabled": True,
        "host": "nas.fritz.box",
        "port": 22,
        "user": "sicherung",
        "folder": "backups",
        "host_key": HOST_KEY,
    }
    values.update(changes)
    return RemoteSettings(**values)


def _read(path):
    with open(path, encoding="ascii") as handle:
        return handle.read()


def _ask(env):
    """What OpenSSH would be given as the password."""
    asked = subprocess.run(
        [env["SSH_ASKPASS"], "Password:"],
        env={**os.environ, **env},
        capture_output=True,
        check=True,
    )
    return asked.stdout.decode("utf-8")


class Runner:
    """OpenSSH as the tests want it: records each call and answers from a list."""

    def __init__(self, *answers):
        self.calls = []
        self.answers = list(answers)

    async def __call__(self, args, given, cwd, env=None):
        known = next(
            (a.split("=", 1)[1] for a in args if a.startswith("-oUserKnownHostsFile=")), None
        )
        self.calls.append(
            {
                "args": args,
                "batch": given.decode().splitlines(),
                "cwd": cwd,
                "known": None if known is None else _read(known),
                "env": env,
                "askpass_output": None if env is None else _ask(env),
            }
        )
        return self.answers.pop(0) if self.answers else (0, b"", b"")


def copier(tmp_path, runner):
    return RemoteCopy(tmp_path / "data", runner=runner, device=lambda: "confluxius-pi4")


@pytest.fixture
def data(tmp_path):
    (tmp_path / "data").mkdir()
    return tmp_path / "data"


def test_the_key_is_made_once(data):
    first = public_key(data)
    assert first.startswith("ssh-ed25519 ")
    assert public_key(data) == first
    private = data / "ssh" / "id_ed25519"
    assert private.read_text().startswith("-----BEGIN OPENSSH PRIVATE KEY-----")


def test_only_the_platform_may_read_the_key(data):
    public_key(data)
    assert stat.S_IMODE((data / "ssh" / "id_ed25519").stat().st_mode) == 0o600
    assert stat.S_IMODE((data / "ssh").stat().st_mode) == 0o700


def test_the_fingerprint_is_the_one_openssh_shows():
    raw = base64.b64decode(BLOB)
    expected = base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")
    assert fingerprint(HOST_KEY) == f"SHA256:{expected}"


@pytest.mark.parametrize("host", ["-oProxyCommand=x", "a b", "user@host", "host/x", "", "a;b"])
def test_a_host_that_could_be_an_option_or_more_is_refused(host):
    assert host_problem(host) == "backup_remote_host_invalid"


@pytest.mark.parametrize("host", ["nas", "nas.fritz.box", "192.168.178.20", "fd00::20"])
def test_names_and_addresses_are_fine(host):
    assert host_problem(host) is None


@pytest.mark.parametrize("user", ["-oX", "a b", "a@b", "ü"])
def test_a_user_that_could_be_an_option_is_refused(user):
    assert user_problem(user) == "backup_remote_user_invalid"


@pytest.mark.parametrize(
    "folder", ['a"b', "a\\b", "a\nb", "a\x00b", "Sicherung [alt]", "a*", "a?", "-rf"]
)
def test_a_folder_that_could_break_the_batch_is_refused(folder):
    assert folder_problem(folder) == "backup_remote_folder_invalid"


def test_switched_on_it_needs_server_user_and_key():
    assert settings_problem(settings(host_key="")) == ("host_key", "backup_remote_incomplete")
    assert settings_problem(settings(host="", host_key="")) == ("host", "backup_remote_incomplete")
    assert settings_problem(settings(enabled=False, host="", user="", host_key="")) is None
    assert settings_problem(settings(port=0)) == ("port", "backup_remote_port_invalid")
    assert settings_problem(settings(host_key="ssh-ed25519 !!")) == (
        "host_key",
        "backup_remote_host_key_invalid",
    )
    assert settings_problem(settings()) is None


def test_a_password_goes_through_the_environment_only(tmp_path, data):
    runner = Runner()
    asyncio.run(copier(tmp_path, runner).test(settings(auth="password", password=PASSWORD)))
    call = runner.calls[0]
    assert not any(PASSWORD.strip() in arg for arg in call["args"])
    # sftp -b sets BatchMode=yes by itself, and the first value counts
    assert call["args"].index("-oBatchMode=no") < call["args"].index("-b")
    assert "-oPubkeyAuthentication=no" in call["args"] and "-i" not in call["args"]
    assert "-oNumberOfPasswordPrompts=1" in call["args"]
    assert "-oPreferredAuthentications=password,keyboard-interactive" in call["args"]
    assert "-oStrictHostKeyChecking=yes" in call["args"]
    assert call["env"]["SSH_ASKPASS_REQUIRE"] == "force"
    assert call["askpass_output"] == PASSWORD + "\n"
    assert not Path(call["env"]["SSH_ASKPASS"]).exists()  # gone after the run


def test_the_password_is_given_once_per_run(tmp_path, data):
    """A server may offer two ways to type a password; an empty second answer would count there as
    one more wrong password, so the program is ended instead."""
    ended = []

    def asked_twice(env):
        script = env["SSH_ASKPASS"]
        return subprocess.run(
            ["sh", "-c", f'"{script}"; "{script}"; echo still here'],
            env={**os.environ, **env},
            capture_output=True,
            check=False,
        )

    async def twice(args, given, cwd, env=None):
        found = asked_twice(env)
        ended.append((found.returncode, found.stdout))
        return 255, b"", b"Connection closed"

    remote = RemoteCopy(tmp_path / "data", runner=twice)
    with pytest.raises(RemoteError) as refused:
        asyncio.run(remote.test(settings(auth="password", password="x")))
    assert refused.value.code == "copy_auth_failed"
    assert ended == [(-15, b"x\n")]


def test_a_password_login_makes_no_key(tmp_path, data):
    asyncio.run(copier(tmp_path, Runner()).test(settings(auth="password", password="x")))
    assert list((data / "ssh").iterdir()) == []
    assert stat.S_IMODE((data / "ssh").stat().st_mode) == 0o700


def test_the_key_login_is_unchanged(tmp_path, data):
    runner = Runner()
    asyncio.run(copier(tmp_path, runner).test(settings()))
    call = runner.calls[0]
    assert "-oBatchMode=yes" in call["args"] and "-oPasswordAuthentication=no" in call["args"]
    assert call["env"] is None


def test_the_process_gets_the_environment(tmp_path):
    ran = backup_remote.run_process(
        ["sh", "-c", 'printf %s "$CFX_T:$PATH"'], b"", None, {"CFX_T": "x"}
    )
    assert asyncio.run(ran) == (0, f"x:{os.environ['PATH']}".encode(), b"")


def test_the_password_never_shows():
    assert "geheim" not in repr(settings(auth="password", password="geheim"))


def test_a_password_login_needs_a_password():
    needed = ("password", "backup_remote_password_needed")
    invalid = ("password", "backup_remote_password_invalid")
    assert settings_problem(settings(auth="password")) == needed
    assert settings_problem(settings(enabled=False, auth="password")) is None
    assert settings_problem(settings(auth="password", password="a\nb")) == invalid
    assert settings_problem(settings(auth="password", password="a" * 257)) == invalid
    assert settings_problem(settings(auth="password", password=PASSWORD)) is None


def test_a_configuration_without_auth_uses_the_key():
    assert RemoteSettings.from_settings({"host": "nas"}).auth == "key"
    assert RemoteSettings.from_settings({"password": Secret(" x ")}).password == " x "


def test_the_scan_takes_the_strongest_key(tmp_path):
    out = (
        b"# nas:22 SSH-2.0-OpenSSH_9.2\n"
        b"nas ssh-rsa AAAAB3NzaC1yc2E=\n" + f"nas {HOST_KEY}\n".encode()
    )
    runner = Runner((0, out, b""))
    found = asyncio.run(copier(tmp_path, runner).scan("nas", 2222))
    assert found == HOST_KEY
    assert runner.calls[0]["args"] == [
        "ssh-keyscan",
        "-T",
        "10",
        "-p",
        "2222",
        "-t",
        "ed25519,ecdsa,rsa",
        "nas",
    ]


def test_a_server_that_does_not_answer_the_scan_is_unreachable(tmp_path):
    runner = Runner((1, b"", b"getaddrinfo nas: Name or service not known"))
    with pytest.raises(RemoteError) as raised:
        asyncio.run(copier(tmp_path, runner).scan("nas", 22))
    assert raised.value.code == "copy_unreachable"


def test_the_copy_trusts_only_the_confirmed_key_and_none_of_the_account(tmp_path, data):
    runner = Runner((0, b"", b""), (0, b"", b""))
    source = tmp_path / NAME
    source.write_bytes(b"x")
    asyncio.run(copier(tmp_path, runner).copy(settings(), source, 7))
    call = runner.calls[0]
    args = call["args"]
    assert args[:3] == ["sftp", "-b", "-"]
    assert args[-1] == ALIAS  # what was typed never stands where it could be an option
    for option in (
        "-oHostName=nas.fritz.box",
        "-oUser=sicherung",
        "-oPort=22",
        "-oStrictHostKeyChecking=yes",
        "-oBatchMode=yes",
        "-oIdentitiesOnly=yes",
        "-oIdentityAgent=none",
        "-oGlobalKnownHostsFile=/dev/null",
        f"-oHostKeyAlias={ALIAS}",
        "-oHostKeyAlgorithms=ssh-ed25519",
    ):
        assert option in args
    assert args[args.index("-F") + 1] == "/dev/null"
    assert call["known"] == f"{ALIAS} {HOST_KEY}\n"
    assert not [p for p in (data / "ssh").iterdir() if p.name.startswith("known_hosts")]
    assert call["cwd"] == tmp_path  # the local file is named by its name only
    folder = "backups/confluxius-pi4"
    assert call["batch"] == [
        f'-mkdir "{folder}"',
        f'-rm "{folder}/{NAME}.part"',
        f'put {NAME} "{folder}/{NAME}.part"',
        f'-rm "{folder}/{NAME}"',
        f'rename "{folder}/{NAME}.part" "{folder}/{NAME}"',
    ]


def test_after_the_copy_the_server_keeps_the_newest_of_each_day(tmp_path, data):
    listed = "\n".join(
        [
            'sftp> ls -1 "backups/confluxius-pi4"',
            "backups/confluxius-pi4/confluxius-backup-20261214T023000Z.cfxbackup",
            "backups/confluxius-pi4/confluxius-backup-20261215T023000Z.cfxbackup",
            "backups/confluxius-pi4/confluxius-backup-20261215T120000Z.cfxbackup",
            "backups/confluxius-pi4/confluxius-backup-20261216T023000Z.cfxbackup.part",
            "backups/confluxius-pi4/eigene-datei.txt",
            f"backups/confluxius-pi4/{NAME}",
        ]
    ).encode()
    runner = Runner((0, b"", b""), (0, listed, b""), (0, b"", b""))
    source = tmp_path / NAME
    source.write_bytes(b"x")
    now = datetime(2026, 12, 17, 2, 30, tzinfo=UTC)
    gone = asyncio.run(copier(tmp_path, runner).copy(settings(), source, 2, now))
    assert gone == [
        "confluxius-backup-20261214T023000Z.cfxbackup",
        "confluxius-backup-20261215T023000Z.cfxbackup",
    ]
    assert runner.calls[2]["batch"] == [
        '-rm "backups/confluxius-pi4/confluxius-backup-20261214T023000Z.cfxbackup"',
        '-rm "backups/confluxius-pi4/confluxius-backup-20261215T023000Z.cfxbackup"',
        '-rm "backups/confluxius-pi4/confluxius-backup-20261216T023000Z.cfxbackup.part"',
    ]


@pytest.mark.parametrize(
    ("err", "kind"),
    [
        (
            b"user@nas: Permission denied (publickey,password).\r\nConnection closed",
            "copy_auth_failed",
        ),
        (b"Host key verification failed.\r\nConnection closed", "copy_host_key_changed"),
        (b"ssh: connect to host nas port 22: Connection refused", "copy_unreachable"),
        (b'dest open "backups/x": No such file or directory', "copy_folder_missing"),
        (b'dest open "backups/x": Permission denied', "copy_folder_missing"),
        (b"write remote: No space left on device", "copy_no_space"),
        (b"something else", "copy_failed"),
    ],
)
def test_what_openssh_says_becomes_a_kind(err, kind):
    assert kind_of(err) == kind


def test_a_failed_copy_names_the_kind_only(tmp_path, data):
    runner = Runner((255, b"", b"sicherung@nas.fritz.box: Permission denied (publickey)."))
    source = tmp_path / NAME
    source.write_bytes(b"x")
    with pytest.raises(RemoteError) as raised:
        asyncio.run(copier(tmp_path, runner).copy(settings(), source, 7))
    assert str(raised.value) == "copy_auth_failed"


def test_the_test_writes_a_probe_into_the_folder_of_the_device_and_removes_it(tmp_path, data):
    runner = Runner()
    asyncio.run(copier(tmp_path, runner).test(settings(folder="/srv/backup/")))
    assert runner.calls[0]["batch"] == [
        '-mkdir "/srv/backup/confluxius-pi4"',
        'put .confluxius-probe "/srv/backup/confluxius-pi4/.confluxius-probe"',
        'rm "/srv/backup/confluxius-pi4/.confluxius-probe"',
    ]


def test_without_a_folder_the_files_go_into_the_home_directory(tmp_path):
    assert copier(tmp_path, Runner()).folder(settings(folder="")) == "confluxius-pi4"


def test_a_program_that_hangs_is_killed_and_told_as_unreachable(tmp_path, data):
    async def body():
        started = []

        async def slow(args, given, cwd, env=None):
            started.append(1)
            return await backup_remote.run_process(["sleep", "30"], given, cwd)

        remote = RemoteCopy(data, runner=slow)
        return await remote._call(["sleep"], b"", None, 0.2), started

    (code, _, err), started = asyncio.run(body())
    assert started == [1]
    assert code == -1 and kind_of(err) == "copy_unreachable"


def test_a_cancelled_program_does_not_live_on():
    async def body():
        task = asyncio.create_task(backup_remote.run_process(["sleep", "30"], b"", None))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(body())


def test_a_program_that_answers_is_heard(tmp_path):
    code, out, _ = asyncio.run(backup_remote.run_process(["cat"], b"hallo", None))
    assert (code, out) == (0, b"hallo")


def test_the_device_folder_comes_from_the_name_and_a_mark_of_the_machine(monkeypatch, tmp_path):
    monkeypatch.setattr(backup_remote.socket, "gethostname", lambda: "Raspi 4/../x")
    first, second = tmp_path / "a", tmp_path / "b"
    first.write_text("0123456789abcdef0123456789abcdef\n")
    second.write_text("fedcba9876543210fedcba9876543210\n")
    one = backup_remote.device_folder(first)
    assert one.startswith("confluxius-Raspi-4-..-x-") and len(one.rsplit("-", 1)[1]) == 8
    assert backup_remote.device_folder(first) == one
    assert backup_remote.device_folder(second) != one  # two devices of one name stay apart
    assert backup_remote.device_folder(tmp_path / "missing") == "confluxius-Raspi-4-..-x"

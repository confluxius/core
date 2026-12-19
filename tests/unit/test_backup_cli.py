import io
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import test_backup
from test_restore import fill

from confluxius.__main__ import main
from confluxius.storage.backup import create_backup
from confluxius.storage.backup_key import KEY_FILE, new_device_key, save_device_key

dirs = test_backup.dirs
PASSWORD = "ein langes Passwort"


@pytest.fixture
def env(dirs, monkeypatch):
    data, config, target = dirs
    monkeypatch.setenv("CONFLUXIUS_DATA_DIR", str(data))
    monkeypatch.setenv("CONFLUXIUS_CONFIG_DIR", str(config))
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    fill(data)
    save_device_key(data, new_device_key(PASSWORD, 1, "hash", datetime.now(UTC)))
    return data, config, target


def test_backup_prints_json_and_exits_0(env, capsys):
    _, _, target = env

    code = main(["backup", str(target)])

    body = json.loads(capsys.readouterr().out)
    assert code == 0
    assert body["path"].startswith(str(target)) and body["path"].endswith(".cfxbackup")
    assert body["size"] == Path(body["path"]).stat().st_size
    assert body["damaged"] == [] and body["seconds"] >= 0


def test_backup_without_a_key_says_how_to_get_one(env, capsys):
    data, _, target = env
    (data / KEY_FILE).unlink()

    code = main(["backup", str(target)])

    captured = capsys.readouterr()
    assert code == 1 and captured.out == ""
    assert captured.err.startswith("error: no_key (sign in once as the first operator)")
    assert list(target.iterdir()) == []


def test_backup_failure_exits_1_with_the_keyword_on_stderr(env, capsys):
    data, _, _ = env

    code = main(["backup", str(data / "inside")])

    captured = capsys.readouterr()
    assert code == 1 and captured.out == ""
    assert captured.err.startswith("error: target_inside_data_dir")


def test_include_secrets_is_still_accepted(env, capsys):
    _, _, target = env

    assert main(["backup", str(target), "--include-secrets"]) == 0


def test_a_bad_option_exits_2(env):
    _, _, target = env

    with pytest.raises(SystemExit) as caught:
        main(["backup", str(target), "--pages=-1"])

    assert caught.value.code == 2


def test_restore_prints_json_and_exits_0(env, tmp_path, monkeypatch, capsys):
    _, _, target = env
    assert main(["backup", str(target)]) == 0
    path = json.loads(capsys.readouterr().out)["path"]
    other = tmp_path / "other"
    (other / "data").mkdir(parents=True)
    (other / "config").mkdir()
    monkeypatch.setenv("CONFLUXIUS_DATA_DIR", str(other / "data"))
    monkeypatch.setenv("CONFLUXIUS_CONFIG_DIR", str(other / "config"))

    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))

    code = main(["restore", path, "--password-stdin"])

    body = json.loads(capsys.readouterr().out)
    assert code == 0 and body["moved_to"] is None
    assert sorted(body["restored"]) == [
        "auth.db",
        "closings.db",
        "commands.db",
        "config.db",
        "confluxius.db",
        "series.db",
    ]
    assert (other / "data" / "confluxius.db").exists()


def test_restore_says_that_releases_come_with_the_backup(env, tmp_path, monkeypatch, capsys):
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):  # an English terminal
        monkeypatch.delenv(name, raising=False)
    _, _, target = env
    assert main(["backup", str(target)]) == 0
    path = json.loads(capsys.readouterr().out)["path"]
    other = tmp_path / "other"
    (other / "data").mkdir(parents=True)
    (other / "config").mkdir()
    monkeypatch.setenv("CONFLUXIUS_DATA_DIR", str(other / "data"))
    monkeypatch.setenv("CONFLUXIUS_CONFIG_DIR", str(other / "config"))

    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))

    code = main(["restore", path, "--password-stdin"])

    captured = capsys.readouterr()
    assert code == 0
    assert "restored" in json.loads(captured.out)  # stdout stays pure JSON
    notes = [line for line in captured.err.splitlines() if line.startswith("note:")]
    assert len(notes) == 1
    assert "control" in notes[0] and "output releases" in notes[0]


def other_folders(tmp_path, monkeypatch):
    other = tmp_path / "other"
    (other / "data").mkdir(parents=True)
    (other / "config").mkdir()
    monkeypatch.setenv("CONFLUXIUS_DATA_DIR", str(other / "data"))
    monkeypatch.setenv("CONFLUXIUS_CONFIG_DIR", str(other / "config"))
    return other


def made(target, capsys):
    assert main(["backup", str(target)]) == 0
    return Path(json.loads(capsys.readouterr().out)["path"])


def test_restore_refused_exits_1(env, tmp_path, monkeypatch, capsys):
    path = made(env[2], capsys)
    other = other_folders(tmp_path, monkeypatch)
    path.write_bytes(path.read_bytes()[:-3])
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))

    code = main(["restore", str(path), "--password-stdin"])

    captured = capsys.readouterr()
    assert code == 1 and captured.err.startswith("error: damaged")
    assert list((other / "data").iterdir()) == [] and path.exists()


@pytest.mark.parametrize("password, code", [(PASSWORD, 0), ("falsch falsch", 1)])
def test_restore_reads_the_password_from_stdin(env, tmp_path, monkeypatch, capsys, password, code):
    path = made(env[2], capsys)
    other = other_folders(tmp_path, monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO(password + "\n"))

    assert main(["restore", str(path), "--password-stdin", "--with-config"]) == code

    captured = capsys.readouterr()
    assert (other / "config" / "secrets.yaml").exists() is (code == 0)
    assert password not in captured.out + captured.err
    if code:
        assert captured.err.startswith("error: password_wrong")


def test_restore_asks_for_the_password(env, tmp_path, monkeypatch, capsys):
    path = made(env[2], capsys)
    other_folders(tmp_path, monkeypatch)
    asked = []
    monkeypatch.setattr("getpass.getpass", lambda prompt: asked.append(prompt) or PASSWORD)

    assert main(["restore", str(path)]) == 0
    assert asked == ["password of the backup: "]


def test_restore_still_takes_a_backup_directory(env, tmp_path, monkeypatch, capsys):
    data, config, target = env
    old = create_backup(data, config, target, now=datetime.now(UTC), version="0.1.0")
    other = other_folders(tmp_path, monkeypatch)

    assert main(["restore", str(old.path)]) == 0
    assert (other / "data" / "confluxius.db").exists()


def test_the_other_options_still_work(tmp_path, capsys):
    path = tmp_path / "confluxius.yaml"
    path.write_text("language: en\n", encoding="utf-8")

    assert main(["--config", str(path), "--check-config"]) == 0


def test_backup_creates_a_new_target_directory(env, tmp_path, capsys):
    new = tmp_path / "fresh" / "target"

    assert main(["backup", str(new)]) == 0

    assert json.loads(capsys.readouterr().out)["path"].startswith(str(new))


def test_an_io_error_is_reported_without_a_traceback(env, monkeypatch, capsys):
    _, _, target = env

    def broken(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr("confluxius.storage.backup.shutil.copy2", broken)

    code = main(["backup", str(target)])

    captured = capsys.readouterr()
    assert code == 1 and captured.err.startswith("error: io_failed")


def test_a_damaged_database_gives_a_partial_backup_and_exit_1(env, capsys):
    data, _, target = env
    for suffix in ("-wal", "-shm"):
        (data / f"closings.db{suffix}").unlink(missing_ok=True)
    (data / "closings.db").write_bytes(b"garbage" * 500)

    code = main(["backup", str(target)])

    captured = capsys.readouterr()
    body = json.loads(captured.out)
    assert code == 1 and body["damaged"] == ["closings.db"]
    assert captured.err.startswith("error: source_damaged closings.db")


def test_the_configuration_named_with_config_is_the_one_saved_and_restored(
    env, tmp_path, monkeypatch, capsys
):
    _, config, target = env
    mine = config / "anlage.yaml"
    mine.write_text("name: Meine\n", encoding="utf-8")
    assert main(["backup", str(target), "--config", str(mine)]) == 0
    path = Path(json.loads(capsys.readouterr().out)["path"])
    other = other_folders(tmp_path, monkeypatch)
    there = other / "config" / "anlage.yaml"
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))

    code = main(["restore", str(path), "--password-stdin", "--with-config", "--config", str(there)])

    assert code == 0, capsys.readouterr().err
    assert there.read_text(encoding="utf-8") == "name: Meine\n"
    assert not (other / "config" / "confluxius.yaml").exists()


def test_restore_with_config_names_the_configuration_files(env, tmp_path, monkeypatch, capsys):
    # the output listed only the databases, though confluxius.yaml and secrets.yaml came back too
    _, config, target = env
    (config / "confluxius.yaml").write_text("web: {port: 8470}\n", encoding="utf-8")
    (config / "secrets.yaml").write_text("{}\n", encoding="utf-8")
    assert main(["backup", str(target)]) == 0
    path = json.loads(capsys.readouterr().out)["path"]
    other_folders(tmp_path, monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))

    assert main(["restore", path, "--password-stdin", "--with-config"]) == 0

    body = json.loads(capsys.readouterr().out)
    assert body["configuration"] == ["confluxius.yaml", "secrets.yaml"]


def test_restore_without_config_names_no_configuration(env, tmp_path, monkeypatch, capsys):
    _, _, target = env
    assert main(["backup", str(target)]) == 0
    path = json.loads(capsys.readouterr().out)["path"]
    other_folders(tmp_path, monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))

    assert main(["restore", path, "--password-stdin"]) == 0

    assert json.loads(capsys.readouterr().out)["configuration"] == []


@pytest.mark.parametrize(
    ("variables", "words"),
    [
        ({"LANG": "de_DE.UTF-8"}, "Hauptschalter"),
        ({"LANG": "en_GB.UTF-8"}, "master switch"),
        ({"LC_ALL": "de_AT.UTF-8", "LANG": "en_US.UTF-8"}, "Hauptschalter"),
        ({}, "master switch"),
    ],
)
def test_the_restore_note_speaks_the_language_of_the_terminal(
    env, tmp_path, monkeypatch, capsys, variables, words
):
    # in a German terminal the note was English
    for name in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        monkeypatch.delenv(name, raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    _, _, target = env
    assert main(["backup", str(target)]) == 0
    path = json.loads(capsys.readouterr().out)["path"]
    other_folders(tmp_path, monkeypatch)
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))

    assert main(["restore", path, "--password-stdin"]) == 0

    notes = [line for line in capsys.readouterr().err.splitlines() if line.startswith("note:")]
    assert len(notes) == 1 and words in notes[0]

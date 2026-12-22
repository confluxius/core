"""The Linux install scripts, run with a stand-in for python3, pip and systemd."""

import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "packaging" / "linux"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

FAKE_PYTHON = """#!/bin/bash
# stand-in for python3: the version check and `-m venv DIR` (with a pip that only leaves a mark)
if [ "$1" = "-c" ]; then
  case "$2" in
    *ensurepip*) [ "${FAKE_VENV_OK:-1}" = 1 ] && exit 0 || exit 1 ;;
    *"[:2]"*) echo 3.9; exit 0 ;;
  esac
  [ "${FAKE_PY_OK:-1}" = 1 ] && echo True || echo False
  exit 0
fi
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
  mkdir -p "$3/bin"
  printf '#!/bin/bash\\necho "$@" >> "%s/pip.log"\\n' "$3" > "$3/bin/pip"
  chmod +x "$3/bin/pip"
  exit 0
fi
exit 1
"""


class Rig:
    def __init__(self, tmp_path: Path, python_ok: bool = True):
        self.root = tmp_path
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        fake = self.bin / "python3"
        fake.write_text(FAKE_PYTHON, encoding="utf-8", newline="\n")
        fake.chmod(0o755)
        self.package = tmp_path / "package"
        self.package.mkdir()
        for name in ("install.sh", "uninstall.sh", "confluxius-update"):
            target = self.package / name
            shutil.copyfile(SCRIPTS / name, target)
        (self.package / "confluxius-0.1.0-py3-none-any.whl").write_bytes(b"wheel")
        (self.package / "requirements.txt").write_text("psutil==6.0.0\n", encoding="utf-8")
        (self.package / "confluxius.service").write_text("[Unit]\n", encoding="utf-8")
        self.prefix = tmp_path / "opt"
        self.etc = tmp_path / "etc"
        self.var = tmp_path / "var"
        self.backups = tmp_path / "backups"
        self.update_backups = tmp_path / "update-backups"
        self.units = tmp_path / "units"
        self.units.mkdir()
        self.wrapper = tmp_path / "usrbin" / "confluxius-update"
        self.env = {
            **os.environ,
            "PATH": f"{self.bin.as_posix()}{os.pathsep}{os.environ['PATH']}",
            "CONFLUXIUS_PREFIX": self.prefix.as_posix(),
            "CONFLUXIUS_ETC": self.etc.as_posix(),
            "CONFLUXIUS_VAR": self.var.as_posix(),
            "CONFLUXIUS_BACKUP": self.backups.as_posix(),
            "CONFLUXIUS_UPDATE_BACKUP": self.update_backups.as_posix(),
            "CONFLUXIUS_UNIT_DIR": self.units.as_posix(),
            "CONFLUXIUS_BIN_DIR": (tmp_path / "usrbin").as_posix(),
            "CONFLUXIUS_SKIP_SERVICE": "1",
            "FAKE_PY_OK": "1" if python_ok else "0",
        }

    def run(
        self, script: str, *args: str, answers: list[str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        done = subprocess.run(
            [BASH, (self.package / script).as_posix(), *args],
            env=self.env,
            capture_output=True,
            check=False,
            # bytes: in text mode Windows would send the answers with CR LF
            input="".join(a + chr(10) for a in answers or []).encode(),
        )
        return subprocess.CompletedProcess(
            done.args, done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
        )


def test_install_check_rejects_python_39(tmp_path):
    rig = Rig(tmp_path, python_ok=False)
    result = rig.run("install.sh", "--check")
    assert result.returncode == 1
    assert "3.11" in result.stdout + result.stderr
    assert "Python 3.9" in result.stderr  # the version found is named
    assert not rig.prefix.exists() and not rig.etc.exists() and not rig.var.exists()


def test_install_check_accepts_python_311(tmp_path):
    assert Rig(tmp_path).run("install.sh", "--check").returncode == 0


def test_install_check_needs_the_wheel(tmp_path):
    rig = Rig(tmp_path)
    next(rig.package.glob("*.whl")).unlink()
    assert rig.run("install.sh", "--check").returncode == 1


def test_install_check_needs_the_pinned_versions(tmp_path):
    rig = Rig(tmp_path)
    (rig.package / "requirements.txt").unlink()
    result = rig.run("install.sh", "--check")
    assert result.returncode == 1
    assert "requirements.txt" in result.stderr


def test_the_libraries_are_installed_only_with_known_hashes(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run("install.sh").returncode == 0
    log = (rig.prefix / "venv" / "pip.log").read_text(encoding="utf-8")
    libraries, program = (line.split() for line in log.splitlines())
    assert "--require-hashes" in libraries
    assert libraries[libraries.index("-r") + 1].endswith("/requirements.txt")
    assert "--no-deps" in program and program[-1].endswith(".whl")


def test_install_creates_environment_directories_and_start_config(tmp_path):
    rig = Rig(tmp_path)
    result = rig.run("install.sh")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (rig.prefix / "venv" / "bin" / "pip").exists()
    assert rig.etc.is_dir() and rig.var.is_dir()
    assert (rig.units / "confluxius.service").exists()
    config = (rig.etc / "confluxius.yaml").read_text(encoding="utf-8")
    assert "web:" in config and "host: 0.0.0.0" in config
    log = (rig.prefix / "venv" / "pip.log").read_text(encoding="utf-8")
    assert "confluxius-0.1.0-py3-none-any.whl" in log


def test_a_second_run_leaves_config_and_data_untouched(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run("install.sh").returncode == 0
    config = rig.etc / "confluxius.yaml"
    config.write_text("web: {port: 9000}\n", encoding="utf-8", newline="\n")
    (rig.etc / "secrets.yaml").write_text("k: v\n", encoding="utf-8", newline="\n")
    (rig.var / "confluxius.db").write_bytes(b"data")
    assert rig.run("install.sh").returncode == 0
    assert config.read_text(encoding="utf-8") == "web: {port: 9000}\n"
    assert (rig.etc / "secrets.yaml").read_text(encoding="utf-8") == "k: v\n"
    assert (rig.var / "confluxius.db").read_bytes() == b"data"


def test_uninstall_keeps_config_and_data_without_purge(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run("install.sh").returncode == 0
    (rig.var / "confluxius.db").write_bytes(b"data")
    assert rig.run("uninstall.sh").returncode == 0
    assert not rig.prefix.exists()
    assert (rig.etc / "confluxius.yaml").exists() and (rig.var / "confluxius.db").exists()


def test_uninstall_purge_removes_them(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run("install.sh").returncode == 0
    assert rig.run("uninstall.sh", "--purge").returncode == 0
    assert not rig.prefix.exists() and not rig.etc.exists() and not rig.var.exists()


def test_install_creates_the_backup_folder_and_leaves_its_files(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run("install.sh").returncode == 0
    assert rig.backups.is_dir()
    assert oct(rig.backups.stat().st_mode & 0o777) == "0o750"
    (rig.backups / "a.cfxbackup").write_bytes(b"x")
    assert rig.run("install.sh").returncode == 0
    assert (rig.backups / "a.cfxbackup").read_bytes() == b"x"


def test_uninstall_keeps_the_backups_and_names_them(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run("install.sh").returncode == 0
    (rig.backups / "a.cfxbackup").write_bytes(b"x")
    result = rig.run("uninstall.sh")
    assert result.returncode == 0 and (rig.backups / "a.cfxbackup").exists()
    assert rig.backups.as_posix() in result.stdout


def test_uninstall_purge_removes_the_backups(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run("install.sh").returncode == 0
    assert rig.run("uninstall.sh", "--purge").returncode == 0
    assert not rig.backups.exists()


@pytest.mark.parametrize("name", ["install.sh", "uninstall.sh"])
def test_scripts_have_valid_syntax_and_lf_endings(name):
    assert b"\r" not in (SCRIPTS / name).read_bytes()
    check = subprocess.run(
        [BASH, "-n", (SCRIPTS / name).as_posix()], capture_output=True, check=False
    )
    assert check.returncode == 0, check.stderr


def test_install_check_asks_for_the_venv_package(tmp_path):
    rig = Rig(tmp_path)
    rig.env["FAKE_VENV_OK"] = "0"
    result = rig.run("install.sh", "--check")
    assert result.returncode == 1
    assert "python3-venv" in result.stdout + result.stderr
    assert not rig.prefix.exists()


def write_script(path: Path, lines: list[str]) -> None:
    path.write_text(chr(10).join(lines) + chr(10), encoding="utf-8", newline="")
    path.chmod(0o755)


def service_rig(tmp_path, *, restart_ok: bool, active: bool) -> Rig:
    """A rig that runs the service steps, with a systemctl and a journalctl that only answer."""
    rig = Rig(tmp_path)
    write_script(
        rig.bin / "systemctl",
        [
            "#!/bin/bash",
            'case "$1" in',
            f"  restart) exit {0 if restart_ok else 1} ;;",
            f"  is-active) exit {0 if active else 3} ;;",
            "esac",
            "exit 0",
        ],
    )
    write_script(rig.bin / "journalctl", ["#!/bin/bash", "echo FAKE-JOURNAL"])
    rig.env["CONFLUXIUS_SYSTEMCTL"] = (rig.bin / "systemctl").as_posix()
    rig.env["CONFLUXIUS_WAIT_SECONDS"] = "1"
    return rig


def test_a_service_that_fails_to_start_is_explained_in_german(tmp_path):
    rig = service_rig(tmp_path, restart_ok=False, active=False)
    result = rig.run("install.sh")
    assert result.returncode == 1
    assert "Der Dienst läuft nicht" in result.stderr
    assert "FAKE-JOURNAL" in result.stdout


def test_a_running_service_ends_with_the_instructions(tmp_path):
    rig = service_rig(tmp_path, restart_ok=True, active=True)
    result = rig.run("install.sh")
    assert result.returncode == 0, result.stderr
    assert "confluxius läuft." in result.stdout


@pytest.mark.parametrize("arguments", [["--chek"], ["--check", "--now"], ["--purge"]])
def test_install_refuses_arguments_it_does_not_know(tmp_path, arguments):
    rig = Rig(tmp_path)
    result = rig.run("install.sh", *arguments)
    assert result.returncode == 1
    assert "Unbekanntes Argument" in result.stderr
    assert not rig.prefix.exists() and not rig.etc.exists()


def test_the_folders_of_config_and_data_are_for_the_service_only(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run("install.sh").returncode == 0
    assert oct(rig.etc.stat().st_mode & 0o777) == "0o750"
    assert oct(rig.var.stat().st_mode & 0o777) == "0o750"
    assert oct((rig.units / "confluxius.service").stat().st_mode & 0o777) == "0o644"


def test_the_unit_asks_systemd_for_the_same_modes():
    unit = (SCRIPTS.parent / "systemd" / "confluxius.service").read_text(encoding="utf-8")
    assert "ConfigurationDirectoryMode=0750" in unit
    assert "StateDirectoryMode=0750" in unit


def test_the_unit_limits_the_service_but_leaves_what_it_needs():
    text = (SCRIPTS.parent / "systemd" / "confluxius.service").read_text(encoding="utf-8")
    lines = {line for line in text.splitlines() if not line.startswith("#")}
    assert {"NoNewPrivileges=yes", "CapabilityBoundingSet=", "ProtectSystem=full"} <= lines
    assert "ReadWritePaths=/etc/confluxius" in lines  # profiles, secrets, a restore
    # psutil lists the network addresses over netlink; sd_notify is a unix socket
    assert "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK" in lines
    # the serial ports, a backup folder anywhere and the look at the clock would be gone
    barred = ("PrivateDevices", "ProtectClock", "DevicePolicy", "ProtectHome", "SystemCallFilter")
    assert not [line for line in lines if line.startswith(barred)]


def test_the_service_is_enabled_on_the_first_run_only(tmp_path):
    rig = service_rig(tmp_path, restart_ok=True, active=True)
    log = tmp_path / "systemctl.log"
    write_script(
        rig.bin / "systemctl",
        ["#!/bin/bash", f'echo "$@" >> "{log.as_posix()}"', "exit 0"],
    )
    assert rig.run("install.sh").returncode == 0
    assert rig.run("install.sh").returncode == 0
    calls = log.read_text(encoding="utf-8").splitlines()
    assert calls.count("enable confluxius") == 1
    assert calls.count("restart confluxius") == 2


# a stand-in for `confluxius auth setup`: records its call, rejects short passwords
FAKE_CONFLUXIUS = """#!/bin/bash
read -r password
echo "$@ password=$password config=$CONFLUXIUS_CONFIG_DIR" >> "$0.log"
[ -n "${FAKE_AUTH_ERROR:-}" ] && { echo "error: $FAKE_AUTH_ERROR" >&2; exit 1; }
[ "${#password}" -ge 12 ] || { echo "error: password_too_short" >&2; exit 1; }
echo '{"name": "x"}'
"""

GOOD = "a long password"


def asking_rig(tmp_path: Path) -> Rig:
    rig = service_rig(tmp_path, restart_ok=True, active=True)
    folder = rig.prefix / "venv" / "bin"
    folder.mkdir(parents=True)
    write_script(folder / "pip", ["#!/bin/bash", "echo PIP-NOISE"])
    write_script(folder / "python", ["#!/bin/bash", f'exec "{sys.executable}" "$@"'])
    (folder / "confluxius").write_text(FAKE_CONFLUXIUS, encoding="utf-8", newline="\n")
    (folder / "confluxius").chmod(0o755)
    rig.env["CONFLUXIUS_ASK"] = "1"
    return rig


def auth_calls(rig: Rig) -> list[str]:
    log = rig.prefix / "venv" / "bin" / "confluxius.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_a_fresh_installation_asks_for_the_first_user(tmp_path):
    rig = asking_rig(tmp_path)
    result = rig.run("install.sh", answers=["", GOOD, GOOD])
    assert result.returncode == 0, result.stdout + result.stderr
    [call] = auth_calls(rig)
    assert call.startswith(f"auth setup --name admin --password-stdin password={GOOD} ")
    assert call.endswith(f"config={rig.etc.as_posix()}")
    assert "Benutzer „admin“ angelegt" in result.stdout
    assert "auth setup --name" not in result.stdout
    assert GOOD not in result.stdout + result.stderr


def test_a_short_or_mistyped_password_is_asked_again(tmp_path):
    rig = asking_rig(tmp_path)
    answers = ["anna", "short", "short", "anna", GOOD, "other", "anna", GOOD, GOOD]
    result = rig.run("install.sh", answers=answers)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "mindestens 12 Zeichen" in result.stderr
    assert "stimmen nicht überein" in result.stderr
    assert len(auth_calls(rig)) == 2
    assert "Benutzer „anna“ angelegt" in result.stdout


@pytest.mark.parametrize("answers", [["-"], []])
def test_the_question_can_be_skipped(tmp_path, answers):
    rig = asking_rig(tmp_path)
    result = rig.run("install.sh", answers=answers)
    assert result.returncode == 0, result.stdout + result.stderr
    assert auth_calls(rig) == []
    assert "auth setup --name admin" in result.stdout


def test_another_error_ends_the_questions_but_not_the_installation(tmp_path):
    rig = asking_rig(tmp_path)
    rig.env["FAKE_AUTH_ERROR"] = "auth_unavailable"
    result = rig.run("install.sh", answers=["admin", GOOD, GOOD])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "auth_unavailable" in result.stderr
    assert "auth setup --name admin" in result.stdout


def test_an_update_does_not_ask(tmp_path):
    rig = asking_rig(tmp_path)
    rig.var.mkdir()
    (rig.var / "auth.db").write_bytes(b"x")
    result = rig.run("install.sh", answers=["admin", GOOD, GOOD])
    assert result.returncode == 0, result.stdout + result.stderr
    assert auth_calls(rig) == []


def test_without_a_terminal_nothing_is_asked(tmp_path):
    rig = asking_rig(tmp_path)
    del rig.env["CONFLUXIUS_ASK"]
    assert rig.run("install.sh").returncode == 0
    assert auth_calls(rig) == []


def test_the_output_of_pip_appears_only_when_it_fails(tmp_path):
    rig = asking_rig(tmp_path)
    assert "PIP-NOISE" not in rig.run("install.sh", answers=["-"]).stdout
    write_script(rig.prefix / "venv" / "bin" / "pip", ["#!/bin/bash", "echo PIP-NOISE", "exit 1"])
    failed = rig.run("install.sh", answers=["-"])
    assert failed.returncode == 1
    assert "PIP-NOISE" in failed.stdout + failed.stderr


def test_the_health_check_counts_any_answer_of_the_service(tmp_path):
    """A platform that only serves the setup answers 403 to the health call: it is running."""
    import http.server
    import re
    import sys
    import threading

    class Refusing(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(403)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Refusing)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        text = (SCRIPTS / "install.sh").read_text(encoding="utf-8")
        code = re.search(
            r"-c '(import ssl.*?)' > /dev/null 2>&1" + chr(10) + "}", text, re.DOTALL
        ).group(1)
        code = code.replace("8470", str(server.server_address[1]))
        result = subprocess.run(
            [sys.executable, "-c", code], check=False, capture_output=True, timeout=30
        )
        assert result.returncode == 0, result.stderr.decode()
    finally:
        server.shutdown()


def database_with_users(rig: Rig, users: int) -> None:
    rig.var.mkdir()
    with sqlite3.connect(rig.var / "auth.db") as db:
        db.execute("CREATE TABLE users (name TEXT)")
        db.executemany("INSERT INTO users VALUES (?)", [(f"u{i}",) for i in range(users)])
    db_file = rig.var / "auth.db"
    assert db_file.exists()


def test_a_database_without_users_still_asks_for_the_first_one(tmp_path):
    """The service creates auth.db on its first start, also when nobody has been set up yet."""
    rig = asking_rig(tmp_path)
    database_with_users(rig, 0)
    result = rig.run("install.sh", answers=["", GOOD, GOOD])
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(auth_calls(rig)) == 1 and "Benutzer „admin“ angelegt" in result.stdout


def test_a_database_with_a_user_is_an_update_and_does_not_ask(tmp_path):
    rig = asking_rig(tmp_path)
    database_with_users(rig, 1)
    result = rig.run("install.sh", answers=["admin", GOOD, GOOD])
    assert result.returncode == 0, result.stdout + result.stderr
    assert auth_calls(rig) == []
    assert "Ersteinrichtung" not in result.stdout  # somebody is set up: no setup instructions
    assert "mit Ihrem bisherigen Benutzer an: https://" in result.stdout


def update_rig(tmp_path: Path, *, fail_restart: int = 0, pip: list[str] | None = None) -> Rig:
    """A rig with an installed program (0.1.0) and data, and a systemctl that counts and can fail."""
    rig = Rig(tmp_path)
    dist = (
        rig.prefix / "venv" / "lib" / "python3.11" / "site-packages" / "confluxius-0.1.0.dist-info"
    )
    dist.mkdir(parents=True)
    if pip is not None:
        (rig.prefix / "venv" / "bin").mkdir(parents=True)
        write_script(rig.prefix / "venv" / "bin" / "pip", ["#!/bin/bash", *pip])
    rig.etc.mkdir()
    (rig.etc / "confluxius.yaml").write_text("web: {}", encoding="utf-8")
    rig.var.mkdir()
    (rig.var / "data.db").write_bytes(b"before")
    log = tmp_path / "systemctl.log"
    state = tmp_path / "restarts"
    write_script(
        rig.bin / "systemctl",
        [
            "#!/bin/bash",
            f'echo "$@" >> "{log.as_posix()}"',
            f'n=$(cat "{state.as_posix()}" 2>/dev/null || echo 0)',
            'case "$1" in',
            f'  restart) echo $((n + 1)) > "{state.as_posix()}"; [ $((n + 1)) = {fail_restart} ] && exit 1; exit 0 ;;',
            f'  is-active) [ "$n" = {fail_restart} ] && exit 3; exit 0 ;;',
            "esac",
            "exit 0",
        ],
    )
    write_script(rig.bin / "journalctl", ["#!/bin/bash", "echo FAKE-JOURNAL"])
    rig.env["CONFLUXIUS_SYSTEMCTL"] = (rig.bin / "systemctl").as_posix()
    rig.env["CONFLUXIUS_WAIT_SECONDS"] = "1"
    return rig


def test_update_backs_up_program_etc_and_var_before_installing(tmp_path):
    rig = update_rig(tmp_path)
    result = rig.run("install.sh")
    assert result.returncode == 0, result.stdout + result.stderr
    (backup,) = rig.update_backups.glob("pre-update-0.1.0-*")
    assert all((backup / f"{name}.tar").is_file() for name in ("program", "etc", "var"))
    with tarfile.open(backup / "var.tar") as archive:
        listing = archive.getnames()
    assert "var/data.db" in listing


def test_update_backups_are_root_only_and_not_in_the_service_backup_folder(tmp_path):
    rig = update_rig(tmp_path)
    assert rig.run("install.sh").returncode == 0
    assert not list(rig.backups.glob("pre-update-*"))
    assert list(rig.update_backups.glob("pre-update-0.1.0-*"))
    assert oct(rig.update_backups.stat().st_mode & 0o777) == "0o700"


def test_an_existing_backup_entry_with_the_same_name_aborts_before_any_change(tmp_path):
    rig = update_rig(tmp_path)
    rig.env["CONFLUXIUS_STAMP"] = "20260101T000001"
    taken = rig.update_backups / "pre-update-0.1.0-20260101T000001"
    taken.mkdir(parents=True)
    (taken / "keep.txt").write_text("mine", encoding="utf-8")
    result = rig.run("install.sh")
    assert result.returncode == 1
    assert "existiert bereits" in result.stderr
    assert not (rig.prefix / "venv" / "pip.log").exists()
    assert (taken / "keep.txt").read_text(encoding="utf-8") == "mine"
    assert (rig.var / "data.db").read_bytes() == b"before"
    assert not (tmp_path / "systemctl.log").exists()  # the service was never touched


def test_first_installation_makes_no_backup(tmp_path):
    rig = service_rig(tmp_path, restart_ok=True, active=True)
    assert rig.run("install.sh").returncode == 0
    assert not list(rig.update_backups.glob("pre-update-*"))


def test_failed_start_rolls_back_program_and_data(tmp_path):
    rig = update_rig(tmp_path, fail_restart=1)
    dist = (
        rig.prefix / "venv" / "lib" / "python3.11" / "site-packages" / "confluxius-0.1.0.dist-info"
    )
    # the update changes the data before it fails
    write_script(
        rig.bin / "journalctl",
        [
            "#!/bin/bash",
            f'echo changed > "{(rig.var / "data.db").as_posix()}"',
            "echo FAKE-JOURNAL",
        ],
    )
    result = rig.run("install.sh")
    assert result.returncode == 1
    assert "zurückgenommen" in result.stdout + result.stderr
    assert (rig.var / "data.db").read_bytes() == b"before"
    assert dist.is_dir()
    assert not (rig.prefix / "venv" / "pip.log").exists()
    calls = (tmp_path / "systemctl.log").read_text(encoding="utf-8").splitlines()
    assert calls.count("start confluxius") == 1
    assert list(rig.update_backups.glob("pre-update-0.1.0-*"))


def test_only_the_last_two_update_backups_stay(tmp_path):
    rig = update_rig(tmp_path)
    for stamp in ("20260101T000001", "20260101T000002", "20260101T000003"):
        rig.env["CONFLUXIUS_STAMP"] = stamp
        assert rig.run("install.sh").returncode == 0
    names = sorted(p.name for p in rig.update_backups.glob("pre-update-*"))
    assert names == ["pre-update-0.1.0-20260101T000002", "pre-update-0.1.0-20260101T000003"]


def test_update_aborts_before_any_change_when_the_disk_is_too_full(tmp_path):
    rig = update_rig(tmp_path)
    rig.env["CONFLUXIUS_FREE_KB_OVERRIDE"] = "1"
    result = rig.run("install.sh")
    assert result.returncode == 1
    assert not (rig.prefix / "venv" / "pip.log").exists()
    assert " MB" in result.stderr
    assert not list(rig.update_backups.glob("pre-update-*"))


def old_dist(rig: Rig) -> Path:
    return (
        rig.prefix / "venv" / "lib" / "python3.11" / "site-packages" / "confluxius-0.1.0.dist-info"
    )


def test_a_failing_pip_after_the_stop_rolls_back_and_restarts(tmp_path):
    data = (tmp_path / "var" / "data.db").as_posix()
    rig = update_rig(tmp_path, pip=[f'echo changed > "{data}"', "echo PIP-BROKEN", "exit 1"])
    result = rig.run("install.sh")
    assert result.returncode == 1
    assert "zurückgenommen" in result.stdout + result.stderr
    assert (rig.var / "data.db").read_bytes() == b"before"
    assert old_dist(rig).is_dir()
    calls = (tmp_path / "systemctl.log").read_text(encoding="utf-8").splitlines()
    assert calls.count("stop confluxius") == 2 and calls.count("start confluxius") == 1
    assert list(rig.update_backups.glob("pre-update-0.1.0-*"))


def test_a_web_part_that_answered_before_and_not_after_rolls_back(tmp_path):
    rig = update_rig(tmp_path)
    counter = tmp_path / "probes"
    (rig.prefix / "venv" / "bin").mkdir(parents=True)
    # the probe of the old and the new program: the first call answers, every later one fails
    write_script(
        rig.prefix / "venv" / "bin" / "python",
        [
            "#!/bin/bash",
            f'n=$(cat "{counter.as_posix()}" 2>/dev/null || echo 0)',
            f'echo $((n + 1)) > "{counter.as_posix()}"',
            '[ "$n" = 0 ]',
        ],
    )
    rig.env["CONFLUXIUS_CHECK_WEB"] = "1"
    rig.env["CONFLUXIUS_WEB_SECONDS"] = "1"
    result = rig.run("install.sh")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "zurückgenommen" in result.stdout + result.stderr
    assert (rig.var / "data.db").read_bytes() == b"before"


def test_a_web_part_that_did_not_answer_before_only_warns(tmp_path):
    rig = update_rig(tmp_path)
    (rig.prefix / "venv" / "bin").mkdir(parents=True)
    write_script(rig.prefix / "venv" / "bin" / "python", ["#!/bin/bash", "exit 1"])
    rig.env["CONFLUXIUS_CHECK_WEB"] = "1"
    rig.env["CONFLUXIUS_WEB_SECONDS"] = "1"
    result = rig.run("install.sh")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Warnung" in result.stderr


def test_a_failing_backup_leaves_nothing_behind_and_starts_the_service(tmp_path):
    rig = update_rig(tmp_path)
    # tar that fails: the backup cannot be written. As a function of the shell, not as a file on
    # the PATH: Git's bash.exe on Windows puts its own tar in front of that.
    write_script(rig.bin / "broken-tar.sh", ["tar() { return 2; }"])
    rig.env["BASH_ENV"] = (rig.bin / "broken-tar.sh").as_posix()
    result = rig.run("install.sh")
    assert result.returncode == 1
    assert not list(rig.update_backups.glob("pre-update-*"))
    assert not (rig.prefix / "venv" / "pip.log").exists()
    calls = (tmp_path / "systemctl.log").read_text(encoding="utf-8").splitlines()
    assert calls.count("start confluxius") == 1


def test_an_unreadable_backup_does_not_stop_the_other_restores(tmp_path):
    # the failing pip also ruins the program archive, so the restore must carry on without it
    backups = (tmp_path / "update-backups").as_posix()
    data = (tmp_path / "var" / "data.db").as_posix()
    rig = update_rig(
        tmp_path,
        pip=[
            f'echo changed > "{data}"',
            f'echo junk > "{backups}"/pre-update-0.1.0-*/program.tar',
            "exit 1",
        ],
    )
    result = rig.run("install.sh")
    assert result.returncode == 1
    assert "nicht lesbar" in result.stderr and "nicht vollständig zurückgenommen" in result.stderr
    assert (rig.var / "data.db").read_bytes() == b"before"
    calls = (tmp_path / "systemctl.log").read_text(encoding="utf-8").splitlines()
    assert calls.count("start confluxius") == 1


def test_install_puts_the_update_command_in_the_bin_folder_and_uninstall_removes_it(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run("install.sh").returncode == 0
    assert rig.wrapper.is_file() and os.access(rig.wrapper, os.X_OK)
    text = rig.wrapper.read_text(encoding="utf-8")
    assert f'exec "{rig.prefix.as_posix()}/venv/bin/confluxius" update "$@"' in text
    assert "@PREFIX@" not in text
    assert rig.run("uninstall.sh").returncode == 0
    assert not rig.wrapper.exists()


def test_a_wrapper_that_cannot_be_copied_does_not_undo_the_update(tmp_path):
    rig = Rig(tmp_path)
    assert rig.run("install.sh").returncode == 0
    dist = (
        rig.prefix / "venv" / "lib" / "python3.11" / "site-packages" / "confluxius-0.1.0.dist-info"
    )
    dist.mkdir(parents=True)  # now it is an update, with a backup and the rollback armed
    rig.wrapper.unlink()
    rig.wrapper.parent.rmdir()
    rig.wrapper.parent.write_text("a file, not a folder", encoding="utf-8")
    (rig.var / "confluxius.db").write_bytes(b"data")
    result = rig.run("install.sh")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "confluxius-update" in result.stderr  # the warning
    assert (rig.var / "confluxius.db").read_bytes() == b"data"


def set_sudo(rig: Rig, present: bool) -> None:
    """Make `command -v sudo` succeed (a stand-in first in PATH) or fail (a PATH without any sudo)."""
    if present:
        write_script(rig.bin / "sudo", ["#!/bin/bash", "exit 0"])
        return
    clean = rig.root / "path-without-sudo"
    clean.mkdir()
    for folder in os.environ["PATH"].split(os.pathsep):
        if not Path(folder).is_dir():
            continue
        for entry in Path(folder).iterdir():
            link = clean / entry.name  # first in PATH wins; is_symlink also sees dangling links
            if entry.name != "sudo" and not link.is_symlink():
                link.symlink_to(entry)
    rig.env["PATH"] = f"{rig.bin.as_posix()}{os.pathsep}{clean.as_posix()}"


def follow_up_commands(tmp_path: Path, *, sudo: bool) -> str:
    """The commands the end of install.sh prints for the first user, with or without sudo."""
    rig = asking_rig(tmp_path)
    del rig.env["CONFLUXIUS_ASK"]  # no questions: the script prints the commands instead
    set_sudo(rig, sudo)
    result = rig.run("install.sh")
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_the_printed_commands_use_sudo_where_it_exists(tmp_path):
    out = follow_up_commands(tmp_path, sudo=True)
    assert "sudo -u confluxius CONFLUXIUS_CONFIG_DIR=" in out
    assert "sudo systemctl restart confluxius" in out
    assert "runuser" not in out


def test_the_printed_commands_work_as_root_without_sudo(tmp_path):
    out = follow_up_commands(tmp_path, sudo=False)
    assert "runuser -u confluxius -- env CONFLUXIUS_CONFIG_DIR=" in out
    assert "und starten dann neu: systemctl restart confluxius" in out
    assert "sudo" not in out


def test_the_fingerprint_command_follows_the_same_rule(tmp_path):
    rig = asking_rig(tmp_path)
    set_sudo(rig, False)
    result = rig.run("install.sh", answers=["", GOOD, GOOD])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "runuser -u confluxius -- env CONFLUXIUS_CONFIG_DIR=" in result.stdout
    assert "sudo" not in result.stdout


def test_the_hint_for_missing_rights_names_root_and_sudo(tmp_path):
    rig = Rig(tmp_path)
    del rig.env["CONFLUXIUS_SKIP_SERVICE"]
    result = rig.run("install.sh", "--check")
    if getattr(os, "geteuid", lambda: 1)() == 0:  # no geteuid on Windows
        pytest.skip("runs as root")
    assert result.returncode == 1
    assert "als root" in result.stderr and "sudo ./install.sh" in result.stderr


@pytest.mark.parametrize("sudo", [True, False])
def test_the_venv_hint_uses_sudo_only_where_it_exists(tmp_path, sudo):
    rig = Rig(tmp_path)
    set_sudo(rig, sudo)
    rig.env["FAKE_VENV_OK"] = "0"
    result = rig.run("install.sh", "--check")
    hint = [line for line in (result.stdout + result.stderr).splitlines() if "python3-venv" in line]
    assert hint and all(("sudo apt install" in line) is sudo for line in hint)

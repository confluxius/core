"""`confluxius update`: verification before installation, unsafe archives, the lock.

Download and install are stand-ins; the archives are made here. Nothing touches the network.
"""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from confluxius import updater
from confluxius.updater import (
    UpdateError,
    _check_content,
    check_url,
    default_lock_path,
    run_update,
    safe_extract,
    verify_sha256,
)

REPO = "confluxius/core"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"


def _add(tar, name, data=b"x", mode=0o644):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = mode
    tar.addfile(info, io.BytesIO(data))


def make_archive(path: Path, names=("confluxius-0.2.0/install.sh",)) -> Path:
    with tarfile.open(path, "w:gz") as tar:
        for name in names:
            _add(tar, name, b"#!/bin/bash\n", 0o755)
    return path


def make_special(path: Path, kind: str) -> Path:
    with tarfile.open(path, "w:gz") as tar:
        _add(tar, "pkg/install.sh")
        info = tarfile.TarInfo("pkg/evil")
        if kind == "symlink":
            info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
        elif kind == "hardlink":
            info.type, info.linkname = tarfile.LNKTYPE, "pkg/install.sh"
        else:
            info.type = tarfile.CHRTYPE
        tar.addfile(info)
    return path


def make_release_archive(path: Path, folder: str, wheel_version: str) -> Path:
    with tarfile.open(path, "w:gz") as tar:
        _add(tar, f"{folder}/install.sh", b"#!/bin/bash\n", 0o755)
        _add(tar, f"{folder}/confluxius-{wheel_version}-py3-none-any.whl", b"wheel")
    return path


class Release:
    """The stand-in for the network: the release JSON, the archive and the sums."""

    def __init__(self, tmp_path: Path, version="0.2.0", sums_ok=True, folder=None, wheel=None):
        self.version = version
        self.archive = make_release_archive(
            tmp_path / "release.tar.gz", folder or f"confluxius-{version}", wheel or version
        )
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        if not sums_ok:
            digest = "0" * 64
        self.name = f"confluxius-{version}-linux.tar.gz"
        self.sums = f"{digest}  {self.name}\n"
        base = f"https://github.com/{REPO}/releases/download/v{version}"
        self.json = {
            "tag_name": f"v{version}",
            "assets": [
                {"name": self.name, "browser_download_url": f"{base}/{self.name}"},
                {"name": "SHA256SUMS", "browser_download_url": f"{base}/SHA256SUMS"},
            ],
        }
        self.calls: list[str] = []

    def download(self, url: str, dest: Path) -> None:
        self.calls.append(url)
        if url.endswith("/releases/latest") or "/releases/tags/" in url:
            dest.write_text(json.dumps(self.json), encoding="utf-8")
        elif url.endswith("SHA256SUMS"):
            dest.write_text(self.sums, encoding="utf-8")
        else:
            dest.write_bytes(self.archive.read_bytes())


def test_verify_sha256_accepts_the_right_sum_and_refuses_a_wrong_one(tmp_path):
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(b"content")
    digest = hashlib.sha256(b"content").hexdigest()
    verify_sha256(archive, f"{digest}  a.tar.gz\n", "a.tar.gz")
    verify_sha256(archive, f"{digest.upper()} *a.tar.gz\n", "a.tar.gz")
    with pytest.raises(UpdateError) as caught:
        verify_sha256(archive, f"{'0' * 64}  a.tar.gz\n", "a.tar.gz")
    assert caught.value.code == "checksum_mismatch"


def test_a_name_missing_in_the_sums_file_is_refused(tmp_path):
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(b"content")
    digest = hashlib.sha256(b"content").hexdigest()
    for text in (f"{digest}  other.tar.gz\n", "", "garbage\n"):
        with pytest.raises(UpdateError) as caught:
            verify_sha256(archive, text, "a.tar.gz")
        assert caught.value.code == "checksum_missing"


@pytest.mark.parametrize(
    "names",
    [
        ("pkg/install.sh", "../escape.txt"),
        ("pkg/install.sh", "pkg/../../escape.txt"),
        ("pkg/install.sh", "/etc/escape.txt"),
        ("pkg/install.sh", "C:/escape.txt"),
        ("pkg/install.sh", "pkg\\..\\escape.txt"),
    ],
)
def test_safe_extract_refuses_parent_paths_absolute_paths_and_links(tmp_path, names):
    archive = make_archive(tmp_path / "bad.tar.gz", names)
    target = tmp_path / "out"
    target.mkdir()
    with pytest.raises(UpdateError) as caught:
        safe_extract(archive, target)
    assert caught.value.code == "archive_unsafe"
    assert not (tmp_path / "escape.txt").exists()


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "device"])
def test_safe_extract_refuses_links_and_devices(tmp_path, kind):
    archive = make_special(tmp_path / "bad.tar.gz", kind)
    target = tmp_path / "out"
    target.mkdir()
    with pytest.raises(UpdateError) as caught:
        safe_extract(archive, target)
    assert caught.value.code == "archive_unsafe"


def test_safe_extract_returns_the_folder_with_install_sh(tmp_path):
    archive = make_archive(tmp_path / "ok.tar.gz")
    target = tmp_path / "out"
    target.mkdir()
    folder = safe_extract(archive, target)
    assert folder == target / "confluxius-0.2.0"
    assert (folder / "install.sh").read_bytes() == b"#!/bin/bash\n"


def test_safe_extract_needs_an_install_sh(tmp_path):
    archive = make_archive(tmp_path / "no.tar.gz", ("pkg/readme.txt",))
    target = tmp_path / "out"
    target.mkdir()
    with pytest.raises(UpdateError) as caught:
        safe_extract(archive, target)
    assert caught.value.code == "archive_unsafe"


@pytest.mark.parametrize("limit", ["MAX_MEMBERS", "MAX_UNPACKED_BYTES"])
def test_safe_extract_refuses_an_archive_over_a_limit_and_unpacks_nothing(
    tmp_path, monkeypatch, limit
):
    archive = make_archive(tmp_path / "big.tar.gz", ("pkg/install.sh", "pkg/more.txt"))
    monkeypatch.setattr(updater, limit, 1)
    target = tmp_path / "out"
    target.mkdir()
    with pytest.raises(UpdateError) as caught:
        safe_extract(archive, target)
    assert caught.value.code == "archive_unsafe"
    assert list(target.iterdir()) == []


def test_safe_extract_refuses_a_file_that_is_no_archive(tmp_path):
    archive = tmp_path / "broken.tar.gz"
    archive.write_bytes(b"not a tar file")
    target = tmp_path / "out"
    target.mkdir()
    with pytest.raises(UpdateError) as caught:
        safe_extract(archive, target)
    assert caught.value.code == "archive_unsafe"


def test_the_refusal_of_an_older_version_names_the_folder_install_sh_saves_to():
    script = Path(__file__).parents[2] / "packaging" / "linux" / "install.sh"
    folder = re.search(
        r"^UPDATE_BACKUP=\$\{CONFLUXIUS_UPDATE_BACKUP:-([^}]+)\}$",
        script.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert folder is not None
    assert f"{folder.group(1)}." in str(UpdateError("older_than_installed"))


def _run(tmp_path, release, *, current="0.1.0", version=None, check_only=False, installs=None):
    installs = [] if installs is None else installs

    def run_install(folder: Path) -> int:
        assert (folder / "install.sh").is_file()
        installs.append(folder)
        return 0

    code = run_update(
        REPO,
        current,
        version,
        check_only,
        download=release.download,
        run_install=run_install,
        lock_path=tmp_path / "update.lock",
    )
    return code, installs


def test_run_update_downloads_verifies_then_runs_install_sh(tmp_path):
    release = Release(tmp_path)
    order: list[str] = []
    real = release.download

    def download(url, dest):
        order.append("download")
        real(url, dest)

    release.download = download  # type: ignore[method-assign]
    installs: list[Path] = []
    seen: list[list[str]] = []

    def run_install(folder):
        seen.append(list(order))
        installs.append(folder)
        return 0

    code = run_update(
        REPO, "0.1.0", None, False,
        download=release.download, run_install=run_install, lock_path=tmp_path / "update.lock",
    )  # fmt: skip
    assert code == 0
    assert len(installs) == 1
    assert order.count("download") == 3  # release JSON, archive, sums
    assert seen == [["download"] * 3]
    assert release.calls[0] == LATEST
    assert not installs[0].exists()  # the work folder is gone
    assert not (tmp_path / "update.lock").exists()


def test_run_update_stops_before_install_on_a_wrong_checksum(tmp_path):
    release = Release(tmp_path, sums_ok=False)
    installs: list[Path] = []
    with pytest.raises(UpdateError) as caught:
        _run(tmp_path, release, installs=installs)
    assert caught.value.code == "checksum_mismatch"
    assert installs == []
    assert not (tmp_path / "update.lock").exists()


def test_run_update_refuses_an_older_version_than_installed(tmp_path):
    release = Release(tmp_path, version="0.1.0")
    installs: list[Path] = []
    with pytest.raises(UpdateError) as caught:
        _run(tmp_path, release, current="0.2.0", installs=installs)
    assert caught.value.code == "older_than_installed"
    assert installs == []
    # also with --version
    with pytest.raises(UpdateError) as caught:
        _run(tmp_path, release, current="0.2.0", version="0.1.0", installs=installs)
    assert caught.value.code == "older_than_installed"
    assert release.calls[-1].endswith("/releases/tags/v0.1.0")


def test_an_equal_version_is_a_no_op(tmp_path, capsys):
    release = Release(tmp_path, version="0.2.0")
    code, installs = _run(tmp_path, release, current="0.2.0")
    assert code == 0 and installs == []
    assert "bereits die neueste Version" in capsys.readouterr().out
    assert len(release.calls) == 1  # only the release JSON


def test_run_update_with_check_only_changes_nothing_and_returns_10_when_newer(tmp_path):
    release = Release(tmp_path, version="0.2.0")
    code, installs = _run(tmp_path, release, current="0.1.0", check_only=True)
    assert code == 10 and installs == []
    assert len(release.calls) == 1
    code, _ = _run(tmp_path, release, current="0.2.0", check_only=True)
    assert code == 0


def test_the_lock_is_released_when_the_work_folder_cannot_be_made(tmp_path, monkeypatch):
    def broken(prefix):
        raise OSError("no space")

    monkeypatch.setattr(updater.tempfile, "mkdtemp", broken)
    release = Release(tmp_path)
    with pytest.raises(OSError):
        _run(tmp_path, release)
    assert not (tmp_path / "update.lock").exists()


def test_the_default_lock_is_in_run_or_the_temp_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(updater.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(updater.os, "access", lambda path, mode: False)
    assert default_lock_path() == tmp_path / "confluxius-update.lock"
    monkeypatch.setattr(updater.os, "access", lambda path, mode: True)
    expected = Path("/run") if Path("/run").is_dir() else tmp_path
    assert default_lock_path() == expected / "confluxius-update.lock"


def test_a_second_run_is_refused_while_the_lock_exists(tmp_path):
    release = Release(tmp_path)
    lock = tmp_path / "update.lock"
    lock.write_text("1", encoding="utf-8")
    with pytest.raises(UpdateError) as caught:
        _run(tmp_path, release)
    assert caught.value.code == "locked"
    assert release.calls == []
    assert lock.exists()  # somebody else's lock is not removed


def test_a_failing_install_returns_1_and_still_cleans_up(tmp_path):
    release = Release(tmp_path)
    work: list[Path] = []

    def run_install(folder):
        work.append(folder)
        return 3

    code = run_update(
        REPO, "0.1.0", None, False,
        download=release.download, run_install=run_install, lock_path=tmp_path / "update.lock",
    )  # fmt: skip
    assert code == 1
    assert not work[0].exists() and not (tmp_path / "update.lock").exists()


def test_a_release_without_the_archive_or_sums_is_no_release(tmp_path):
    release = Release(tmp_path)
    release.json["assets"] = release.json["assets"][:1]
    with pytest.raises(UpdateError) as caught:
        _run(tmp_path, release)
    assert caught.value.code == "no_release"


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/confluxius/core/releases/download/v1/a",
        "https://evil.example/a",
        "https://github.com.evil.example/a",
        "https://user@github.com/a",
        "https://github.com:8443/a",
        "file:///etc/passwd",
        "ftp://github.com/a",
    ],
)
def test_check_url_refuses_other_hosts_and_schemes(url):
    with pytest.raises(UpdateError) as caught:
        check_url(url)
    assert caught.value.code == "download_failed"


@pytest.mark.parametrize(
    "url",
    [
        "https://api.github.com/repos/confluxius/core/releases/latest",
        "https://github.com/confluxius/core/releases/download/v1/a",
        "https://objects.githubusercontent.com/x",
        "https://release-assets.githubusercontent.com/x",
    ],
)
def test_check_url_accepts_the_github_hosts(url):
    check_url(url)


def test_an_asset_url_of_another_host_in_the_release_is_refused(tmp_path):
    release = Release(tmp_path)
    release.json["assets"][0]["browser_download_url"] = "https://evil.example/a.tar.gz"
    with pytest.raises(UpdateError) as caught:
        _run(tmp_path, release)
    assert caught.value.code == "download_failed"
    assert len(release.calls) == 1


def test_a_version_or_repository_that_is_not_plain_is_refused(tmp_path):
    release = Release(tmp_path)
    with pytest.raises(UpdateError):
        _run(tmp_path, release, version="1.0/../../x")
    with pytest.raises(UpdateError):
        run_update(
            "a/b/../c", "0.1.0", None, False,
            download=release.download, run_install=lambda f: 0, lock_path=tmp_path / "l",
        )  # fmt: skip
    assert release.calls == []


def test_the_command_without_root_points_to_sudo(monkeypatch, capsys):
    from confluxius import updater

    monkeypatch.setattr(updater.os, "geteuid", lambda: 1000, raising=False)
    assert updater.update_command([], "0.1.0") == 1
    assert "sudo confluxius-update" in capsys.readouterr().err


def test_the_repository_is_the_option_or_the_default_never_the_configuration(monkeypatch, tmp_path):
    from confluxius import updater

    used: list[str] = []
    monkeypatch.setattr(
        updater, "run_update", lambda repository, *a, **k: used.append(repository) or 0
    )
    # a different repository in the active configuration is not even looked at
    monkeypatch.setenv("CONFLUXIUS_CONFIG_DIR", str(tmp_path))
    (tmp_path / "confluxius.yaml").write_text(
        "updates:\n  repository: evil/fork\n", encoding="utf-8"
    )
    assert updater.update_command(["--check"], "0.1.0") == 0
    assert updater.update_command(["--check", "--repository", "a/b"], "0.1.0") == 0
    assert used == ["confluxius/core", "a/b"]


def test_the_source_is_named_before_anything_is_downloaded(tmp_path, capsys):
    release = Release(tmp_path)
    seen: list[str] = []
    real = release.download

    def download(url, dest):
        seen.append(capsys.readouterr().out)
        real(url, dest)

    release.download = download  # type: ignore[method-assign]
    _run(tmp_path, release, check_only=True)
    assert "Quelle: github.com/confluxius/core" in seen[0]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"folder": "confluxius-0.1.0"},  # the content of another version
        {"folder": "other"},
        {"wheel": "0.1.0"},  # right folder, wheel of another version
    ],
)
def test_a_mislabelled_archive_is_refused_before_install(tmp_path, kwargs):
    release = Release(tmp_path, version="0.3.0", **kwargs)
    installs: list[Path] = []
    with pytest.raises(UpdateError) as caught:
        _run(tmp_path, release, current="0.2.0", installs=installs)
    assert caught.value.code == "archive_mismatch"
    assert installs == []


class FakeResponse:
    def __init__(self, body=b"data", status=200, url="https://github.com/x", length=None):
        self._body, self.status, self._url = body, status, url
        self.headers = {} if length is None else {"Content-Length": str(length)}

    def geturl(self):
        return self._url

    def read(self, n):
        chunk, self._body = self._body[:n], self._body[n:]
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.requests = response, error, []

    def open(self, request, timeout):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return self.response


def _opener(monkeypatch, **kwargs):
    from confluxius import updater

    fake = FakeOpener(**kwargs)
    monkeypatch.setattr(updater.urllib.request, "build_opener", lambda *handlers: fake)
    return fake


def test_download_file_asks_the_api_for_json_and_the_assets_for_binary(monkeypatch, tmp_path):
    from confluxius import __version__
    from confluxius.updater import download_file

    fake = _opener(monkeypatch, response=FakeResponse())
    download_file(LATEST, tmp_path / "a")
    download_file("https://github.com/confluxius/core/releases/download/v1/a", tmp_path / "b")
    first, second = fake.requests
    assert first.get_header("Accept") == "application/vnd.github+json"
    assert second.get_header("Accept") == "application/octet-stream"
    assert first.get_header("User-agent") == f"confluxius/{__version__}"
    assert (tmp_path / "a").read_bytes() == b"data"  # the second answer is used up


def test_download_file_refuses_a_bad_url_without_asking(monkeypatch, tmp_path):
    from confluxius.updater import download_file

    fake = _opener(monkeypatch, response=FakeResponse())
    with pytest.raises(UpdateError) as caught:
        download_file("http://github.com/x", tmp_path / "a")
    assert caught.value.code == "download_failed" and fake.requests == []


def test_download_file_refuses_an_answer_from_another_host(monkeypatch, tmp_path):
    from confluxius.updater import download_file

    _opener(monkeypatch, response=FakeResponse(url="https://evil.example/x"))
    with pytest.raises(UpdateError) as caught:
        download_file(LATEST, tmp_path / "a")
    assert caught.value.code == "download_failed"


def test_download_file_caps_the_size(monkeypatch, tmp_path):
    from confluxius import updater

    monkeypatch.setattr(updater, "MAX_DOWNLOAD_BYTES", 10)
    _opener(monkeypatch, response=FakeResponse(body=b"x" * 100))
    with pytest.raises(UpdateError) as caught:
        updater.download_file(LATEST, tmp_path / "a")
    assert caught.value.code == "download_failed"
    _opener(monkeypatch, response=FakeResponse(body=b"x", length=100))
    with pytest.raises(UpdateError):
        updater.download_file(LATEST, tmp_path / "a")


def test_download_file_maps_statuses(monkeypatch, tmp_path):
    import urllib.error

    from confluxius.updater import download_file

    def error(code):
        return urllib.error.HTTPError(LATEST, code, "x", {}, None)  # type: ignore[arg-type]

    _opener(monkeypatch, error=error(404))
    with pytest.raises(UpdateError) as caught:
        download_file(LATEST, tmp_path / "a")
    assert caught.value.code == "no_release"
    _opener(monkeypatch, error=error(415))
    with pytest.raises(UpdateError) as caught:
        download_file(LATEST, tmp_path / "a")
    assert caught.value.code == "download_failed"
    _opener(monkeypatch, error=TimeoutError())
    with pytest.raises(UpdateError) as caught:
        download_file(LATEST, tmp_path / "a")
    assert caught.value.code == "download_failed"
    _opener(monkeypatch, response=FakeResponse(status=204))
    with pytest.raises(UpdateError) as caught:
        download_file(LATEST, tmp_path / "a")
    assert caught.value.code == "download_failed"


@pytest.mark.parametrize(
    ("target", "refused"),
    [
        ("https://objects.githubusercontent.com/x", False),
        ("https://release-assets.githubusercontent.com/x", False),
        ("https://evil.example/x", True),
        ("http://objects.githubusercontent.com/x", True),
    ],
)
def test_a_redirect_goes_only_to_allowed_https_hosts(target, refused):
    import urllib.request

    from confluxius.updater import _CheckedRedirect

    handler = _CheckedRedirect()
    request = urllib.request.Request("https://github.com/a")

    def follow():
        return handler.redirect_request(request, None, 302, "Found", {}, target)

    if refused:
        with pytest.raises(UpdateError) as caught:
            follow()
        assert caught.value.code == "download_failed"
    else:
        assert follow() is not None


def test_the_archive_of_the_release_tool_passes_the_updater_checks(tmp_path):
    """Pins the contract between tools/build_release and confluxius.updater."""
    from tools.build_release import build_linux, read_version, write_checksums

    root = Path(__file__).resolve().parents[2]
    version = read_version()
    wheel = tmp_path / f"confluxius-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as fake:
        fake.writestr("confluxius/__init__.py", "x")
    out = tmp_path / "out"
    archive = build_linux(root, out, wheel)
    sums = write_checksums(out, [archive])
    verify_sha256(archive, sums.read_text(encoding="utf-8"), archive.name)
    unpacked = tmp_path / "unpacked"
    unpacked.mkdir()
    folder = safe_extract(archive, unpacked)
    _check_content(unpacked, folder, version)
    assert folder.name == f"confluxius-{version}" and (folder / "install.sh").is_file()


# the update command in its own process, with a pipe as output like under `| tee` or in a log
PIPED_UPDATE = """
import os, subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_updater import Release
from confluxius import updater

work = Path(sys.argv[2])
os.geteuid = lambda: 0
def nothing_there(url, dest):
    raise updater.UpdateError("no_release")


updater.download_file = nothing_there if "--check" in sys.argv else Release(work).download
updater.default_lock_path = lambda: work / "lock"
updater.run_install_sh = lambda folder: subprocess.run(
    [sys.executable, "-c", "print('INSTALLER')"], check=False
).returncode
sys.exit(updater.update_command(sys.argv[3:], "0.1.0"))
"""


def piped_update(tmp_path: Path, *arguments: str) -> list[str]:
    env = {name: value for name, value in os.environ.items() if name != "PYTHONUNBUFFERED"}
    env["PYTHONIOENCODING"] = "utf-8"
    done = subprocess.run(
        [sys.executable, "-c", PIPED_UPDATE, str(Path(__file__).parent), str(tmp_path), *arguments],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        check=False,
    )
    return done.stdout.decode("utf-8").splitlines()


def test_in_a_log_the_messages_stand_around_those_of_the_installer(tmp_path):
    lines = piped_update(tmp_path)
    at = lines.index("INSTALLER")
    assert lines[at - 1] == "Starte die Installation ...", lines
    assert lines[at + 1] == "Version 0.2.0 ist installiert.", lines


def test_in_a_log_an_error_follows_what_was_said_before_it(tmp_path):
    lines = piped_update(tmp_path, "--check")
    assert lines[0] == "Quelle: github.com/confluxius/core", lines
    assert lines[1].startswith("Fehler:"), lines


def test_a_temporary_folder_under_another_name_is_still_the_same(tmp_path, monkeypatch):
    # TMPDIR behind a link, or a short Windows name: unpacking resolves the path, mkdtemp not
    (tmp_path / "real").mkdir()
    (tmp_path / "other").mkdir()
    named = tmp_path / "other" / ".." / "real"
    monkeypatch.setattr(updater.tempfile, "mkdtemp", lambda **_: str(named))
    installed = []
    code = updater.run_update(
        REPO,
        "0.1.0",
        None,
        False,
        download=Release(tmp_path).download,
        run_install=lambda folder: installed.append(folder.name) or 0,
        lock_path=tmp_path / "lock",
    )
    assert (code, installed) == (0, ["confluxius-0.2.0"])

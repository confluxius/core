"""The release tool: the wheel carries the web UI and every plugin file, and nothing it should not."""

import hashlib
import re
import tarfile
import zipfile
from pathlib import Path, PureWindowsPath

import pytest

import confluxius
from tools import build_release
from tools.build_release import (
    REQUIRED,
    ReleaseError,
    build_linux,
    build_wheel,
    build_windows,
    check_wheel,
    read_version,
    write_checksums,
)

ROOT = Path(__file__).resolve().parents[2]


def make_wheel(path: Path, names: list[str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name in names:
            archive.writestr(name, "x")
    return path


def complete_names() -> list[str]:
    """What a good wheel holds: the required files, every plugin manifest, a UI asset."""
    manifests = [
        path.relative_to(ROOT / "src").as_posix()
        for path in (ROOT / "src" / "confluxius" / "integrations").glob("*/manifest.yaml")
    ]
    return list(dict.fromkeys([*REQUIRED, *manifests, "confluxius/web/ui_dist/assets/index-x.js"]))


def test_read_version_matches_the_package():
    assert read_version() == confluxius.__version__


def test_check_wheel_accepts_a_complete_wheel(tmp_path):
    check_wheel(make_wheel(tmp_path / "ok.whl", complete_names()))


def test_check_wheel_names_every_missing_file(tmp_path):
    names = [name for name in complete_names() if not name.endswith("ui_dist/index.html")]
    with pytest.raises(ReleaseError) as caught:
        check_wheel(make_wheel(tmp_path / "bad.whl", names))
    assert "confluxius/web/ui_dist/index.html" in str(caught.value)


def test_check_wheel_needs_every_plugin_manifest_of_the_source(tmp_path):
    names = [name for name in complete_names() if "integrations/shelly/manifest.yaml" not in name]
    with pytest.raises(ReleaseError) as caught:
        check_wheel(make_wheel(tmp_path / "bad.whl", names))
    assert "confluxius/integrations/shelly/manifest.yaml" in str(caught.value)


def test_check_wheel_needs_the_assets_of_the_ui(tmp_path):
    names = [name for name in complete_names() if "ui_dist/assets/" not in name]
    with pytest.raises(ReleaseError) as caught:
        check_wheel(make_wheel(tmp_path / "bad.whl", names))
    assert "ui_dist/assets" in str(caught.value)


def test_fetch_dependencies_hands_pip_an_absolute_wheel_path(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(build_release, "_run", lambda command, cwd: seen.append(list(command)))
    (tmp_path / "dist").mkdir()
    monkeypatch.chdir(tmp_path)
    build_release.fetch_dependencies(Path("dist") / "confluxius-0-py3-none-any.whl", tmp_path)
    assert Path(seen[0][-1]).is_absolute()


def test_fetch_dependencies_pins_the_versions(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(build_release, "_run", lambda command, cwd: seen.append(list(command)))
    build_release.fetch_dependencies(tmp_path / "confluxius-0-py3-none-any.whl", tmp_path)
    command = seen[0]
    assert Path(command[command.index("--constraint") + 1]) == build_release.WINDOWS_CONSTRAINTS


def test_every_dependency_of_the_program_has_a_pin_for_windows():
    import tomllib

    names = {
        re.split(r"[<>=!~\[ ]", item, maxsplit=1)[0].lower().replace("_", "-")
        for item in tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
            "dependencies"
        ]
    }
    lines = build_release.WINDOWS_CONSTRAINTS.read_text(encoding="utf-8").splitlines()
    pinned = {line.split("==")[0].lower().replace("_", "-") for line in lines if "==" in line}
    assert names <= pinned, names - pinned


def test_every_dependency_of_the_program_has_a_pin_for_linux():
    import tomllib

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    names = {
        re.split(r"[<>=!~\[ ]", item, maxsplit=1)[0].lower().replace("_", "-")
        for item in project["dependencies"]
    }
    lines = (ROOT / "packaging/linux/constraints.txt").read_text(encoding="utf-8").splitlines()
    wanted = [line for line in lines if line and not line.startswith("#")]
    assert all(re.fullmatch(r"[a-z0-9_-]+==[0-9][0-9.]*", line) for line in wanted), wanted
    pinned = {line.split("==")[0].replace("_", "-") for line in wanted}
    assert names <= pinned, names - pinned


def test_check_wheel_rejects_plugin_tests(tmp_path):
    names = [*complete_names(), "confluxius/integrations/meter/tests/test_x.py"]
    with pytest.raises(ReleaseError) as caught:
        check_wheel(make_wheel(tmp_path / "tests.whl", names))
    assert "meter/tests/test_x.py" in str(caught.value)


@pytest.mark.skipif(
    not (ROOT / "src/confluxius/web/ui_dist/index.html").exists(), reason="the UI is not built"
)
def test_the_real_wheel_contains_the_ui(tmp_path):
    wheel = build_wheel(ROOT, tmp_path)
    assert wheel.name.startswith(f"confluxius-{confluxius.__version__}-")
    check_wheel(wheel)


def test_the_linux_archive_holds_the_wheel_scripts_and_unit(tmp_path):
    wheel = make_wheel(tmp_path / f"confluxius-{read_version()}-py3-none-any.whl", complete_names())
    archive = build_linux(ROOT, tmp_path / "out", wheel)
    folder = f"confluxius-{read_version()}"
    assert archive.name == f"{folder}-linux.tar.gz"
    with tarfile.open(archive) as tar:
        members = {m.name: m for m in tar.getmembers() if m.isfile()}
    assert set(members) == {
        f"{folder}/{name}"
        for name in (
            wheel.name,
            "install.sh",
            "uninstall.sh",
            "confluxius-update",
            "constraints.txt",
            "confluxius.service",
            "LIESMICH.txt",
            "INSTALLATION.md",
            "LICENSE",
            "COPYING",
        )
    }
    assert members[f"{folder}/install.sh"].mode & 0o111
    assert members[f"{folder}/uninstall.sh"].mode & 0o111
    assert members[f"{folder}/confluxius-update"].mode & 0o111


def fake_embed(path: Path) -> str:
    """A stand-in for the embeddable Python: returns its checksum."""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("python.exe", "exe")
        archive.writestr("python313._pth", "python313.zip\n.\n\n#import site\n")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def windows_rig(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(build_release, "EMBED_SHA256", fake_embed(cache / build_release.EMBED_NAME))

    def fake_fetch(wheel, target):
        (target / "confluxius").mkdir(parents=True)
        (target / "confluxius" / "__init__.py").write_text("", encoding="utf-8")

    monkeypatch.setattr(build_release, "fetch_dependencies", fake_fetch)
    wheel = make_wheel(tmp_path / f"confluxius-{read_version()}-py3-none-any.whl", complete_names())
    return wheel, cache


def test_build_windows_lays_out_the_zip(tmp_path, monkeypatch):
    wheel, cache = windows_rig(tmp_path, monkeypatch)
    archive = build_windows(ROOT, tmp_path / "out", wheel, cache)
    folder = f"confluxius-{read_version()}"
    assert archive.name == f"{folder}-windows.zip"
    with zipfile.ZipFile(archive) as zipped:
        names = set(zipped.namelist())
        pth = zipped.read(f"{folder}/python/python313._pth").decode()
    assert {
        f"{folder}/start.bat",
        f"{folder}/LIESMICH.txt",
        f"{folder}/INSTALLATION.md",
        f"{folder}/LICENSE",
        f"{folder}/COPYING",
        f"{folder}/python/python.exe",
        f"{folder}/python/Lib/site-packages/confluxius/__init__.py",
    } <= names
    assert str(PureWindowsPath("Lib", "site-packages")) in pth.splitlines()


def test_a_wrong_checksum_is_rejected(tmp_path, monkeypatch):
    wheel, cache = windows_rig(tmp_path, monkeypatch)
    monkeypatch.setattr(build_release, "EMBED_SHA256", "0" * 64)
    with pytest.raises(ReleaseError, match="checksum"):
        build_windows(ROOT, tmp_path / "out", wheel, cache)


def test_start_bat_quotes_its_paths_and_has_crlf():
    data = (ROOT / "packaging" / "windows" / "start.bat").read_bytes()
    crlf = bytes([13, 10])
    assert crlf in data and b"\n" not in data.replace(crlf, b"")
    lines = [line for line in data.decode("utf-8").splitlines() if "%~dp0" in line]
    assert lines
    for line in lines:
        assert re.search(r'"[^"]*%~dp0[^"]*"', line), line


def test_main_builds_the_ui_unless_told_otherwise(tmp_path, monkeypatch):
    calls = []
    wheel = make_wheel(tmp_path / "confluxius-0-py3-none-any.whl", complete_names())
    monkeypatch.setattr(build_release, "build_ui", lambda root: calls.append("ui"))
    monkeypatch.setattr(build_release, "build_wheel", lambda root, out: wheel)
    assert build_release.main(["--only", "wheel", "--out", str(tmp_path)]) == 0
    assert calls == ["ui"]
    assert build_release.main(["--only", "wheel", "--out", str(tmp_path), "--skip-ui"]) == 0
    assert calls == ["ui"]


def test_main_reports_a_bad_wheel_and_fails(tmp_path, monkeypatch, capsys):
    wheel = make_wheel(tmp_path / "confluxius-0-py3-none-any.whl", ["confluxius/__init__.py"])
    monkeypatch.setattr(build_release, "build_wheel", lambda root, out: wheel)
    assert build_release.main(["--only", "wheel", "--out", str(tmp_path), "--skip-ui"]) == 1
    assert "ui_dist/index.html" in capsys.readouterr().err


def test_write_checksums_matches_sha256sum_format(tmp_path):
    first = tmp_path / "a-linux.tar.gz"
    second = tmp_path / "a-windows.zip"
    first.write_bytes(b"linux")
    second.write_bytes(b"windows")
    sums = write_checksums(tmp_path, [first, second])
    assert sums == tmp_path / "SHA256SUMS"
    lines = sums.read_text(encoding="utf-8").splitlines()
    assert lines == [
        f"{hashlib.sha256(b'linux').hexdigest()}  a-linux.tar.gz",
        f"{hashlib.sha256(b'windows').hexdigest()}  a-windows.zip",
    ]
    assert chr(13).encode() not in sums.read_bytes()


def test_main_writes_checksums_for_the_archives(tmp_path, monkeypatch):
    wheel = make_wheel(tmp_path / "confluxius-0-py3-none-any.whl", complete_names())
    linux = tmp_path / "confluxius-0-linux.tar.gz"
    windows = tmp_path / "confluxius-0-windows.zip"
    linux.write_bytes(b"l")
    windows.write_bytes(b"w")
    monkeypatch.setattr(build_release, "build_wheel", lambda root, out: wheel)
    monkeypatch.setattr(build_release, "build_linux", lambda root, out, w: linux)
    monkeypatch.setattr(build_release, "build_windows", lambda root, out, w, cache: windows)
    assert build_release.main(["--out", str(tmp_path), "--skip-ui"]) == 0
    text = (tmp_path / "SHA256SUMS").read_text(encoding="utf-8")
    assert "confluxius-0-linux.tar.gz" in text
    assert "confluxius-0-windows.zip" in text
    assert ".whl" not in text

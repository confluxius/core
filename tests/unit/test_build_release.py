"""The release tool: the wheel carries the web UI and every plugin file, and nothing it should not."""

import hashlib
import re
import tarfile
import zipfile
from pathlib import Path

import pytest

import confluxius
from tools import build_release
from tools.build_release import (
    REQUIRED,
    ReleaseError,
    build_linux,
    build_wheel,
    check_wheel,
    read_version,
    write_checksums,
)
from tools.pin_hashes import read_pins, usable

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


def test_every_pinned_version_has_its_hashes():
    # after a change of constraints.txt: python tools/pin_hashes.py
    folder = ROOT / "packaging/linux"
    pins = read_pins((folder / "constraints.txt").read_text(encoding="utf-8"))
    text = (folder / "requirements.txt").read_text(encoding="utf-8")
    entries = re.sub(r"^#.*\n", "", text, flags=re.MULTILINE).replace("\\\n", "").splitlines()
    assert read_pins("\n".join(entry.split()[0] for entry in entries)) == pins
    for entry in entries:
        assert re.fullmatch(r"\S+==\S+(\s+--hash=sha256:[0-9a-f]{64})+", entry), entry


@pytest.mark.parametrize(
    ("filename", "wanted"),
    [
        ("click-8.5.1-py3-none-any.whl", True),
        ("cffi-2.1.1-cp313-cp313-linux_armv7l.whl", True),
        ("psutil-6.0.0-cp36-abi3-manylinux_2_17_aarch64.manylinux2014_aarch64.whl", True),
        ("cffi-2.1.1-cp310-cp310-manylinux_2_17_x86_64.whl", False),  # Python too old
        ("cffi-2.1.1-cp313-cp313-musllinux_1_2_x86_64.whl", False),
        ("cffi-2.1.1-cp313-cp313-win_amd64.whl", False),
        ("cffi-2.1.1-cp313-cp313-macosx_11_0_arm64.whl", False),
    ],
)
def test_only_files_for_a_linux_installation_get_a_hash(filename, wanted):
    assert usable(filename) is wanted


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
            "requirements.txt",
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
    first.write_bytes(b"linux")
    sums = write_checksums(tmp_path, [first])
    assert sums == tmp_path / "SHA256SUMS"
    lines = sums.read_text(encoding="utf-8").splitlines()
    assert lines == [f"{hashlib.sha256(b'linux').hexdigest()}  a-linux.tar.gz"]
    assert chr(13).encode() not in sums.read_bytes()


def test_main_writes_checksums_for_the_archives(tmp_path, monkeypatch):
    wheel = make_wheel(tmp_path / "confluxius-0-py3-none-any.whl", complete_names())
    linux = tmp_path / "confluxius-0-linux.tar.gz"
    linux.write_bytes(b"l")
    monkeypatch.setattr(build_release, "build_wheel", lambda root, out: wheel)
    monkeypatch.setattr(build_release, "build_linux", lambda root, out, w: linux)
    assert build_release.main(["--out", str(tmp_path), "--skip-ui"]) == 0
    text = (tmp_path / "SHA256SUMS").read_text(encoding="utf-8")
    assert text.splitlines() == [f"{hashlib.sha256(b'l').hexdigest()}  confluxius-0-linux.tar.gz"]


def test_there_is_no_windows_build_any_more(capsys):
    assert not hasattr(build_release, "build_windows")
    with pytest.raises(SystemExit) as stopped:
        build_release.main(["--only", "windows"])
    assert stopped.value.code == 2
    assert "invalid choice: 'windows'" in capsys.readouterr().err

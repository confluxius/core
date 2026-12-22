"""Build the release archives of confluxius.

Usage: python tools/build_release.py [--out DIR] [--only wheel|linux] [--skip-ui]

Builds the web UI (needs Node, only here), a wheel that carries it, checks the wheel and packs
the Linux archive and lists its SHA256 in SHA256SUMS.
Nothing of this runs on the target device.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# files a release cannot do without: the UI, the texts and the manifests of the new plugins
REQUIRED = (
    "confluxius/web/ui_dist/index.html",
    "confluxius/web/ui_dist/hilfe/de/index.json",
    "confluxius/i18n/locales/de.json",
    "confluxius/integrations/meter/manifest.yaml",
    "confluxius/integrations/tasmota/manifest.yaml",
)


class ReleaseError(Exception):
    """A release cannot be built or does not hold what it must."""


def read_version(root: Path = ROOT) -> str:
    text = (root / "src" / "confluxius" / "__init__.py").read_text(encoding="utf-8")
    found = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if found is None:
        raise ReleaseError("no __version__ in src/confluxius/__init__.py")
    return found.group(1)


def _run(command: Sequence[str], cwd: Path) -> None:
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise ReleaseError(f"{' '.join(command)} failed:\n{result.stdout}{result.stderr}")


def build_ui(root: Path = ROOT) -> None:
    _run(["npm", "--prefix", "ui", "run", "build"], root)


def build_wheel(root: Path, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(root / "build", ignore_errors=True)  # a stale build folder leaks into the wheel
    for old in out_dir.glob("confluxius-*.whl"):
        old.unlink()  # so that the one wheel found afterwards is the one just built
    _run(
        [sys.executable, "-m", "pip", "wheel", ".", "--no-deps", "-w", str(out_dir)],
        root,
    )
    wheels = list(out_dir.glob("confluxius-*.whl"))
    if len(wheels) != 1:
        raise ReleaseError(f"expected one wheel in {out_dir}, found {len(wheels)}")
    return wheels[0]


def check_wheel(wheel: Path, root: Path = ROOT) -> None:
    """The wheel holds the UI with its assets and the manifest of every plugin of the source."""
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    manifests = (root / "src" / "confluxius" / "integrations").glob("*/manifest.yaml")
    required = [*REQUIRED, *(m.relative_to(root / "src").as_posix() for m in manifests)]
    problems = [f"missing: {name}" for name in sorted(set(required)) if name not in names]
    if not any(n.startswith("confluxius/web/ui_dist/assets/") for n in names):
        problems.append("missing: confluxius/web/ui_dist/assets/ (the UI has no assets)")
    problems += [
        f"must not be shipped: {name}"
        for name in sorted(names)
        if name.startswith("confluxius/integrations/") and "/tests/" in name
    ]
    if problems:
        raise ReleaseError("\n".join([f"{wheel.name} is not a release:", *problems]))


def build_linux(root: Path, out_dir: Path, wheel: Path) -> Path:
    """The Linux archive: the wheel, the install and uninstall scripts and the unit."""
    folder = f"confluxius-{read_version(root)}"
    out_dir.mkdir(parents=True, exist_ok=True)
    archive = out_dir / f"{folder}-linux.tar.gz"
    packaging = root / "packaging"
    files = {
        wheel.name: (wheel, 0o644),
        "install.sh": (packaging / "linux" / "install.sh", 0o755),
        "uninstall.sh": (packaging / "linux" / "uninstall.sh", 0o755),
        "confluxius-update": (packaging / "linux" / "confluxius-update", 0o755),
        "requirements.txt": (packaging / "linux" / "requirements.txt", 0o644),
        "confluxius.service": (packaging / "systemd" / "confluxius.service", 0o644),
        "LIESMICH.txt": (packaging / "linux" / "LIESMICH.txt", 0o644),
        "INSTALLATION.md": (root / "docs" / "admin" / "installation.md", 0o644),
        "LICENSE": (root / "LICENSE", 0o644),
        "COPYING": (root / "COPYING", 0o644),
    }
    with tarfile.open(archive, "w:gz") as tar:
        for name, (source, mode) in files.items():
            info = tar.gettarinfo(str(source), arcname=f"{folder}/{name}")
            info.mode = mode
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            with source.open("rb") as handle:
                tar.addfile(info, handle)
    return archive


def write_checksums(out_dir: Path, archives: Sequence[Path]) -> Path:
    """`SHA256SUMS` next to the archives, in the format of `sha256sum` (hash, two spaces, name)."""
    lines = [
        f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n"
        for archive in archives
    ]
    path = out_dir / "SHA256SUMS"
    path.write_text("".join(lines), encoding="utf-8", newline="")
    return path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the release archives of confluxius.")
    parser.add_argument("--out", type=Path, default=Path("dist"))
    parser.add_argument("--only", choices=("wheel", "linux"))
    parser.add_argument("--skip-ui", action="store_true", help="use the UI that is already built")
    args = parser.parse_args(argv)
    try:
        if not args.skip_ui:
            build_ui(ROOT)
        wheel = build_wheel(ROOT, args.out)
        check_wheel(wheel)
        print(wheel)
        archives = []
        if args.only in (None, "linux"):
            archives.append(build_linux(ROOT, args.out, wheel))
            print(archives[-1])
        if archives:
            print(write_checksums(args.out, archives))
    except ReleaseError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

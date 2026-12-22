"""Writes packaging/linux/requirements.txt: the versions of constraints.txt with the SHA-256 of
every file an installation may take, from PyPI and, for 32-bit ARM, piwheels.org.

usage: python tools/pin_hashes.py   (needs the internet; run it after a change of constraints.txt)

install.sh and the Docker image install with `pip --require-hashes`, so a file that was swapped
on an index is refused. Files for other systems and older Pythons are left out. The source
archive of a package with compiled code stays in: a Python without a ready wheel builds it."""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1] / "packaging" / "linux"
HEADER = """\
# Written by tools/pin_hashes.py from constraints.txt, do not edit by hand.
# install.sh and the Docker image install exactly these files (pip --require-hashes).
"""
PIN = re.compile(r"([A-Za-z0-9_-]+)==([0-9][0-9.]*)")
PIWHEEL = re.compile(r'href="[^"]*?([^"/#]+\.whl)#sha256=([0-9a-f]{64})"')
OLD_PYTHON = re.compile(r"-cp3(?:[0-9]|10)-(?!abi3)")
LINUX = re.compile(r"-(?:manylinux|linux_)[^-]*(?:x86_64|i686|aarch64|armv7l|armv6l)[^-]*\.whl$")


def read_pins(text: str) -> list[tuple[str, str]]:
    return PIN.findall("\n".join(x for x in text.splitlines() if not x.startswith("#")))


def usable(filename: str) -> bool:
    """Whether a Linux installation with Python 3.11 or newer may take this wheel."""
    if filename.endswith("-none-any.whl"):
        return True
    return LINUX.search(filename) is not None and OLD_PYTHON.search(filename) is None


def fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "confluxius-pin-hashes"})
    with urllib.request.urlopen(request, timeout=60) as reply:
        return reply.read().decode("utf-8")


def hashes_of(pin: tuple[str, str]) -> set[str]:
    name, version = pin
    files = json.loads(fetch(f"https://pypi.org/pypi/{name}/{version}/json"))["urls"]
    found = {f["digests"]["sha256"] for f in files if usable(f["filename"])}
    if any(f["filename"].endswith("-none-any.whl") for f in files):
        return found
    found |= {f["digests"]["sha256"] for f in files if f["packagetype"] == "sdist"}
    page = fetch(f"https://www.piwheels.org/simple/{name.lower().replace('_', '-')}/")
    found |= {
        digest
        for filename, digest in PIWHEEL.findall(page)
        if filename.split("-")[1] == version and usable(filename)
    }
    return found


def render(pins: list[tuple[str, str]], hashes: list[set[str]]) -> str:
    blocks = [
        " \\\n".join([f"{name}=={version}", *(f"    --hash=sha256:{h}" for h in sorted(found))])
        for (name, version), found in zip(pins, hashes, strict=True)
    ]
    return HEADER + "\n".join(blocks) + "\n"


def main() -> int:
    pins = read_pins((FOLDER / "constraints.txt").read_text(encoding="utf-8"))
    with ThreadPoolExecutor(8) as pool:
        hashes = list(pool.map(hashes_of, pins))
    missing = [name for (name, _), found in zip(pins, hashes, strict=True) if not found]
    if missing:
        print(f"no usable file for: {', '.join(missing)}", file=sys.stderr)
        return 1
    (FOLDER / "requirements.txt").write_text(render(pins, hashes), encoding="utf-8", newline="\n")
    print(f"{len(pins)} packages, {sum(map(len, hashes))} hashes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

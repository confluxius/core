"""Platform tag of the running interpreter, matched against the platforms of a manifest."""

from __future__ import annotations

import platform
import struct
import sys

_X86 = {"x86_64", "amd64", "i386", "i686", "x86"}
_ARM = {"aarch64", "arm64", "armv8l", "armv7l"}


def platform_tag(
    *,
    os_name: str | None = None,
    machine: str | None = None,
    pointer_bits: int | None = None,
) -> str:
    """Tag such as "linux-armv7"; the interpreter pointer width decides, not the kernel."""
    os_name = sys.platform if os_name is None else os_name
    machine = (platform.machine() if machine is None else machine).lower()
    bits = struct.calcsize("P") * 8 if pointer_bits is None else pointer_bits
    if os_name.startswith("linux"):
        system = "linux"
    elif os_name == "win32":
        system = "windows"
    else:
        system = os_name
    if machine in _X86:
        return f"{system}-{'x86_64' if bits == 64 else 'x86'}"
    if machine in _ARM:
        return f"{system}-{'aarch64' if bits == 64 else 'armv7'}"
    return f"{system}-{machine}"

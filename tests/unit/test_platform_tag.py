import pytest

from confluxius.plugin_api.manifest import PLATFORMS
from confluxius.plugins.platform_tag import platform_tag


@pytest.mark.parametrize(
    ("os_name", "machine", "bits", "expected"),
    [
        ("win32", "AMD64", 64, "windows-x86_64"),
        ("win32", "AMD64", 32, "windows-x86"),  # 32-bit Python on 64-bit Windows
        ("win32", "x86", 32, "windows-x86"),
        ("linux", "x86_64", 64, "linux-x86_64"),
        ("linux", "aarch64", 64, "linux-aarch64"),
        ("linux", "aarch64", 32, "linux-armv7"),  # 32-bit userland on 64-bit Pi kernel
        ("linux", "armv7l", 32, "linux-armv7"),
        ("linux", "riscv64", 64, "linux-riscv64"),
    ],
)
def test_platform_tag_uses_interpreter_width(os_name, machine, bits, expected):
    assert platform_tag(os_name=os_name, machine=machine, pointer_bits=bits) == expected


def test_platform_tag_of_this_interpreter_is_known():
    assert platform_tag() in PLATFORMS

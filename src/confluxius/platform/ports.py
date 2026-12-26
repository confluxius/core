"""List the serial ports of the machine with a stable name, the adapter identity and whether
the port is in use. Protocol-free, and strictly passive: nothing is ever written to a port and
no port is configured; a port in use is found in /proc, never by opening it."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

_USB_LEVELS = 4  # how far above the tty device the USB device with idVendor may sit
_USB_DEVICE = re.compile(r"\d+-(\d+(?:\.\d+)*)")  # sysfs name of a USB device: bus-ports
_SYSTEM_ALIAS = re.compile(r"serial\d+")  # the Raspberry Pi's serial0/serial1, no own name
_NO_ADAPTER: Mapping[str, str | None] = {
    "vendor_id": None,
    "product_id": None,
    "serial": None,
    "description": None,
    "usb_port": None,
}


@dataclass(frozen=True, slots=True)
class SerialPort:
    device: str  # stable name: by-id, else by-path, else /dev/tty...
    path: str  # the actual device: /dev/ttyUSB0
    vendor_id: str | None
    product_id: str | None
    serial: str | None
    description: str | None
    busy: str | None  # "resource:<id>", "process" or None
    names: tuple[str, ...] = ()  # own links right in /dev (udev SYMLINK+=), sorted
    usb_port: str | None = None  # the USB socket chain, "1.2" for the sysfs device "1-1.2"


def port_denied(device: str) -> bool:
    """Whether the port exists and this process may not read and write it: its group is not
    one of the process (`dialout`), or a udev rule set another mode."""
    return os.path.exists(device) and not os.access(device, os.R_OK | os.W_OK)


def _resolve(path: Path) -> Path:
    """Follow links (seam for tests: some systems cannot create symlinks)."""
    try:
        return path.resolve()
    except OSError:
        return path


def _readlink(path: Path) -> str | None:
    try:
        return os.readlink(path)
    except OSError:
        return None


def _read(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    return text or None


def _usb_attributes(device_dir: Path) -> dict[str, str | None] | None:
    here = _resolve(device_dir)
    for _ in range(_USB_LEVELS):
        vendor = _read(here / "idVendor")
        if vendor is not None:
            return {
                "vendor_id": vendor,
                "product_id": _read(here / "idProduct"),
                "serial": _read(here / "serial"),
                "description": _read(here / "product"),
                "usb_port": _usb_socket(here.name),
            }
        if here.parent == here:
            break
        here = here.parent
    return None


def _usb_socket(name: str) -> str | None:
    match = _USB_DEVICE.fullmatch(name)
    return match.group(1) if match else None


def _own_names(dev: Path) -> dict[Path, list[str]]:
    """Real device -> the names of the links right in /dev that point to it (udev SYMLINK+=)."""
    found: dict[Path, list[str]] = {}
    try:
        entries = sorted(dev.iterdir())
    except OSError:
        return found
    for entry in entries:
        if _SYSTEM_ALIAS.fullmatch(entry.name):
            continue
        real = _resolve(entry)
        if real != entry:
            found.setdefault(real, []).append(entry.name)
    return found


def _links(directory: Path) -> dict[Path, Path]:
    """Real device -> link, for every link in `directory`."""
    found: dict[Path, Path] = {}
    try:
        entries = sorted(directory.iterdir())
    except OSError:
        return found
    for link in entries:
        found.setdefault(_resolve(link), link)
    return found


def configured_resource(
    device: str,
    configured: Mapping[str, str],
    *,
    also: Sequence[str] = (),
) -> str | None:
    """The resource of `configured` (device -> resource id) that uses `device`, matched by its
    name, `also` further names of the same port and its resolved path."""
    wanted = {device, *also, str(_resolve(Path(device)))}
    for configured_device, resource in configured.items():
        if configured_device in wanted:
            return resource
    return None


def _open_in_process(proc: Path) -> set[str]:
    """Targets of every readable file descriptor link below /proc; errors are ignored."""
    targets: set[str] = set()
    try:
        processes = list(proc.iterdir())
    except OSError:
        return targets
    for process in processes:
        if not process.name.isdigit():
            continue
        try:
            descriptors = list((process / "fd").iterdir())
        except OSError:
            continue
        for descriptor in descriptors:
            target = _readlink(descriptor)
            if target is not None:
                targets.add(target)
    return targets


class _OpenPaths:
    """The paths some process holds open, read from /proc only when first asked."""

    def __init__(self, proc: Path) -> None:
        self._proc = proc
        self._paths: set[str] | None = None

    def holds(self, *paths: str) -> bool:
        if self._paths is None:
            self._paths = _open_in_process(self._proc)
        return any(path in self._paths for path in paths)


def _tty_adapter(device_dir: Path, name: str) -> dict[str, str | None] | None:
    """The adapter attributes of a tty, or None for a tty that is no serial port."""
    usb = _usb_attributes(device_dir)
    if usb is not None:
        return usb
    if not name.startswith(("ttyAMA", "ttyS")) or not (device_dir / "driver").exists():
        return None
    return dict(_NO_ADAPTER)


def list_ports(
    sysfs: Path = Path("/sys"),
    dev: Path = Path("/dev"),
    configured: Mapping[str, str] = {},
    *,
    proc: Path = Path("/proc"),
) -> list[SerialPort]:
    """The serial ports of a Linux system. `configured` maps a device path to a resource id."""
    by_id = _links(dev / "serial" / "by-id")
    by_path = _links(dev / "serial" / "by-path")
    own = _own_names(dev)
    open_paths = _OpenPaths(proc)
    ports: list[SerialPort] = []
    try:
        names = sorted(entry.name for entry in (sysfs / "class" / "tty").iterdir())
    except OSError:
        return ports
    for name in names:
        device_dir = sysfs / "class" / "tty" / name / "device"
        if not device_dir.exists():
            continue
        usb = _tty_adapter(device_dir, name)
        if usb is None:
            continue
        path = dev / name
        real = _resolve(path)
        names = tuple(own.get(real, ()))
        link = dev / names[0] if names else by_id.get(real) or by_path.get(real)
        stable = str(link) if link is not None else str(path)
        busy = configured_resource(stable, configured, also=(str(path), str(real)))
        if busy is not None:
            busy = f"resource:{busy}"
        elif open_paths.holds(str(path), str(real)):
            busy = "process"
        ports.append(SerialPort(device=stable, path=str(path), busy=busy, names=names, **usb))
    return ports


def list_system_ports(configured: Mapping[str, str] = {}) -> list[SerialPort]:
    """The serial ports of the machine this runs on."""
    return list_ports(configured=configured)

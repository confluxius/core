"""List the serial ports of the machine with a stable name, the adapter identity and whether
the port is in use. Protocol-free, and strictly passive: nothing is ever written to a port and
no port is configured; Windows opens a port only with no access rights and closes it at once."""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_WINDOWS_PREFIX = "\\\\.\\"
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
    device: str  # stable name: by-id, else by-path, else /dev/tty...; COMn on Windows
    path: str  # the actual device: /dev/ttyUSB0, COM3
    vendor_id: str | None
    product_id: str | None
    serial: str | None
    description: str | None
    busy: str | None  # "resource:<id>", "process" or None
    names: tuple[str, ...] = ()  # own links right in /dev (udev SYMLINK+=), sorted
    usb_port: str | None = None  # the USB socket chain, "1.2" for the sysfs device "1-1.2"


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
    windows: bool | None = None,
) -> str | None:
    """The resource of `configured` (device -> resource id) that uses `device`, matched by its
    name, `also` further names of the same port and, off Windows, its resolved path. Windows
    names compare case-insensitively and without the `\\.\\` prefix."""
    if windows is None:
        windows = sys.platform == "win32"

    def norm(name: str) -> str:
        return name.removeprefix(_WINDOWS_PREFIX).upper() if windows else name

    names = [device, *also]
    if not windows:
        names.append(str(_resolve(Path(device))))
    wanted = {norm(name) for name in names}
    for configured_device, resource in configured.items():
        if norm(configured_device) in wanted:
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
        busy = configured_resource(stable, configured, also=(str(path), str(real)), windows=False)
        if busy is not None:
            busy = f"resource:{busy}"
        elif open_paths.holds(str(path), str(real)):
            busy = "process"
        ports.append(SerialPort(device=stable, path=str(path), busy=busy, names=names, **usb))
    return ports


def _open_check(path: str) -> bool:  # pragma: no cover - needs a real Windows port
    """True if the port cannot be opened because someone else holds it. Opens with no access
    rights and shares nothing, so nothing is configured and nothing is sent."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    handle = kernel32.CreateFileW(_WINDOWS_PREFIX + path, 0, 0, None, 3, 0, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return ctypes.get_last_error() in (5, 32)  # access denied / sharing violation
    kernel32.CloseHandle(handle)
    return False


def _enum(winreg: Any, key: Any, function: str) -> list[Any]:
    items: list[Any] = []
    index = 0
    while True:
        try:
            items.append(getattr(winreg, function)(key, index))
        except OSError:
            return items
        index += 1


def _value(winreg: Any, key: Any, name: str) -> str | None:
    try:
        value = winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None
    return str(value) if value else None


def _usb_ids(hardware: str) -> tuple[str, str, None] | None:
    """VID and PID from `VID_xxxx&PID_yyyy` and from composite devices
    (`VID_xxxx&PID_yyyy&MI_00`); the serial comes from the instance key."""
    parts = hardware.upper().split("&")
    vendor = next((p[4:] for p in parts if p.startswith("VID_")), None)
    product = next((p[4:] for p in parts if p.startswith("PID_")), None)
    if vendor is None or product is None:
        return None
    return vendor.lower(), product.lower(), None


def _ftdi_ids(hardware: str) -> tuple[str, str, str | None] | None:
    """`VID_0403+PID_6001+<serial>A`: the FTDI VCP driver's enumeration of a port. The
    interface letter is part of the serial only when the key ends with one."""
    parts = hardware.upper().split("+")
    if len(parts) < 2 or not parts[0].startswith("VID_") or not parts[1].startswith("PID_"):
        return None
    serial = "+".join(parts[2:]) or None
    if serial is not None and len(serial) > 1 and serial[-1] in "ABCD":
        serial = serial[:-1]
    return parts[0][4:].lower(), parts[1][4:].lower(), serial


def _scan_instance(
    winreg: Any,
    parent: Any,
    instance: str,
    parse: Callable[[str], tuple[str, str, str | None] | None] | None,
    ids: tuple[Any, Any, Any],
    found: dict[str, dict[str, str | None]],
    bluetooth: set[str],
) -> None:
    """One instance of a hardware id: its port, adapter identity and Bluetooth-ness."""
    try:
        node = winreg.OpenKey(parent, instance)
        parameters = winreg.OpenKey(node, "Device Parameters")
    except OSError:
        return
    with node, parameters:
        port = _value(winreg, parameters, "PortName")
        if port is None:
            return
        vendor, product, serial = ids
        if parse is _usb_ids and "&" not in instance:
            serial = instance  # an "&" marks an id made up by Windows
        description = _value(winreg, node, "FriendlyName")
        if parse is None or "bluetooth" in (description or "").lower():
            bluetooth.add(port.upper())
        if parse is not None:
            found[port.upper()] = {
                "vendor_id": vendor,
                "product_id": product,
                "serial": serial,
                "description": description,
            }


def _scan_hardware(
    winreg: Any,
    root: Any,
    hardware: str,
    parse: Callable[[str], tuple[str, str, str | None] | None] | None,
    found: dict[str, dict[str, str | None]],
    bluetooth: set[str],
) -> None:
    ids = parse(hardware) if parse else (None, None, None)
    if ids is None:
        return
    try:
        parent = winreg.OpenKey(root, hardware)
    except OSError:
        return
    with parent:
        for instance in _enum(winreg, parent, "EnumKey"):
            _scan_instance(winreg, parent, instance, parse, ids, found, bluetooth)


def _scan_enum(
    winreg: Any,
    subkey: str,
    parse: Callable[[str], tuple[str, str, str | None] | None] | None,
    found: dict[str, dict[str, str | None]],
    bluetooth: set[str],
) -> None:
    r"""Read the ports below `Enum\<subkey>`; without `parse` the devices are Bluetooth."""
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Enum\{subkey}")
    except OSError:
        return
    with root:
        for hardware in _enum(winreg, root, "EnumKey"):
            _scan_hardware(winreg, root, hardware, parse, found, bluetooth)


def _windows_devices(winreg: Any) -> tuple[dict[str, dict[str, str | None]], set[str]]:
    """COM name -> adapter identity from the registry, and the COM names of Bluetooth ports."""
    found: dict[str, dict[str, str | None]] = {}
    bluetooth: set[str] = set()
    _scan_enum(winreg, "USB", _usb_ids, found, bluetooth)
    ftdi: dict[str, dict[str, str | None]] = {}
    _scan_enum(winreg, "FTDIBUS", _ftdi_ids, ftdi, bluetooth)
    for port, attributes in ftdi.items():
        found.setdefault(port, attributes)
    _scan_enum(winreg, "BTHENUM", None, found, bluetooth)
    return found, bluetooth


def list_ports_windows(
    configured: Mapping[str, str] = {},
    *,
    winreg: Any = None,
    is_busy: Callable[[str], bool] | None = None,
) -> list[SerialPort]:
    """The serial ports of a Windows system, from the registry."""
    if winreg is None:
        import winreg as real_winreg

        winreg = real_winreg
    is_busy = is_busy or _open_check
    try:
        comm = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
    except OSError:
        return []
    with comm:
        names = sorted(
            {str(item[1]) for item in _enum(winreg, comm, "EnumValue")},
            key=lambda n: (len(n), n),
        )
    usb, bluetooth = _windows_devices(winreg)
    ports: list[SerialPort] = []
    for name in names:
        attributes = usb.get(name.upper()) or dict(_NO_ADAPTER)
        busy = configured_resource(name, configured, windows=True)
        if busy is not None:
            busy = f"resource:{busy}"
        elif name.upper() not in bluetooth and is_busy(name):
            # Bluetooth virtual ports are never opened: opening one may start a connection
            # attempt to the remote device, which is not a passive check.
            busy = "process"
        ports.append(SerialPort(device=name, path=name, busy=busy, **attributes))
    return ports


def list_system_ports(configured: Mapping[str, str] = {}) -> list[SerialPort]:
    """The serial ports of the machine this runs on."""
    if sys.platform == "win32":
        return list_ports_windows(configured)
    return list_ports(configured=configured)

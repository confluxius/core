"""The serial port list: stable names, adapter identity and busy state, strictly passive."""

import json
import logging
import os
from pathlib import Path

import pytest

import confluxius.__main__ as cli
import confluxius.platform.ports as ports_module
from confluxius.core.clock import SystemClock
from confluxius.core.endpoints import is_unstable_serial_path
from confluxius.platform.ports import (
    SerialPort,
    configured_resource,
    list_ports,
    port_denied,
)
from confluxius.transports import create_transports
from confluxius.transports.resolver import Resolver


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """A fake /sys, /dev and /proc. Symlinks cannot be made everywhere, so the link targets are
    given by a table that replaces the resolution."""
    links: dict[Path, Path] = {}
    monkeypatch.setattr(ports_module, "_resolve", lambda p: links.get(p, p))
    monkeypatch.setattr(ports_module, "_readlink", lambda p: None)

    class Tree:
        sysfs = tmp_path / "sys"
        dev = tmp_path / "dev"
        proc = tmp_path / "proc"

        def usb_tty(
            self, name, vid="0403", pid="6001", serial=None, product="FT232R USB UART", usb=None
        ):
            usb = self.sysfs / "devices" / (usb or f"usb-{name}")
            interface = usb / "1.0"
            interface.mkdir(parents=True)
            (usb / "idVendor").write_text(vid + "\n")
            (usb / "idProduct").write_text(pid + "\n")
            (usb / "product").write_text(product + "\n")
            if serial:
                (usb / "serial").write_text(serial + "\n")
            entry = self.sysfs / "class" / "tty" / name
            (entry / "device").mkdir(parents=True)  # stands for the link into the device tree
            links[entry / "device"] = interface
            self.dev.mkdir(exist_ok=True)
            return self.dev / name

        def alias(self, kind, alias, target):
            directory = self.dev / "serial" / kind
            directory.mkdir(parents=True, exist_ok=True)
            (directory / alias).write_text("")
            links[directory / alias] = target
            return directory / alias

        def own(self, name, target):
            """A link right in /dev, as a udev rule with SYMLINK+= makes it."""
            self.dev.mkdir(exist_ok=True)
            (self.dev / name).write_text("")
            links[self.dev / name] = target
            return self.dev / name

        def uart(self, name):
            entry = self.sysfs / "class" / "tty" / name / "device"
            (entry / "driver").mkdir(parents=True)
            self.dev.mkdir(exist_ok=True)
            return self.dev / name

    return Tree()


def test_usb_adapter_with_by_id(tree):
    target = tree.usb_tty("ttyUSB0", serial="A1B2")
    by_id = tree.alias("by-id", "usb-FTDI_FT232R-if00-port0", target)
    tree.alias("by-path", "pci-0_1.0-usb-port0", target)
    [port] = list_ports(tree.sysfs, tree.dev, proc=tree.proc)
    assert port == SerialPort(
        device=str(by_id),
        path=str(target),
        vendor_id="0403",
        product_id="6001",
        serial="A1B2",
        description="FT232R USB UART",
        busy=None,
    )


def test_two_identical_adapters_use_by_path(tree):
    first = tree.usb_tty("ttyUSB0")
    second = tree.usb_tty("ttyUSB1")
    path_a = tree.alias("by-path", "pci-0_1.1-usb-port0", first)
    path_b = tree.alias("by-path", "pci-0_1.2-usb-port0", second)
    found = list_ports(tree.sysfs, tree.dev, proc=tree.proc)
    assert [p.device for p in found] == [str(path_a), str(path_b)]
    assert all(p.serial is None for p in found)
    assert not any(is_unstable_serial_path(p.device) for p in found)


def test_uart_without_usb_and_unconnected_tty(tree):
    for name, driver in (("ttyAMA0", True), ("ttyS0", False), ("tty1", True)):
        entry = tree.sysfs / "class" / "tty" / name / "device"
        entry.mkdir(parents=True)
        if driver:
            (entry / "driver").mkdir()
    found = list_ports(tree.sysfs, tree.dev, proc=tree.proc)
    assert [(p.device, p.vendor_id, p.busy) for p in found] == [
        (str(tree.dev / "ttyAMA0"), None, None)
    ]


def test_configured_marks_busy(tree):
    target = tree.usb_tty("ttyUSB0", serial="A1B2")
    by_id = tree.alias("by-id", "usb-FTDI-if00-port0", target)
    for name in (str(by_id), str(target)):  # a config may name either
        [port] = list_ports(tree.sysfs, tree.dev, {name: "zaehler"}, proc=tree.proc)
        assert port.busy == "resource:zaehler"
    [port] = list_ports(tree.sysfs, tree.dev, {"/dev/other": "x"}, proc=tree.proc)
    assert port.busy is None


def test_other_process_marks_busy(tree, monkeypatch):
    target = tree.usb_tty("ttyUSB0")
    for number in ("1", "self", "42"):
        (tree.proc / number / "fd").mkdir(parents=True)
        (tree.proc / number / "fd" / "3").write_text("")
    (tree.proc / "7").mkdir()  # no fd directory: ignored
    monkeypatch.setattr(
        ports_module,
        "_readlink",
        lambda p: str(target) if p == tree.proc / "42" / "fd" / "3" else "/dev/null",
    )
    [port] = list_ports(tree.sysfs, tree.dev, proc=tree.proc)
    assert port.busy == "process"


def test_missing_sysfs_gives_no_ports(tmp_path):
    assert list_ports(tmp_path / "none", tmp_path / "dev", proc=tmp_path / "proc") == []


def test_by_path_counts_as_stable_and_warning_names_it(caplog):
    entry = {
        "id": "bus",
        "kind": "serial",
        "baudrate": 9600,
        "bytesize": 8,
        "parity": "N",
        "stopbits": 1,
        "hardware_id": "",
    }
    by_path = "/dev/serial/by-path/pci-0:1-usb-0:1:1.0-port0"
    assert not is_unstable_serial_path(by_path)
    clock = SystemClock()
    with caplog.at_level(logging.WARNING):
        create_transports({**entry, "device": by_path}, clock, Resolver())
        assert caplog.text == ""
        create_transports({**entry, "device": "/dev/ttyUSB0"}, clock, Resolver())
    assert "by-id or by-path" in caplog.text


def test_cli_lists_ports_without_config(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(
        cli,
        "detect_platform",
        lambda: type("P", (), {"config_dir": tmp_path, "data_dir": tmp_path / "data"})(),
    )
    fake = [SerialPort("COM3", "COM3", "0403", "6001", "A1B2", "USB", None)]
    seen = []
    monkeypatch.setattr(
        cli, "list_system_ports", lambda configured: seen.append(configured) or fake
    )
    assert cli.main(["--list-ports"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "ports": [
            {
                "device": "COM3",
                "path": "COM3",
                "vendor_id": "0403",
                "product_id": "6001",
                "serial": "A1B2",
                "description": "USB",
                "busy": None,
                "names": [],
                "usb_port": None,
            }
        ]
    }
    assert seen == [{}]


def test_cli_takes_configured_devices_from_the_config(tmp_path, monkeypatch, capsys):
    config = tmp_path / "confluxius.yaml"
    config.write_text(
        "resources:\n"
        "  - {id: zaehler, kind: serial_stream, device: /dev/serial/by-id/x, adapter: sml}\n"
        "  - {id: bus, kind: serial, device: COM3, adapter: modbus_rtu}\n"
        "  - {id: net, kind: tcp, host: 127.0.0.1, adapter: modbus_tcp}\n",
        encoding="utf-8",
    )
    seen = []
    monkeypatch.setattr(cli, "list_system_ports", lambda configured: seen.append(configured) or [])
    assert cli.main(["--list-ports", "--config", str(config)]) == 0
    assert seen == [{"/dev/serial/by-id/x": "zaehler", "COM3": "bus"}]
    assert json.loads(capsys.readouterr().out) == {"ports": []}


def test_cli_broken_config_exits_1(tmp_path, monkeypatch, capsys):
    config = tmp_path / "confluxius.yaml"
    config.write_text("resources:\n  - {id: a, kind: serial}\n", encoding="utf-8")
    monkeypatch.setattr(cli, "list_system_ports", lambda configured: pytest.fail("listed"))
    assert cli.main(["--list-ports", "--config", str(config)]) == 1
    assert capsys.readouterr().out == ""


def test_configured_resource_is_public_and_matches_names():
    assert configured_resource("/dev/a", {"/dev/b": "z"}, also=("/dev/b",)) == "z"
    assert configured_resource("/dev/a", {"/dev/a": "z"}) == "z"
    assert configured_resource("/dev/a", {"/dev/b": "z"}) is None


def test_an_own_name_in_dev_comes_first_and_is_the_stable_name(tree):
    target = tree.usb_tty("ttyUSB0", serial="A1B2")
    tree.alias("by-id", "usb-FTDI_FT232R-if00-port0", target)
    own = tree.own("zaehler-heizung", target)
    [port] = list_ports(tree.sysfs, tree.dev, proc=tree.proc)
    assert port.device == str(own)
    assert port.names == ("zaehler-heizung",)


def test_an_own_name_for_the_internal_uart(tree):
    target = tree.uart("ttyAMA0")
    tree.own("schueco", target)
    tree.own("serial0", target)  # the Raspberry Pi's own alias is no name a person gave
    [port] = list_ports(tree.sysfs, tree.dev, proc=tree.proc)
    assert port.device == str(tree.dev / "schueco")
    assert port.names == ("schueco",)


def test_several_own_names_are_all_shown_sorted(tree):
    target = tree.usb_tty("ttyUSB0")
    tree.own("wechselrichter", target)
    tree.own("bus-dach", target)
    [port] = list_ports(tree.sysfs, tree.dev, proc=tree.proc)
    assert port.names == ("bus-dach", "wechselrichter")
    assert port.device == str(tree.dev / "bus-dach")


def test_a_configured_own_name_marks_the_port_busy(tree):
    target = tree.uart("ttyAMA0")
    own = tree.own("schueco", target)
    [port] = list_ports(tree.sysfs, tree.dev, {str(own): "schueco_bus"}, proc=tree.proc)
    assert port.busy == "resource:schueco_bus"


def test_without_own_names_nothing_changes(tree):
    target = tree.usb_tty("ttyUSB0")
    [port] = list_ports(tree.sysfs, tree.dev, proc=tree.proc)
    assert port.names == ()
    assert port.device == str(target)


@pytest.mark.parametrize(
    ("usb", "socket"), [("1-1.2", "1.2"), ("3-2", "2"), ("1-1.4.3", "1.4.3"), ("usb-x", None)]
)
def test_the_usb_socket_comes_from_the_usb_device(tree, usb, socket):
    tree.usb_tty("ttyUSB0", usb=usb)
    [port] = list_ports(tree.sysfs, tree.dev, proc=tree.proc)
    assert port.usb_port == socket


def test_the_internal_uart_has_no_usb_socket(tree):
    tree.uart("ttyAMA0")
    [port] = list_ports(tree.sysfs, tree.dev, proc=tree.proc)
    assert port.usb_port is None


def test_a_port_is_denied_only_when_it_exists_and_may_not_be_opened(tmp_path, monkeypatch):
    port = tmp_path / "ttyUSB0"
    assert not port_denied(str(port))  # missing is another problem
    port.touch()
    assert not port_denied(str(port))
    asked = []

    def refused(path, mode):
        asked.append(mode)
        return False

    monkeypatch.setattr("confluxius.platform.ports.os.access", refused)
    assert port_denied(str(port))
    assert asked == [os.R_OK | os.W_OK]

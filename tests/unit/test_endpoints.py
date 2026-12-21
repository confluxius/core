import pytest

from confluxius.core.endpoints import (
    default_port,
    fingerprint_bytes,
    hardware_key,
    is_unstable_serial_path,
    serial_key,
    tcp_key,
)


def test_serial_key_on_windows_ignores_case_and_device_prefix():
    assert (
        serial_key(r"\\.\com3", windows=True) == serial_key("COM3", windows=True) == "serial:COM3"
    )


def test_serial_key_on_posix_keeps_the_path():
    assert serial_key("/dev/serial/by-id/usb-x", windows=False) == "serial:/dev/serial/by-id/usb-x"


def test_tcp_and_hardware_keys_ignore_case():
    assert tcp_key("Gateway.local", 502) == "tcp:gateway.local:502"
    assert hardware_key("USB\\VID_0403&PID_6001") == "hwid:usb\\vid_0403&pid_6001"


def test_unstable_serial_paths():
    assert is_unstable_serial_path("/dev/ttyUSB0") and is_unstable_serial_path("/dev/ttyACM12")
    assert not is_unstable_serial_path("/dev/serial/by-id/usb-FTDI-if00-port0")
    assert not is_unstable_serial_path("COM3")


@pytest.mark.parametrize(
    ("kind", "tls", "port"),
    [
        ("tcp", False, 502),
        ("http", False, 80),
        ("http", True, 443),
        ("mqtt", False, 1883),
        ("mqtt", True, 8883),
    ],
)
def test_default_ports(kind, tls, port):
    assert default_port(kind, tls) == port


def test_default_port_of_a_kind_without_port_is_an_error():
    with pytest.raises(ValueError):
        default_port("serial", False)


def test_fingerprint_bytes_accepts_colons_and_case():
    text = ":".join(["AB"] * 32)
    assert fingerprint_bytes(text) == bytes([0xAB]) * 32
    assert fingerprint_bytes("ab" * 32) == bytes([0xAB]) * 32


def test_multicast_key_lowercases_interface():
    from confluxius.core.endpoints import multicast_key

    assert (
        multicast_key("239.12.255.254", 9522, "FE80::1") == "multicast:239.12.255.254:9522:fe80::1"
    )
    assert multicast_key("239.12.255.254", 9522, "") == "multicast:239.12.255.254:9522:"

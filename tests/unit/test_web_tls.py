import os
import socket
import stat
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509

from confluxius.web import tls

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
NAMES = ["localhost", "127.0.0.1", "::1", "pi", "pi.local", "192.168.1.5"]


def san(path):
    cert = x509.load_pem_x509_certificate(path.read_bytes())
    extension = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    return set(extension.get_values_for_type(x509.DNSName)), {
        str(item) for item in extension.get_values_for_type(x509.IPAddress)
    }


def test_the_first_call_makes_a_certificate_for_every_name(tmp_path):
    made = tls.ensure_certificate(tmp_path / "tls", NAMES, NOW)
    assert made.generated is True
    assert made.cert.name == "server.crt" and made.key.name == "server.key"
    dns, addresses = san(made.cert)
    assert {"localhost", "pi", "pi.local"} <= dns
    assert {"127.0.0.1", "::1", "192.168.1.5"} <= addresses
    assert len(made.fingerprint) == 64 and set(made.fingerprint) <= set("0123456789abcdef")
    assert made.not_after > NOW + timedelta(days=3000)


@pytest.mark.skipif(os.name == "nt", reason="no POSIX modes")
def test_the_key_is_for_the_service_account_only(tmp_path):
    made = tls.ensure_certificate(tmp_path / "tls", NAMES, NOW)
    assert stat.S_IMODE(made.key.stat().st_mode) == 0o600


def test_a_second_call_with_the_same_names_changes_nothing(tmp_path):
    first = tls.ensure_certificate(tmp_path / "tls", NAMES, NOW)
    before = (first.cert.read_bytes(), first.key.read_bytes())
    second = tls.ensure_certificate(
        tmp_path / "tls", list(reversed(NAMES)), NOW + timedelta(days=1)
    )
    assert second.generated is False and second.fingerprint == first.fingerprint
    after = (second.cert.read_bytes(), second.key.read_bytes())
    assert after == before


def test_a_name_that_is_not_covered_makes_a_new_certificate(tmp_path):
    first = tls.ensure_certificate(tmp_path / "tls", NAMES, NOW)
    second = tls.ensure_certificate(tmp_path / "tls", [*NAMES, "192.168.1.9"], NOW)
    assert second.generated is True and second.fingerprint != first.fingerprint
    assert "192.168.1.9" in san(second.cert)[1]


def test_a_certificate_that_runs_out_soon_is_made_again(tmp_path):
    first = tls.ensure_certificate(tmp_path / "tls", NAMES, NOW)
    later = first.not_after - timedelta(days=10)
    second = tls.ensure_certificate(tmp_path / "tls", NAMES, later)
    assert second.generated is True and second.fingerprint != first.fingerprint


def test_a_directory_that_cannot_be_written_is_an_error(tmp_path):
    blocker = tmp_path / "tls"
    blocker.write_text("a file where the directory should be")
    with pytest.raises(tls.TlsError) as caught:
        tls.ensure_certificate(blocker, NAMES, NOW)
    assert caught.value.code == "cannot_write"


def test_a_matching_own_pair_is_loaded_and_never_written(tmp_path):
    made = tls.ensure_certificate(tmp_path / "own", NAMES, NOW)
    before = (made.cert.stat().st_mtime_ns, made.key.stat().st_mtime_ns)
    loaded = tls.load_certificate(made.cert, made.key, NOW)
    assert loaded.fingerprint == made.fingerprint and loaded.generated is False
    after = (made.cert.stat().st_mtime_ns, made.key.stat().st_mtime_ns)
    assert after == before


def test_own_files_that_are_wrong_say_why(tmp_path):
    one = tls.ensure_certificate(tmp_path / "one", NAMES, NOW)
    two = tls.ensure_certificate(tmp_path / "two", NAMES, NOW)
    with pytest.raises(tls.TlsError) as mismatch:
        tls.load_certificate(one.cert, two.key, NOW)
    assert mismatch.value.code == "mismatch"
    with pytest.raises(tls.TlsError) as missing:
        tls.load_certificate(tmp_path / "none.crt", one.key, NOW)
    assert missing.value.code == "unreadable"
    junk = tmp_path / "junk.pem"
    junk.write_text("not a certificate")
    with pytest.raises(tls.TlsError) as invalid:
        tls.load_certificate(junk, one.key, NOW)
    assert invalid.value.code == "invalid"
    with pytest.raises(tls.TlsError) as expired:
        tls.load_certificate(one.cert, one.key, one.not_after + timedelta(days=1))
    assert expired.value.code == "invalid"


def test_local_names_have_the_fixed_names_the_host_and_its_addresses(monkeypatch):
    class Address:
        def __init__(self, family, address):
            self.family, self.address = family, address

    monkeypatch.setattr(tls.socket, "gethostname", lambda: "pi")
    monkeypatch.setattr(
        tls.psutil,
        "net_if_addrs",
        lambda: {
            "eth0": [
                Address(socket.AF_INET, "192.168.1.5"),
                Address(socket.AF_INET6, "fe80::1%eth0"),
                Address(socket.AF_INET6, "fd00::5"),
                Address(socket.AF_INET6, "2a02:1234::5"),  # from the provider: it changes
            ],
            "lo": [Address(socket.AF_INET, "127.0.0.1")],
        },
    )
    names = tls.local_names(["pi.example", "pi"])
    assert names[:3] == ["localhost", "127.0.0.1", "::1"]
    assert {"pi", "pi.local", "192.168.1.5", "fd00::5", "pi.example"} <= set(names)
    assert not any("%" in name or name.startswith("fe80") for name in names)
    assert "2a02:1234::5" not in names
    assert len(names) == len(set(names))


def test_names_with_umlauts_are_written_as_certificates_need_them(tmp_path):
    names = ["localhost", "büro-pc", "küche.local", "a" * 70]
    first = tls.ensure_certificate(tmp_path / "tls", names, NOW)
    dns = san(first.cert)[0]
    assert {"xn--bro-pc-3ya", "xn--kche-0ra.local"} <= dns
    assert all(
        len(name) <= 253 and all(len(part) <= 63 for part in name.split(".")) for name in dns
    )
    again = tls.ensure_certificate(tmp_path / "tls", names, NOW)
    assert again.generated is False and again.fingerprint == first.fingerprint


@pytest.mark.skipif(os.name == "nt", reason="no POSIX modes")
def test_a_file_left_behind_by_a_crash_does_not_open_the_key(tmp_path):
    directory = tmp_path / "tls"
    directory.mkdir()
    leftover = directory / "server.key.new"
    leftover.write_text("old")
    leftover.chmod(0o644)
    made = tls.ensure_certificate(directory, NAMES, NOW)
    assert stat.S_IMODE(made.key.stat().st_mode) == 0o600
    assert not leftover.exists()

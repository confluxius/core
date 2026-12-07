"""The certificate of the web server: made here for the addresses of the device, or the one the
person brought. A made certificate is self-signed; the browser warns once until it is trusted."""

from __future__ import annotations

import contextlib
import ipaddress
import os
import socket
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psutil
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CERT_FILE = "server.crt"
KEY_FILE = "server.key"
VALID_DAYS = 3650
RENEW_BEFORE = timedelta(days=30)


class TlsError(Exception):
    """`code`: unreadable, mismatch, invalid or cannot_write."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Certificate:
    cert: Path
    key: Path
    fingerprint: str  # SHA-256 of the certificate, 64 lower case hex digits
    names: tuple[str, ...]  # what it is valid for: host names and addresses
    not_after: datetime
    generated: bool  # made by this call


def _is_address(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def local_names(extra: Sequence[str] = ()) -> list[str]:
    """The names a browser may use for this device: the fixed local ones, the host name, its
    `.local` name, the addresses of the network interfaces and `extra`; each once."""
    found = ["localhost", "127.0.0.1", "::1"]
    host = socket.gethostname().strip().lower()
    if host:
        found += [host, f"{host}.local"]
    for addresses in psutil.net_if_addrs().values():
        for item in addresses:
            if item.family not in (socket.AF_INET, socket.AF_INET6):
                continue
            text = str(item.address).split("%", 1)[0]
            try:
                address = ipaddress.ip_address(text)
            except ValueError:
                continue
            # IPv6 only from the home network: a prefix from the provider (and its temporary
            # addresses) changes, and a certificate made for it would be made again each time
            private = address.version == 4 or address.is_private
            if private and not address.is_link_local and not address.is_multicast:
                found.append(str(address))
    found += [name.strip() for name in extra if name.strip()]
    return list(dict.fromkeys(found))


def _written(name: str) -> str | None:
    """How a name stands in a certificate: addresses as text, host names in ASCII (IDNA) and
    lower case; None for one that cannot be written (empty, or a part over 63 characters)."""
    name = name.strip().lower()
    if not name:
        return None
    if _is_address(name):
        return str(ipaddress.ip_address(name))
    try:
        ascii_name = name.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return ascii_name if len(ascii_name) <= 253 else None


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _names_of(cert: x509.Certificate) -> tuple[str, ...]:
    try:
        extension = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return ()
    found = list(extension.get_values_for_type(x509.DNSName))
    found += [str(item) for item in extension.get_values_for_type(x509.IPAddress)]
    return tuple(found)


def _describe(cert_path: Path, key_path: Path, *, generated: bool, now: datetime) -> Certificate:
    try:
        cert_bytes, key_bytes = cert_path.read_bytes(), key_path.read_bytes()
    except OSError:
        raise TlsError("unreadable") from None
    try:
        cert = x509.load_pem_x509_certificate(cert_bytes)
        key = serialization.load_pem_private_key(key_bytes, password=None)
    except (ValueError, TypeError):
        raise TlsError("invalid") from None
    public = serialization.PublicFormat.SubjectPublicKeyInfo
    encoding = serialization.Encoding.DER
    if cert.public_key().public_bytes(encoding, public) != key.public_key().public_bytes(
        encoding, public
    ):
        raise TlsError("mismatch")
    not_after = cert.not_valid_after_utc
    if not (cert.not_valid_before_utc <= _utc(now) <= not_after):
        raise TlsError("invalid")
    return Certificate(
        cert_path,
        key_path,
        cert.fingerprint(hashes.SHA256()).hex(),
        _names_of(cert),
        not_after,
        generated,
    )


def load_certificate(cert: Path, key: Path, now: datetime) -> Certificate:
    """The pair the person brought: checked, never written."""
    return _describe(cert, key, generated=False, now=now)


def _covers(have: Sequence[str], wanted: Sequence[str]) -> bool:
    known = {name.lower() for name in have}
    return all(written in known for written in map(_written, wanted) if written is not None)


def ensure_certificate(directory: Path, names: Sequence[str], now: datetime) -> Certificate:
    """The made certificate in `directory`: kept while it covers every name and lasts more than
    30 days, else made again (key and certificate replaced one after the other, atomically)."""
    now = _utc(now)
    cert_path, key_path = directory / CERT_FILE, directory / KEY_FILE
    with contextlib.suppress(TlsError):
        found = _describe(cert_path, key_path, generated=False, now=now)
        if found.not_after - now > RENEW_BEFORE and _covers(found.names, names):
            return found
    try:
        directory.mkdir(parents=True, exist_ok=True)
        _make(cert_path, key_path, names, now)
    except OSError:
        raise TlsError("cannot_write") from None
    except ValueError:  # a name the certificate cannot hold
        raise TlsError("invalid") from None
    return _describe(cert_path, key_path, generated=True, now=now)


def _make(cert_path: Path, key_path: Path, names: Sequence[str], now: datetime) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    entries: list[x509.GeneralName] = []
    for name in dict.fromkeys(filter(None, map(_written, names))):
        if _is_address(name):
            entries.append(x509.IPAddress(ipaddress.ip_address(name)))
        else:
            entries.append(x509.DNSName(name))
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "confluxius")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=VALID_DAYS))
        .add_extension(x509.SubjectAlternativeName(entries), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_bytes = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    _replace(key_path, key_bytes, 0o600)
    _replace(cert_path, cert.public_bytes(serialization.Encoding.PEM), 0o644)


def _replace(path: Path, data: bytes, mode: int) -> None:
    temporary = path.with_name(path.name + ".new")
    temporary.unlink(missing_ok=True)  # a leftover of a crash keeps its old mode
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    with contextlib.suppress(OSError):
        os.chmod(temporary, mode)
    os.replace(temporary, path)


__all__ = [
    "Certificate",
    "TlsError",
    "ensure_certificate",
    "load_certificate",
    "local_names",
]

"""TLS for network transports: always verified, against a CA file or a pinned fingerprint."""

from __future__ import annotations

import hashlib
import hmac
import ssl


class TlsFingerprintMismatch(OSError):
    """The server certificate is not the pinned one (carries no text)."""


def client_context(ca_file: str = "", fingerprint: bytes | None = None) -> ssl.SSLContext:
    """A client context that always checks the server.

    With `fingerprint` the chain and the name are not checked (a self-signed device) and the
    caller compares the certificate with `check_fingerprint` after the handshake. Otherwise the
    chain and the host name are verified, against `ca_file` if given, else the system store."""
    if fingerprint is not None:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context
    return ssl.create_default_context(cafile=ca_file or None)


def check_fingerprint(ssl_object: ssl.SSLObject | None, fingerprint: bytes) -> None:
    """Raise TlsFingerprintMismatch unless the peer certificate has this SHA-256 digest."""
    der = ssl_object.getpeercert(binary_form=True) if ssl_object is not None else None
    if der is None or not hmac.compare_digest(hashlib.sha256(der).digest(), fingerprint):
        raise TlsFingerprintMismatch

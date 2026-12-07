"""The key of the backups: random, kept on the device, and sealed with the password of the
first operator so that a backup file opens without the device.

`backup-key.json` holds the plain key (the data it protects lie beside it anyway) and the
sealed copy that every backup file carries in its header. The file is never part of a backup.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

KEY_FILE = "backup-key.json"
_N, _R, _P = 2**15, 8, 1
_MAX_N, _MAX_R, _MAX_P = 2**15, 8, 2
_MAXMEM = 64 * 1024 * 1024  # n=2^15, r=8 needs a little over the default of hashlib
_AAD = b"confluxius-backup-key-v1"
_KEY_BYTES = 32


class KeyFileError(Exception):
    """`str(error)` is a keyword: `key_unreadable`, `damaged`, `password_wrong`."""


@dataclass(frozen=True, slots=True)
class Wrap:
    n: int
    r: int
    p: int
    salt: bytes
    nonce: bytes
    sealed: bytes


@dataclass(frozen=True, slots=True)
class DeviceKey:
    key: bytes
    key_id: str
    wrap: Wrap
    user_id: int
    fingerprint: str  # of the password hash the wrap was made with
    wrapped_at: str


def fingerprint_of(password_hash: str) -> str:
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()


def _sealer(password: str, salt: bytes, n: int, r: int, p: int) -> ChaCha20Poly1305:
    derived = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=_MAXMEM, dklen=_KEY_BYTES
    )
    return ChaCha20Poly1305(derived)


def new_device_key(password: str, user_id: int, password_hash: str, now: datetime) -> DeviceKey:
    """A fresh random key, sealed with `password`. Slow on a small device (scrypt)."""
    key = secrets.token_bytes(_KEY_BYTES)
    key_id = secrets.token_hex(8)
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    sealed = _sealer(password, salt, _N, _R, _P).encrypt(nonce, key, _AAD + key_id.encode())
    return DeviceKey(
        key,
        key_id,
        Wrap(_N, _R, _P, salt, nonce, sealed),
        user_id,
        fingerprint_of(password_hash),
        now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def unwrap_key(wrap: Wrap, key_id: str, password: str) -> bytes:
    try:
        sealer = _sealer(password, wrap.salt, wrap.n, wrap.r, wrap.p)
        return sealer.decrypt(wrap.nonce, wrap.sealed, _AAD + key_id.encode())
    except InvalidTag:
        raise KeyFileError("password_wrong") from None
    except (ValueError, OverflowError, MemoryError):
        raise KeyFileError("damaged") from None


def needs_wrap(current: DeviceKey | None, user_id: int, password_hash: str) -> bool:
    return (
        current is None
        or current.user_id != user_id
        or current.fingerprint != fingerprint_of(password_hash)
    )


def header_fields(key: DeviceKey) -> dict[str, object]:
    wrap = key.wrap
    return {
        "key_id": key.key_id,
        "wrap": {
            "n": wrap.n,
            "r": wrap.r,
            "p": wrap.p,
            "salt": wrap.salt.hex(),
            "nonce": wrap.nonce.hex(),
            "sealed": wrap.sealed.hex(),
        },
    }


def _bounded(value: object, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError("out of range")
    return value


def wrap_from_header(header: Mapping) -> tuple[str, Wrap]:
    """(key id, sealed key) of a header or key file; the cost parameters are bounded before
    anything is computed with them."""
    try:
        key_id, raw = header["key_id"], header["wrap"]
        if not isinstance(key_id, str) or not key_id.isalnum() or len(key_id) > 64:
            raise ValueError("key id")
        n = _bounded(raw["n"], _MAX_N)
        if n < 2 or n & (n - 1):
            raise ValueError("n is no power of two")
        wrap = Wrap(
            n,
            _bounded(raw["r"], _MAX_R),
            _bounded(raw["p"], _MAX_P),
            bytes.fromhex(raw["salt"]),
            bytes.fromhex(raw["nonce"]),
            bytes.fromhex(raw["sealed"]),
        )
        if len(wrap.nonce) != 12 or len(wrap.salt) > 64 or len(wrap.sealed) > 128:
            raise ValueError("lengths")
    except (KeyError, TypeError, ValueError):
        raise KeyFileError("damaged") from None
    return key_id, wrap


def load_device_key(data_dir: Path) -> DeviceKey | None:
    """The key of this device; None while there is none."""
    try:
        text = (data_dir / KEY_FILE).read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        raise KeyFileError("key_unreadable") from None
    try:
        raw = json.loads(text.decode("utf-8"))
        key = bytes.fromhex(raw["key"])
        user_id, fingerprint, wrapped_at = raw["user_id"], raw["fingerprint"], raw["wrapped_at"]
        if (
            len(key) != _KEY_BYTES
            or type(user_id) is not int
            or not isinstance(fingerprint, str)
            or not isinstance(wrapped_at, str)
        ):
            raise ValueError("fields")
    except (KeyError, TypeError, ValueError, RecursionError):
        raise KeyFileError("damaged") from None
    key_id, wrap = wrap_from_header(raw)
    return DeviceKey(key, key_id, wrap, user_id, fingerprint, wrapped_at)


def save_device_key(data_dir: Path, key: DeviceKey) -> None:
    """Write the key file in one step, for the owner only."""
    body = {
        "key": key.key.hex(),
        "user_id": key.user_id,
        "fingerprint": key.fingerprint,
        "wrapped_at": key.wrapped_at,
        **header_fields(key),
    }
    data_dir.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=f"{KEY_FILE}.", dir=data_dir)  # mode 0600
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(body, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, data_dir / KEY_FILE)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(name)  # only left over when something failed

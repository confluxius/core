"""Pure helpers for access control: password hashing, tokens, the one-time setup code, roles.

No I/O. Passwords use scrypt with the parameters stored in the record, so they can change
later without invalidating old entries. Tokens are random; only their SHA-256 is ever kept.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from enum import StrEnum

MIN_PASSWORD_LENGTH = 12
SETUP_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_N, _R, _P = 2**14, 8, 1
_SALT_BYTES = 16
_KEY_BYTES = 32
_MAXMEM = 64 * 1024 * 1024
_DUMMY = f"scrypt${_N}${_R}${_P}${'00' * _SALT_BYTES}${'00' * _KEY_BYTES}"


class Role(StrEnum):
    VIEWER = "viewer"
    OPERATOR = "operator"

    def allows(self, needed: Role) -> bool:
        """An operator may do everything a viewer may."""
        return self is Role.OPERATOR or needed is Role.VIEWER


class AuthError(Exception):
    """`code` is the API error code (`login_invalid`, `last_operator`, ...)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Principal:
    """Who a request comes from: a token, its user (None for a machine token) and its role."""

    token_id: int
    user: str | None
    role: Role


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=_MAXMEM, dklen=_KEY_BYTES
    )


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError("password_too_short")
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = _derive(password, salt, _N, _R, _P)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt_hex, digest_hex = stored.split("$")
        if kind != "scrypt":
            return False
        expected = bytes.fromhex(digest_hex)
        actual = _derive(password, bytes.fromhex(salt_hex), int(n), int(r), int(p))
    except (ValueError, OverflowError, MemoryError):
        return False
    return hmac.compare_digest(actual, expected)


def dummy_verify(password: str) -> None:
    """The same work as a failed verification, for a name that does not exist."""
    verify_password(password, _DUMMY)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> tuple[str, str]:
    """(the token, shown once; its hash, stored)."""
    token = "cx_" + secrets.token_urlsafe(32)
    return token, token_hash(token)


def new_setup_code() -> str:
    raw = "".join(secrets.choice(SETUP_ALPHABET) for _ in range(12))
    return "-".join(raw[i : i + 4] for i in range(0, 12, 4))


def normalize_setup_code(text: str) -> str:
    return text.replace("-", "").replace(" ", "").strip().upper()

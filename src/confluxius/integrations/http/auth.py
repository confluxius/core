"""HTTP login headers: parsing of `WWW-Authenticate`, Basic and Digest (RFC 7616).

Pure functions; the session state lives in the client."""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from urllib.parse import quote

from confluxius.plugin_api import Credentials

_HASHES = {"MD5": "md5", "SHA-256": "sha256"}
_TOKEN = re.compile(r'[^\s,="]+')


@dataclass(frozen=True, slots=True)
class Challenge:
    """What a server asks for with a 401. `qop` is "auth" or None (RFC 2069 form)."""

    scheme: str  # "basic" or "digest"
    realm: str = ""
    nonce: str = field(default="", repr=False)
    opaque: str | None = field(default=None, repr=False)
    algorithm: str = "MD5"
    qop: str | None = None
    stale: bool = False


def _parse_value(text: str, pos: int) -> tuple[str, int]:
    """Read a quoted string or a token starting at `pos`."""
    if pos < len(text) and text[pos] == '"':
        chars: list[str] = []
        pos += 1
        while pos < len(text) and text[pos] != '"':
            if text[pos] == "\\" and pos + 1 < len(text):
                pos += 1
            chars.append(text[pos])
            pos += 1
        return "".join(chars), pos + 1
    end = pos
    while end < len(text) and text[end] not in ", \t":
        end += 1
    return text[pos:end], end


def _skip_blanks(value: str, pos: int) -> int:
    while pos < len(value) and value[pos] in " \t":
        pos += 1
    return pos


def _challenges(value: str) -> list[tuple[str, dict[str, str]]]:
    """All challenges of one header value as (scheme, parameters), names lower case."""
    result: list[tuple[str, dict[str, str]]] = []
    pos = 0
    while pos < len(value):
        if value[pos] in " \t,":
            pos += 1
            continue
        found = _TOKEN.match(value, pos)
        if found is None:
            pos += 1
            continue
        token, pos = found.group(), found.end()
        ahead = _skip_blanks(value, pos)
        if ahead < len(value) and value[ahead] == "=":
            text, pos = _parse_value(value, _skip_blanks(value, ahead + 1))
            if result:
                result[-1][1][token.lower()] = text
        else:
            result.append((token.lower(), {}))
    return result


def _digest(params: dict[str, str]) -> Challenge | None:
    algorithm = params.get("algorithm", "MD5")
    if algorithm.upper().removesuffix("-SESS") not in _HASHES:
        return None
    qop = None
    if "qop" in params:
        if "auth" not in [item.strip().lower() for item in params["qop"].split(",")]:
            return None
        qop = "auth"
    return Challenge(
        scheme="digest",
        realm=params.get("realm", ""),
        nonce=params.get("nonce", ""),
        opaque=params.get("opaque"),
        algorithm=algorithm,
        qop=qop,
        stale=params.get("stale", "").lower() == "true",
    )


def parse_challenge(headers: Sequence[str]) -> Challenge | None:
    """The challenge to answer from all `WWW-Authenticate` values: the first usable
    Digest one, else the first Basic one, else None."""
    digest: Challenge | None = None
    basic: Challenge | None = None
    for value in headers:
        for scheme, params in _challenges(value):
            if scheme == "digest" and digest is None:
                digest = _digest(params)
            elif scheme == "basic" and basic is None:
                basic = Challenge(scheme="basic", realm=params.get("realm", ""))
    return digest or basic


def basic_header(credentials: Credentials) -> str:
    raw = f"{credentials.username}:{credentials.password.reveal()}".encode()
    return "Basic " + base64.b64encode(raw).decode("ascii")


def _quoted(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _username(name: str) -> str:
    """The user name of a Digest answer: quoted when ASCII, else as `username*` in UTF-8
    (RFC 7616, 3.4.4); a header is sent as latin-1 and must not carry other characters."""
    if name.isascii():
        return f"username={_quoted(name)}"
    return "username*=UTF-8''" + quote(name, safe="")


def digest_header(
    challenge: Challenge,
    credentials: Credentials,
    method: str,
    uri: str,
    nc: int,
    cnonce: str,
) -> str:
    """The `Authorization` value answering a Digest challenge (`nc` counts from 1)."""
    kind = challenge.algorithm.upper()
    base = kind.removesuffix("-SESS")
    sess = kind.endswith("-SESS")

    def digest(text: str) -> str:
        return hashlib.new(_HASHES[base], text.encode("utf-8"), usedforsecurity=False).hexdigest()

    ha1 = digest(f"{credentials.username}:{challenge.realm}:{credentials.password.reveal()}")
    if sess:
        ha1 = digest(f"{ha1}:{challenge.nonce}:{cnonce}")
    ha2 = digest(f"{method}:{uri}")
    count = f"{nc:08x}"
    if challenge.qop:
        response = digest(f"{ha1}:{challenge.nonce}:{count}:{cnonce}:{challenge.qop}:{ha2}")
    else:
        response = digest(f"{ha1}:{challenge.nonce}:{ha2}")
    parts = [
        _username(credentials.username),
        f"realm={_quoted(challenge.realm)}",
        f"nonce={_quoted(challenge.nonce)}",
        f"uri={_quoted(uri)}",
    ]
    if kind != "MD5":
        parts.append(f"algorithm={challenge.algorithm}")
    parts.append(f"response={_quoted(response)}")
    if challenge.opaque is not None:
        parts.append(f"opaque={_quoted(challenge.opaque)}")
    if challenge.qop:
        parts += [f"qop={challenge.qop}", f"nc={count}", f"cnonce={_quoted(cnonce)}"]
    elif sess:
        parts.append(f"cnonce={_quoted(cnonce)}")
    return "Digest " + ", ".join(parts)

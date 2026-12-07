"""What is sent to an InfluxDB and what its answer means.

How InfluxDB 1.8 and 2.7 report failures was recorded from real servers
(`tools/influx_probe.py`, `tests/fixtures/influxdb/`). Only 204 is success, and only an answer
that is known from those recordings says anything about single points. Everything else means:
wait and send again. The server's text never leaves this module: it can contain sent lines."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from confluxius.plugin_api import Secret

_MAX_RETRY_AFTER = 3600
_NO_SECRET = Secret("")


@dataclass(frozen=True, slots=True, kw_only=True)
class Target:
    version: int  # 1 or 2
    database: str = ""
    retention_policy: str = ""
    username: str = ""
    password: Secret = _NO_SECRET
    org: str = ""
    bucket: str = ""
    token: Secret = _NO_SECRET


def write_request(target: Target) -> tuple[str, dict[str, str], list[tuple[str, str]]]:
    """Path, query and headers of one write; the times of the lines are in milliseconds."""
    headers = [("Content-Type", "text/plain; charset=utf-8")]
    if target.version == 1:
        query = {"db": target.database, "precision": "ms"}
        if target.retention_policy:
            query["rp"] = target.retention_policy
        # as a header: in the address (u=, p=) the password would end up in the server's log
        if target.username:
            login = f"{target.username}:{target.password.reveal()}".encode()
            headers.append(("Authorization", "Basic " + base64.b64encode(login).decode("ascii")))
        return "/write", query, headers
    headers.append(("Authorization", f"Token {target.token.reveal()}"))
    query = {"org": target.org, "bucket": target.bucket, "precision": "ms"}
    return "/api/v2/write", query, headers


class Kind(StrEnum):
    OK = "ok"
    PARTIAL = "partial"  # the rest was written, `rejected` points were not
    REJECTED = "rejected"  # points were refused; which and how many is not known
    TOO_LARGE = "too_large"
    AUTH = "auth"
    UNKNOWN_TARGET = "unknown_target"  # no such database, bucket, organization or policy
    RETRY = "retry"


@dataclass(frozen=True, slots=True)
class Answer:
    kind: Kind
    cause: str  # our own word, never the server's text
    rejected: int = 0
    retry_after: float | None = None


@dataclass(frozen=True, slots=True)
class _Known:
    version: int
    status: int
    # matched at the start of the server's message, so that the words of a sent line that the
    # message quotes cannot name another cause
    pattern: re.Pattern[str]
    cause: str
    # True: it was read back that the rest was written, and the number in the first group
    # matched the missing points in every recording, also with two causes at once
    counted: bool = False


def _known(version: int, status: int, pattern: str, cause: str, counted: bool = False) -> _Known:
    return _Known(version, status, re.compile(pattern), cause, counted)


_V2_PARTIAL = "failure writing points to database: partial write: "

# a conflict is never counted: with two shard groups or a second cause the server reported
# fewer points than were missing; for a line it cannot read, version 1 says "dropped=0"
POINT_CAUSES = (
    _known(1, 400, "partial write: field type conflict: ", "type_conflict"),
    _known(
        1,
        400,
        r"partial write: points beyond retention policy dropped=([0-9]{1,9})\Z",
        "outside_retention",
        counted=True,
    ),
    _known(1, 400, "(?:partial write: )?unable to parse '", "unparsable"),
    _known(2, 422, _V2_PARTIAL + "field type conflict: ", "type_conflict"),
    _known(
        2,
        422,
        _V2_PARTIAL + r"dropped ([0-9]{1,9}) points outside retention policy of duration ",
        "outside_retention",
        counted=True,
    ),
    _known(2, 400, "unable to parse '", "unparsable"),
)
# answers about the target that do not come as 404
TARGET_PATTERNS = ((1, 500, re.compile("retention policy not found: ")),)


def classify(version: int, status: int, body: bytes, retry_after: str | None = None) -> Answer:
    wait = _seconds(retry_after)

    def answer(kind: Kind, cause: str, rejected: int = 0) -> Answer:
        return Answer(kind, cause, rejected, wait)

    if status == 204:
        return answer(Kind.OK, "")
    if status in (401, 403):
        return answer(Kind.AUTH, "auth")
    if status == 404:
        return answer(Kind.UNKNOWN_TARGET, "unknown_target")
    if status == 413:
        return answer(Kind.TOO_LARGE, "too_large")
    message = _message(version, body)
    for of_version, of_status, pattern in TARGET_PATTERNS:
        if (of_version, of_status) == (version, status) and pattern.match(message):
            return answer(Kind.UNKNOWN_TARGET, "unknown_target")
    known = _point_cause(version, status, message)
    if known is not None:
        return answer(*known)
    return answer(Kind.RETRY, f"status_{status}")


def _point_cause(version: int, status: int, message: str) -> tuple[Kind, str, int] | None:
    """The first of `POINT_CAUSES` the message matches: kind, cause and rejected points."""
    for known in POINT_CAUSES:
        if (known.version, known.status) != (version, status):
            continue
        found = known.pattern.match(message)
        if found is None:
            continue
        if known.counted and int(found[1]) > 0:
            return Kind.PARTIAL, known.cause, int(found[1])
        return Kind.REJECTED, known.cause, 0
    return None


# every answer of both recorded versions has a header of this kind
_MARKER = "x-influxdb-"
_CHECK_CAUSES = {403: "not_allowed"}


def check_problem(
    version: int,
    status: int,
    headers: Iterable[tuple[str, str]],
    body: bytes,
    *,
    login: bool,
) -> str | None:
    """What the answer to an empty write means: None (it takes what would be written) or one
    of `TARGET_PROBLEMS`. Without the marker of an InfluxDB another service may have
    answered, and nothing is claimed; `login`: whether a login was sent."""
    if not any(name.lower().startswith(_MARKER) for name, _value in headers):
        return "not_recognized"
    kind = classify(version, status, body).kind
    if kind is Kind.OK:
        return None
    if status == 401:
        return "auth_failed" if login else "auth_required"
    if kind is Kind.AUTH:
        return _CHECK_CAUSES.get(status, "not_recognized")
    # only with the server's own message: a path it does not know is a plain 404
    if kind is Kind.UNKNOWN_TARGET and _message(version, body):
        return "unknown_target"
    return "not_recognized"


def _message(version: int, body: bytes) -> str:
    """The server's message; "" if the body is not what this version sends."""
    try:
        document = json.loads(body)
    except (ValueError, RecursionError):
        return ""
    if not isinstance(document, dict):
        return ""
    message = document.get("error" if version == 1 else "message")
    return message if isinstance(message, str) else ""


def _seconds(text: str | None) -> float | None:
    """A Retry-After in whole seconds, at most an hour; a date or anything else: None."""
    if text is None or re.fullmatch(r"\d+", text.strip(), re.ASCII) is None:
        return None
    digits = text.strip().lstrip("0")
    if not digits:
        return None
    return float(_MAX_RETRY_AFTER if len(digits) > 6 else min(int(digits), _MAX_RETRY_AFTER))

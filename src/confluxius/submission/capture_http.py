"""Asks the addresses the user types, with GET only, and keeps the answers anonymised.

Redirects are not followed, nothing is guessed, and secrets are neither stored in the path nor
in an answer that repeats them."""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from confluxius.core.clock import Clock, within
from confluxius.core.netguard import check_target
from confluxius.integrations.http.client import HttpClient
from confluxius.plugin_api import CommunicationError, Credentials
from confluxius.submission.anonymize_data import anonymize_body, is_json
from confluxius.submission.link import CaptureError, DirectLink
from confluxius.submission.text import (
    IDENTIFIER,
    IPV4,
    LONG_NUMBER,
    MAC,
    REMOVED,
    mask_query,
    remove_words,
)
from confluxius.transports.tcp import TcpTransport

MAX_ADDRESSES = 5
MAX_BODY = 128 * 1024
SECONDS_PER_ADDRESS = 30.0
_URL_CHARACTERS = "!#$%&'()*+,-./:;=?@[]_~"


@dataclass(frozen=True, slots=True)
class Target:
    host: str
    port: int
    path: str  # with the query as typed


def parse_url(url: str) -> Target:
    """`http://host[:port]/path?query`; ValueError for anything else."""
    parts = urlsplit(url.strip())
    if parts.scheme == "https":
        raise ValueError("https is not supported yet")
    if parts.scheme != "http" or not parts.hostname:
        raise ValueError("the address must start with http:// and name a host")
    if "@" in parts.netloc:
        raise ValueError("no user name or password in the address; use --user")
    port = parts.port  # ValueError if it is not a port number
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return Target(parts.hostname, 80 if port is None else port, quote(path, safe=_URL_CHARACTERS))


def _stored_path(path: str, host: str) -> str:
    """Without the typed host and without keys or addresses that are part of the path."""
    path = remove_words(path, [host])
    for pattern in (MAC, IPV4, IDENTIFIER, LONG_NUMBER):
        path = pattern.sub(REMOVED, path)
    return path


def _peer(target: Target) -> str:
    host = f"[{target.host}]" if ":" in target.host else target.host
    return host if target.port == 80 else f"{host}:{target.port}"


def _secrets_of(credentials: Credentials | None) -> list[str]:
    if credentials is None:
        return []
    password = credentials.password.reveal()
    basic = base64.b64encode(f"{credentials.username}:{password}".encode()).decode()
    return [password, basic]


async def _ask(
    target: Target, address: str, clock: Clock, credentials: Credentials | None
) -> tuple[dict, bool]:
    """The response entry for one address, and whether its text can be vouched for."""
    path, secrets = mask_query(target.path)
    entry = {
        "path": _stored_path(path, target.host),
        "status": None,
        "content_type": "",
        "body": None,
        "error": None,
    }
    transport = TcpTransport(clock, address, target.port, on_demand=True)
    link = DirectLink(transport, peer=_peer(target), credentials=credentials, response_timeout=5.0)
    try:
        response = await within(clock, HttpClient(link).get(target.path), SECONDS_PER_ADDRESS)
    except TimeoutError:
        entry["error"] = "response_timeout"
        return entry, True
    except CommunicationError as error:
        if error.code == "frame_error" and error.params.get("reason") == "encoding":
            entry["error"] = "encoded"  # the device answered, with a page this cannot read
            return entry, True
        large = error.code == "response_too_large"
        entry["error"] = "too_large" if large else error.code
        return entry, True
    except ValueError:  # the address cannot be written into a request
        raise CaptureError("invalid_request") from None
    finally:
        await link.close()
    content_type = response.header("content-type") or ""
    entry["status"], entry["content_type"] = response.status, content_type
    if len(response.body) > MAX_BODY:
        entry["error"] = "too_large"
        return entry, True
    hidden = [*secrets, *_secrets_of(credentials)]
    body = anonymize_body(response.body, content_type, known=[target.host, *hidden])
    if body is None:
        entry["error"] = "not_text"
        return entry, True
    entry["body"] = remove_words(body, hidden)  # also where a secret came back as a number
    # in anything but JSON only addresses are recognised
    return entry, not body.strip() or is_json(body)


async def _from_this_machine(host: str, port: int) -> str:
    """For the command: run at the machine itself, so loopback is allowed."""
    return await check_target(host, port, allow_loopback=True)


async def capture_http(
    targets: Sequence[Target],
    *,
    clock: Clock,
    credentials: Credentials | None = None,
    check: Callable[[str, int], Awaitable[str]] | None = None,
) -> tuple[dict, str, list[str]]:
    """The data of a snapshot, its anonymisation state and what was replaced. `ToolError` for
    an address outside the home network, before anything is asked."""
    if len(targets) > MAX_ADDRESSES:
        raise CaptureError("too_many_addresses")
    check = check or _from_this_machine
    addresses = [await check(t.host, t.port) for t in targets]
    responses: list[dict] = []
    vouched = True
    for target, address in zip(targets, addresses, strict=True):
        entry, checked = await _ask(target, address, clock, credentials)
        responses.append(entry)
        vouched = vouched and checked
    if all(
        entry["status"] is None and entry["error"] not in ("too_large", "encoded")
        for entry in responses
    ):
        unreachable = all(entry["error"] == "resource_unavailable" for entry in responses)
        raise CaptureError("unreachable" if unreachable else "no_answer")
    statuses = [entry["status"] for entry in responses if entry["status"] is not None]
    if statuses and all(status >= 400 for status in statuses):  # the device answered, with no data
        refused = any(status in (401, 403) for status in statuses)
        raise CaptureError("login_refused" if refused else "all_rejected")
    secret = any(mask_query(target.path)[1] for target in targets) or credentials is not None
    data = {"responses": responses}
    return data, "checked" if vouched else "unchecked", ["credentials"] if secret else []

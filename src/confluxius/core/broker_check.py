"""One login at a broker and a goodbye: the connection test of an export target.

It sends CONNECT and DISCONNECT and nothing else: no publication, no status topic and no Last
Will, so that testing an address changes nothing at the broker."""

from __future__ import annotations

import logging
import secrets

from confluxius.core.clock import Clock, within
from confluxius.core.transport import Transport
from confluxius.plugin_api import BrokerProtocol, CommunicationError, Connected, Refused

log = logging.getLogger(__name__)

CLIENT_ID_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"
_BAD_LOGIN = (4, 5)  # CONNACK: bad user name or password, not authorized
_CLOSE_SECONDS = 1.0


def generate_client_id() -> str:
    """ "confluxius" + 13 random characters: 23 characters of [0-9a-z], as strict brokers
    require (decision D7)."""
    return "confluxius" + "".join(secrets.choice(CLIENT_ID_ALPHABET) for _ in range(13))


async def check_broker(
    transport: Transport,
    protocol: BrokerProtocol,
    clock: Clock,
    timeout: float,
    *,
    had_credentials: bool,
) -> str | None:
    """None: the broker took the login. Otherwise `unreachable`, `auth_required`,
    `auth_failed`, `refused` or `not_a_broker`; `had_credentials` tells the two login
    answers apart. The transport is closed on every path."""
    try:
        try:
            await transport.open()
        except OSError:  # a timeout and a failed name lookup are ones too
            return "unreachable"
        try:
            reason = await within(clock, _login(transport, protocol, timeout), timeout)
        except (OSError, CommunicationError):
            return "not_a_broker"  # silent, hung up before the answer, or something else
        except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
            log.error("broker check: the protocol failed: %s", type(error).__name__)
            return "not_a_broker"
    finally:
        await transport.close(_CLOSE_SECONDS)
    if reason is None:
        return None
    if reason in _BAD_LOGIN:
        return "auth_failed" if had_credentials else "auth_required"
    return "refused"


async def _login(transport: Transport, protocol: BrokerProtocol, timeout: float) -> int | None:
    """None after an accepted login (the goodbye is sent), else the return code."""
    await transport.write(protocol.connect())
    while True:
        for event in protocol.receive(await transport.read_some(timeout)):
            if isinstance(event, Refused):
                return event.reason
            if isinstance(event, Connected):
                await transport.write(protocol.disconnect())
                return None

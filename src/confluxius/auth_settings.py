"""The settings of the access control, read from the validated `auth` and `web` sections."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AuthSettings:
    session_hours: float
    allowed_hosts: tuple[str, ...]

    @classmethod
    def from_settings(cls, raw_auth: Mapping, raw_web: Mapping) -> AuthSettings:
        return cls(
            session_hours=raw_auth["session_hours"],
            allowed_hosts=tuple(host.lower() for host in raw_web["allowed_hosts"]),
        )

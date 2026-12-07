"""Value types of the HTTP protocol adapter: credentials and a complete response."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from confluxius.plugin_api.schema import Secret


@dataclass(frozen=True, slots=True)
class Credentials:
    """User name and password of a resource; neither appears in `repr`."""

    username: str
    password: Secret

    def __repr__(self) -> str:
        return "Credentials(***)"


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """A complete HTTP response. Header names are lower case, in the order received."""

    status: int
    reason: str
    headers: tuple[tuple[str, str], ...] = field(repr=False)
    body: bytes = field(repr=False)

    def header(self, name: str) -> str | None:
        """The first header line with this name (any letter case), or None."""
        values = self.header_values(name)
        return values[0] if values else None

    def header_values(self, name: str) -> tuple[str, ...]:
        """All header lines with this name (any letter case), in the order received."""
        wanted = name.lower()
        return tuple(value for key, value in self.headers if key == wanted)

    def json(self) -> object:
        """The body parsed as JSON; raises ValueError if it is not valid JSON."""
        return json.loads(self.body)

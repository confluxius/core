"""Point reader of JSON devices: one GET per target, points picked by their dotted path."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from confluxius.integrations.http.client import HttpClient
from confluxius.plugin_api import CommunicationError, PointAddress, ReadRequest
from confluxius.plugin_api.reading import Raw

MAX_DEPTH = 64


def _reject_constant(_: str) -> Any:
    raise ValueError("not a JSON number")


def _too_deep(document: Any) -> bool:
    """Whether containers nest deeper than MAX_DEPTH (checked without recursion)."""
    stack: list[tuple[Any, int]] = [(document, 0)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, dict):
            children: Sequence[Any] = list(node.values())
        elif isinstance(node, list):
            children = node
        else:
            continue
        if depth + 1 > MAX_DEPTH:
            return True
        stack.extend((child, depth + 1) for child in children)
    return False


def _parse(body: bytes) -> Any:
    failed = False
    document: Any = None
    try:
        document = json.loads(body, parse_float=Decimal, parse_constant=_reject_constant)
    except (ValueError, RecursionError):  # includes bad UTF-8 and over-long integers
        failed = True
    if failed or _too_deep(document):
        raise CommunicationError("frame_error")
    return document


_MISSING = object()


def _lookup(document: Any, path: str) -> Any:
    node = document
    for segment in path.split("."):
        if isinstance(node, list):
            if not segment.isascii() or not segment.isdigit() or int(segment) >= len(node):
                return _MISSING
            node = node[int(segment)]
        elif isinstance(node, dict):
            if segment not in node:
                return _MISSING
            node = node[segment]
        else:
            return _MISSING
    return node


class PathReader:
    addressing = "path"

    def plan(
        self, addresses: Sequence[PointAddress], options: Mapping[str, Any]
    ) -> list[ReadRequest]:
        groups: dict[str, dict[str, str]] = {}
        for item in addresses:
            target = item.address.get("request") or options.get("request")
            if not target:
                raise ValueError("no_request")
            groups.setdefault(target, {})[item.point] = item.address["path"]
        return [
            ReadRequest(
                key=target,
                points=tuple(paths),
                data={"target": target, "paths": paths},
            )
            for target, paths in groups.items()
        ]

    async def read(self, client: HttpClient, request: ReadRequest) -> Mapping[str, Raw]:
        response = await client.get(request.data["target"])
        if response.status == 401:
            raise CommunicationError("auth_failed" if client.has_credentials else "auth_required")
        if response.status != 200:
            raise CommunicationError("device_exception")
        document = _parse(response.body)
        result: dict[str, Raw] = {}
        for point, path in request.data["paths"].items():
            value = _lookup(document, path)
            if value is _MISSING or isinstance(value, dict | list):
                continue  # an object or list is no point value: absent like a missing path
            result[point] = value
        return result

"""The routes of the capture for a missing device: capture, check, preview and discard. All of them are
for the operator (see `POLICY`); the work and the checks are in `submission_service`."""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from confluxius.core.tool_errors import ToolError

API_PREFIX = "/api/v1"
MAX_BODY = 64 * 1024
STATUS = {
    "setup_busy": 409,
    "port_busy": 409,
    "too_many_snapshots": 409,
    "connection_differs": 409,
    "unknown_draft": 404,
    "file_too_large": 413,
    "resource_unavailable": 503,
    "timeout": 504,
}  # every other refusal is about what was sent or what was found there: 422
_DRAFT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class SubmissionApi(Protocol):
    async def capture(self, body: object) -> dict[str, Any]: ...

    async def check(self, body: object) -> dict[str, Any]: ...

    def preview(self, body: object) -> dict[str, Any]: ...

    def discard(self, draft_id: str) -> None: ...


async def _body(request: Request) -> object:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY:
        raise ToolError("invalid_parameter")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BODY:
            raise ToolError("invalid_parameter")
    try:
        return json.loads(bytes(data))
    except (ValueError, RecursionError):
        raise ToolError("invalid_parameter") from None


def build_submission_routes(
    api: SubmissionApi | None, error: Callable[..., JSONResponse]
) -> list[Route]:
    def guarded(handler: Callable[[Request, SubmissionApi], Awaitable[Response]]):
        async def run(request: Request) -> Response:
            if api is None:
                return error("setup_unavailable", 503)
            try:
                return await handler(request, api)
            except ToolError as refused:
                params = {"name": "body"} if refused.code == "invalid_parameter" else {}
                return error(refused.code, STATUS.get(refused.code, 422), **params)

        return run

    async def capture(request: Request, service: SubmissionApi) -> Response:
        return JSONResponse(await service.capture(await _body(request)))

    async def check(request: Request, service: SubmissionApi) -> Response:
        return JSONResponse(await service.check(await _body(request)))

    async def preview(request: Request, service: SubmissionApi) -> Response:
        return JSONResponse(service.preview(await _body(request)))

    async def discard(request: Request, service: SubmissionApi) -> Response:
        draft_id = request.path_params["draft"]
        if not _DRAFT_ID.fullmatch(draft_id):
            raise ToolError("unknown_draft")
        service.discard(draft_id)
        return Response(status_code=204)

    base = f"{API_PREFIX}/setup/submission"
    return [
        Route(f"{base}/capture", guarded(capture), methods=["POST"]),
        Route(f"{base}/check", guarded(check), methods=["POST"]),
        Route(f"{base}/preview", guarded(preview), methods=["POST"]),
        Route(f"{base}/{{draft}}", guarded(discard), methods=["DELETE"]),
    ]

"""The refusals of the system tools (port list, passive listen); shared by the service and the
web routes."""

from __future__ import annotations


class ToolError(Exception):
    """`code` is the API error code, such as listen_busy, unknown_port or invalid_parameter."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code

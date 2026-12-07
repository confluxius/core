"""Port list and passive listening for the status API (phase 8c-2).

Both only read: the list asks the system which serial ports exist, and listening opens one port
that no resource uses and reads what a meter sends there. Nothing is written to a device or to
the configuration. The device name must be one of the listed ports, so the API never opens an
arbitrary path, and only one listen runs at a time."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Mapping
from dataclasses import asdict
from typing import Any

from confluxius.core.clock import Clock, within
from confluxius.core.tool_errors import ToolError
from confluxius.listen import PROBE_ORDER, ListenError, listen
from confluxius.platform.ports import list_system_ports

__all__ = ["DEFAULT_SECONDS", "MAX_TOTAL_SECONDS", "SystemToolsService", "ToolError"]

DEFAULT_SECONDS = 4.0  # per setting, as `--listen-seconds`
MAX_TOTAL_SECONDS = 120.0  # over all settings, including opening and closing
OPEN_CLOSE_SECONDS = 3.0  # room per setting for opening the port and closing it again
_BY_RESOURCE = "resource:"  # how `SerialPort.busy` names the resource that has a port


class SystemToolsService:
    def __init__(
        self,
        configured: Callable[[], Mapping[str, str]],
        clock: Clock,
        *,
        ports: Callable[[Mapping[str, str]], list] = list_system_ports,
        listener: Callable[..., Any] = listen,
        blocked: Callable[[], bool] = lambda: False,
        adapter_of: Callable[[str], str | None] = lambda resource_id: None,
    ) -> None:
        self._configured = configured
        self._clock = clock
        self._ports = ports
        self._listener = listener
        self._blocked = blocked  # another job (the connection test) holds the ports
        self._adapter_of = adapter_of  # the adapter of a resource: tells a shared bus from a stream
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    async def _listed(self) -> list:
        configured = dict(self._configured())
        return await asyncio.to_thread(self._ports, configured)

    async def ports(self) -> list[dict[str, Any]]:
        shown = []
        for port in await self._listed():
            item = asdict(port)
            busy = port.busy or ""
            # a port that a resource holds names that resource's adapter (None otherwise)
            item["busy_adapter"] = (
                self._adapter_of(busy.removeprefix(_BY_RESOURCE))
                if busy.startswith(_BY_RESOURCE)
                else None
            )
            shown.append(item)
        return shown

    async def listen(self, device: str, seconds: float | None) -> dict[str, Any]:
        per_setting = DEFAULT_SECONDS if seconds is None else seconds
        if isinstance(per_setting, bool) or not isinstance(per_setting, int | float):
            raise ToolError("invalid_parameter")
        try:
            per_setting = float(per_setting)
        except OverflowError:
            raise ToolError("invalid_parameter") from None
        if (
            not math.isfinite(per_setting)
            or per_setting <= 0
            or len(PROBE_ORDER) * (per_setting + OPEN_CLOSE_SECONDS) > MAX_TOTAL_SECONDS
        ):
            raise ToolError("invalid_parameter")
        if self._running or self._blocked():
            raise ToolError("listen_busy")
        self._running = True
        try:
            known = {
                name: port for port in await self._listed() for name in (port.device, port.path)
            }
            port = known.get(device)
            if port is None:
                raise ToolError("unknown_port")
            if port.busy is not None and port.busy.startswith(_BY_RESOURCE):
                raise ToolError("port_configured")
            try:
                return await within(
                    self._clock,
                    self._listener(
                        device,
                        seconds=per_setting,
                        clock=self._clock,
                        configured=dict(self._configured()),
                    ),
                    MAX_TOTAL_SECONDS,
                )
            except ListenError as error:
                raise ToolError(error.code) from None
            except TimeoutError:
                raise ToolError("timeout") from None
        finally:
            self._running = False

"""Modbus point writer: one write per call, function chosen by table and data shape."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from confluxius.plugin_api import CommunicationError, WriteRefused

_REJECTIONS = {
    1: "device_rejected_function",
    2: "device_rejected_address",
    3: "device_rejected_value",
}


def _refusal(error: CommunicationError) -> WriteRefused | None:
    """The refusal for an exception answer the device surely did not act on, else `None`."""
    if error.code != "device_exception":
        return None
    code = _REJECTIONS.get(error.params.get("exception"))
    return WriteRefused(code) if code else None


class ModbusWriter:
    """Point writer (`PointWriter` of the plugin API): the table decides the function, the
    number of words comes from `data` alone."""

    addressing = "register"

    async def write(
        self, client: Any, address: Mapping[str, Any], data: tuple[int, ...] | bool
    ) -> None:
        """Write `data` at `address["address"]`; `ValueError` before anything is sent if the
        table cannot take that kind of data; `WriteRefused` if the device refused surely."""
        table = address.get("table", "holding")
        target = address["address"]
        if isinstance(data, bool):
            if table != "coil":
                raise ValueError("write_table_mismatch")
            action = client.write_coil(target, data)
        elif table != "holding" or not data:
            raise ValueError("write_table_mismatch")
        elif len(data) == 1:
            action = client.write_register(target, data[0])
        else:
            action = client.write_registers(target, data)
        try:
            await action
        except CommunicationError as error:
            refusal = _refusal(error)
            if refusal is None:
                raise
            raise refusal from error

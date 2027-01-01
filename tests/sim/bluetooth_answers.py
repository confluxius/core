"""What two kinds of battery answer over Bluetooth."""

import struct

from confluxius.plugin_api import CRC16_MODBUS

# recorded at the device
POWER_QUEEN = bytes.fromhex(
    "000065019355aa0094650000de660000dc0cdb0cdc0cdc0cdc0cdc0cdb0cdc0c"
    "00000000000000000000000000000000000000000d000d000e00000000005e0e"
    "9828000000000000000000000000000000000000000000000000230067000000"
    "e90000009d5c000033"
)


def _hysincere() -> bytes:
    """Built from the description of the registers: 62 of them with a check sum."""
    registers = [0] * 62
    registers[:8] = [3286] * 8
    registers[32:34] = [54, 55]
    registers[40:43] = [263, 29893, 381]
    registers[49:51] = [8, 2]
    body = bytes.fromhex("d2037c") + struct.pack(">62H", *registers)
    return body + CRC16_MODBUS.compute(body).to_bytes(2, "little")


HYSINCERE = _hysincere()

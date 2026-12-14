"""The Carlo Gavazzi plugin reads an EM24 E1 through the platform: the 32-bit integers with the low
word first, the scale of each value, signed values, and only registers the document names. The
simulated meter answers like the real one: register 11 holds the identification code only in a
request of one register, a longer request gives the voltage L3-L1 there."""

import struct
from decimal import Decimal

from test_kostal_reading import RecordingSlave

from confluxius.plugin_api.vocabulary import Quality
from tests.sim.profile_reading import read_with_the_app

CODE = 1648  # EM24DINAV23XE1X
DOCUMENTED = range(82)  # 0x0000 .. 0x0051 without a gap (2.3.1)
FIRMWARE = 770  # 0x0302


def low_first(value):
    """The two registers of a signed 32-bit value, the low word first."""
    raw = value & 0xFFFFFFFF
    return [raw & 0xFFFF, raw >> 16]


def s16(value):
    return value & 0xFFFF


class Em24Slave(RecordingSlave):
    def __init__(self, registers):
        holding = dict.fromkeys(DOCUMENTED, 0)
        holding.update(registers)
        holding[FIRMWARE] = 0x101E
        super().__init__(1, holding=holding, inputs={11: CODE})
        self.asked = []

    def handle(self, pdu):
        function, start, count = pdu[0], *struct.unpack(">HH", pdu[1:5])
        self.asked.append((function, start, count))
        if function in (3, 4) and (start, count) == (11, 1):
            return bytes((function, 2)) + struct.pack(">H", CODE)
        return super().handle(pdu)


def words(**values):
    """Register -> word for 32-bit values given as {address: integer}."""
    out = {}
    for address, value in values.items():
        first, second = low_first(value)
        out[int(address[1:])] = first
        out[int(address[1:]) + 1] = second
    return out


# the values of a user's meter (13.12.2026), a large counter, an export on L2, a leading PF
REAL = {
    # 226.6 / 227.4 / 227.8 V, 0.447 / 0.249 / 2.023 A, 39.3 / -120.5 / 429.3 W, 348.1 W in total,
    # 123456.7 kWh imported, 4.2 kWh exported
    **words(r0=2266, r2=2274, r4=2278, r12=447, r14=249, r16=2023),
    **words(r18=393, r20=-1205, r22=4293, r40=3481, r52=1234567, r78=42),
    46: s16(-950),  # -0.950
    51: 500,  # 50.0 Hz
}
EXPECTED = {
    "voltage_l1": Decimal("226.6"),
    "voltage_l2": Decimal("227.4"),
    "voltage_l3": Decimal("227.8"),
    "current_l1": Decimal("0.447"),
    "current_l2": Decimal("0.249"),
    "current_l3": Decimal("2.023"),
    "active_power_l1": Decimal("39.3"),
    "active_power_l2": Decimal("-120.5"),
    "active_power_l3": Decimal("429.3"),
    "active_power": Decimal("348.1"),
    "energy_import": Decimal("123456.7"),
    "energy_export": Decimal("4.2"),
    "power_factor_l1": Decimal("-0.95"),
    "frequency": Decimal(50),
}


def values_of(found):
    return {name: value for name, (_, value) in found.items()}


def test_the_values_are_read_scaled_signed_and_with_the_low_word_first(tmp_path):
    slave = Em24Slave(REAL)
    found = read_with_the_app(tmp_path, "carlo_gavazzi", "em24_e1", slave, tuple(EXPECTED))
    assert values_of(found) == EXPECTED
    assert slave.refused == []


def test_a_meter_without_load_gives_zeros_that_are_values_not_gaps(tmp_path):
    slave = Em24Slave({51: 500})  # all zero but the frequency
    names = (
        "voltage_l1",
        "current_l1",
        "active_power",
        "power_factor",
        "energy_import",
        "energy_export",
    )
    found = read_with_the_app(tmp_path, "carlo_gavazzi", "em24_e1", slave, names)
    assert {name: quality for name, (quality, _) in found.items()} == dict.fromkeys(
        names, Quality.VALID
    )
    assert all(value == 0 for value in values_of(found).values())


def test_only_documented_registers_are_asked_and_the_code_alone(tmp_path):
    slave = Em24Slave(REAL)
    read_with_the_app(tmp_path, "carlo_gavazzi", "em24_e1", slave, ("active_power",))
    assert (4, 11, 1) in slave.asked  # the code, in a request of its own
    for function, start, count in slave.asked:
        inside = start + count <= len(DOCUMENTED) or (start, count) == (FIRMWARE, 1)
        assert inside, (function, start, count)
        if function == 4:
            assert (start, count) == (11, 1)

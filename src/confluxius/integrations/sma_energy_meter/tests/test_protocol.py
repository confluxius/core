from __future__ import annotations

from decimal import Decimal

from packets import build_packet

from confluxius.integrations.sma_energy_meter.protocol import CHANNELS, Telegram, parse

SERIAL = 1900000001


def test_parse_reads_header_and_values():
    t = parse(build_packet(SERIAL, {(1, 4): 3205, (1, 8): 36_000_000, (32, 4): 230_100}))
    assert (t.serial, t.firmware) == (SERIAL, "2.3.4.R")
    assert t.susy_id == 349
    assert t.ticker_ms == 3_451_005
    assert t.values["import_power"] == Decimal("320.5")
    assert t.values["import_energy"] == Decimal(10)
    assert t.values["l1_voltage"] == Decimal("230.1")
    assert "frequency" not in t.values


def test_parse_drops_inverter_and_garbage():
    assert parse(build_packet(SERIAL, {}, protocol=0x6065)) is None
    assert parse(b"") is None and parse(b"SMA\0") is None and parse(b"XXXX" + bytes(60)) is None
    good = build_packet(SERIAL, {(1, 4): 1})
    assert isinstance(parse(good), Telegram)
    for cut in range(len(good)):
        assert parse(good[:cut]) is None


def test_parse_skips_unknown_channels():
    t = parse(build_packet(SERIAL, {(99, 4): 5, (2, 4): 10}))
    assert dict(t.values) == {"export_power": Decimal(1)}


def test_every_channel_scales_by_its_unit():
    raw = {key: 1_000_000 for key in CHANNELS}
    t = parse(build_packet(SERIAL, raw))
    assert len(t.values) == len(CHANNELS)
    for channel in CHANNELS.values():
        assert t.values[channel.point] == Decimal(1_000_000) / channel.scale
    assert t.values["export_energy"] == Decimal(1_000_000) / Decimal(3_600_000)
    assert t.values["l3_current"] == Decimal(1000)
    assert t.values["frequency"] == Decimal(1000)


def test_channel_table_follows_the_phase_offsets():
    assert CHANNELS[(1, 4)].point == "import_power" and not CHANNELS[(1, 4)].counter
    assert CHANNELS[(2, 8)].point == "export_energy" and CHANNELS[(2, 8)].counter
    assert CHANNELS[(14, 4)].unit == "Hz"
    for phase in (1, 2, 3):
        base = 20 * phase
        assert CHANNELS[(base + 11, 4)].point == f"l{phase}_current"
        assert CHANNELS[(base + 12, 4)].point == f"l{phase}_voltage"
        assert CHANNELS[(base + 13, 4)].point == f"l{phase}_power_factor"
        assert CHANNELS[(base + 1, 4)].point == f"l{phase}_import_power"
        assert CHANNELS[(base + 2, 4)].point == f"l{phase}_export_power"


def test_parse_reads_an_empty_packet_and_a_missing_firmware():
    t = parse(build_packet(1900000002, {}, firmware=b"", susy_id=372))
    assert (t.serial, t.susy_id, dict(t.values), t.firmware) == (1900000002, 372, {}, "")


def test_parse_reads_measuring_channel_0_and_1_alike():
    channels = {(1, 4): 5, (1, 8): 7_200_000, (32, 4): 230_000}
    zero = parse(build_packet(SERIAL, channels, channel=0))
    one = parse(build_packet(SERIAL, channels, channel=1))
    assert zero.values == one.values and len(zero.values) == 3


def test_parse_skips_a_value_on_another_measuring_channel():
    t = parse(build_packet(SERIAL, {(1, 4): 5}, channel=2))
    assert isinstance(t, Telegram) and dict(t.values) == {} and t.firmware == "2.3.4.R"


def test_parse_rejects_damaged_framing():
    good = bytearray(build_packet(SERIAL, {(1, 4): 5}))
    bad_end = bytes(good[:-1]) + b"\x01"
    assert parse(bad_end) is None
    too_long = bytearray(good)
    too_long[12:14] = (len(good)).to_bytes(2, "big")  # declared length runs past the datagram
    assert parse(bytes(too_long)) is None
    unknown_type = bytearray(good)
    unknown_type[30] = 5  # a type whose size is unknown
    assert parse(bytes(unknown_type)) is None


def test_parse_accepts_trailing_bytes_after_the_end_tag():
    good = build_packet(SERIAL, {(1, 4): 5})
    assert parse(good + b"\x00\x00") is not None


def test_parse_reads_the_documented_values_of_an_old_meter():
    # SUSy-ID 270 and the channel list of the manufacturer's document: no frequency and no
    # power factor per phase; the energy counters per phase are sent but not read
    channels = {(13, 4): 998}
    for base in (0, 20, 40, 60):
        for index in (1, 2, 3, 4, 9, 10):
            channels[(base + index, 4)] = 1000 + base + index
            channels[(base + index, 8)] = 3_600_000 * (base + index)
    for base in (20, 40, 60):
        channels[(base + 11, 4)] = 1500
        channels[(base + 12, 4)] = 230_100
    t = parse(build_packet(SERIAL, channels, susy_id=270, firmware=b"\x01\x02\x04R"))
    assert (t.susy_id, t.serial, t.firmware) == (270, SERIAL, "1.2.4.R")
    missing = {"frequency", "l1_power_factor", "l2_power_factor", "l3_power_factor"}
    assert set(t.values) == {channel.point for channel in CHANNELS.values()} - missing
    assert t.values["import_power"] == Decimal("100.1")
    assert t.values["export_energy"] == Decimal(2)
    assert t.values["power_factor"] == Decimal("0.998")
    assert t.values["l3_export_power"] == Decimal("106.2")
    assert t.values["l3_voltage"] == Decimal("230.1")

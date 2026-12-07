from decimal import Decimal

import pytest

from confluxius.integrations.influxdb_export.format import Packet, encode
from confluxius.plugin_api import DeviceInfo, EntityInfo, HistoryRow, Quality

AT = 1795780800000
DEVICE = DeviceInfo(uid="d", name="WR Dach")


def row(
    value,
    *,
    unit="W",
    cls="power",
    entity_id="sensor.wr_dach_power",
    ts=AT,
    quality=Quality.VALID,
):
    entity = EntityInfo(
        entity_uid="sim/a/power",
        entity_id=entity_id,
        name="Leistung",
        entity_type="sensor",
        measurement_class=cls,
        unit=unit,
        value_behavior="measurement",
        device=DEVICE,
    )
    return HistoryRow(entity, ts, value, quality)


def sent(packet):
    return packet.body, packet.lines, packet.refused


def line(value, **kwargs):
    return encode([row(value, **kwargs)]).body.decode()


def test_a_number_is_a_float_field_with_millisecond_time():
    packet = encode([row(Decimal("1234.5"))])

    assert sent(packet) == (
        b"power,entity=sensor.wr_dach_power,unit=W value=1234.5 1795780800000",
        1,
        0,
    )


@pytest.mark.parametrize(
    ("value", "field"),
    [
        (Decimal(5), "value=5"),
        (Decimal("1E+3"), "value=1000"),
        (Decimal("-0.5"), "value=-0.5"),
        (True, "state=true"),
        (False, "state=false"),
        ('a "b" \\c', 'text="a \\"b\\" \\\\c"'),
        ("ends\\", 'text="ends\\\\"'),
        ("", 'text=""'),
        ("x,y =z", 'text="x,y =z"'),
        # a quoted field may hold line breaks; InfluxDB OSS 1.8 and 2.7 keep them unchanged
        ("two\nlines", 'text="two\nlines"'),
        ("windows\r\nbreak", 'text="windows\r\nbreak"'),
        ("alone\rreturn", 'text="alone\rreturn"'),
        # the quote is escaped, so what follows the break stays part of the text
        ('x"\nother,entity=e value=1 5\n#', 'text="x\\"\nother,entity=e value=1 5\n#"'),
    ],
)
def test_fields(value, field):
    assert line(value) == f"power,entity=sensor.wr_dach_power,unit=W {field} {AT}"


def test_a_computed_number_is_rounded_like_in_the_other_exports():
    assert " value=0.333333333333 " in line(Decimal(1) / Decimal(3))


@pytest.mark.parametrize("value", ["1E-999999", "-1E-500", "0E-999999"])
def test_a_number_too_small_for_a_float_is_a_short_zero(value):
    # InfluxDB stores such a number as 0; written out it could be a million characters
    assert line(Decimal(value)) == f"power,entity=sensor.wr_dach_power,unit=W value=0 {AT}"


def test_tags_and_measurement_are_escaped():
    text = line(Decimal(1), unit="m³ / h,=", cls="my class,x")

    assert text.startswith(
        "my\\ class\\,x,entity=sensor.wr_dach_power,unit=m³\\ /\\ h\\,\\= value=1 "
    )


@pytest.mark.parametrize("unit", [None, ""])
def test_without_a_unit_there_is_no_unit_tag(unit):
    assert line(Decimal(1), unit=unit) == f"power,entity=sensor.wr_dach_power value=1 {AT}"


def test_an_empty_measurement_class_is_other():
    assert line(Decimal(1), cls="").startswith("other,entity=")


def test_a_backslash_inside_a_tag_goes_out_as_it_is():
    assert ",unit=a\\b " in line(Decimal(1), unit="a\\b")


@pytest.mark.parametrize(
    "bad",
    [
        row(Decimal("NaN")),
        row(Decimal("sNaN")),
        row(Decimal("Infinity")),
        row(Decimal("1E+400")),
        row(Decimal("1E+999999")),
        row(Decimal("-1E+999999")),
        row("x" * 65537),
        row("ü" * 32769),
        row(Decimal(1), unit="a\nb"),
        row(Decimal(1), unit="ends\\"),
        row(Decimal(1), cls="a\nb"),
        row(Decimal(1), cls="ends\\"),
        row("\ud800"),
        row(Decimal(1), unit="\ud800"),
    ],
)
def test_a_value_that_cannot_be_sent_is_refused_and_the_rest_goes_out(bad):
    packet = encode([row(Decimal(1)), bad, row(Decimal(2))])

    assert (packet.lines, packet.refused, packet.body.count(b"\n")) == (2, 1, 1)


def test_a_text_of_exactly_64_kib_goes_out():
    assert encode([row("x" * 65536)]).lines == 1


@pytest.mark.parametrize("quality", [q for q in Quality if q is not Quality.VALID])
def test_only_valid_values_are_written_and_the_others_are_not_refused(quality):
    assert sent(encode([row(Decimal(1), quality=quality)])) == (b"", 0, 0)


def test_a_row_without_a_value_is_left_out():
    assert sent(encode([row(None)])) == (b"", 0, 0)


def test_nothing_to_send_is_an_empty_packet():
    assert encode([]) == Packet(b"", 0, 0)


def test_the_packet_names_its_values_and_their_times():
    packet = encode(
        [
            row(Decimal(1), entity_id="sensor.a", ts=AT + 5),
            row(Decimal(2), entity_id="sensor.b", ts=AT),
            row(Decimal("Infinity"), entity_id="sensor.c", ts=AT + 99),  # refused: not in it
        ]
    )

    assert packet.entities == frozenset({"sensor.a", "sensor.b"})
    assert (packet.times_ms, encode([]).times_ms) == ((AT + 5, AT), ())

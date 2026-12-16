"""The outputs API tells the limits of each writable value."""

import asyncio
from decimal import Decimal

from control_fixtures import control_env
from test_outputs_api import outputs_service

from confluxius.outputs_service import limits_of
from confluxius.plugin_api import WritePoint


def test_the_limits_of_a_point_with_a_step_and_a_unit():
    point = WritePoint(point="p", minimum=Decimal(0), maximum=Decimal(5000), step=Decimal(100))

    assert limits_of(point, "W") == {
        "minimum": "0",
        "maximum": "5000",
        "step": "100",
        "values": [],
        "unit": "W",
    }


def test_a_point_with_allowed_values_and_without_step_or_unit():
    point = WritePoint(
        point="p",
        minimum=Decimal(0),
        maximum=Decimal("2.5"),
        values=(Decimal(0), Decimal("1.5"), Decimal("2.5")),
    )

    assert limits_of(point, None) == {
        "minimum": "0",
        "maximum": "2.5",
        "step": None,
        "values": ["0", "1.5", "2.5"],
        "unit": None,
    }


def test_each_writable_value_of_a_listed_output_has_limits(tmp_path):
    async def run():
        async with control_env(tmp_path, ("SN1", "accept")) as env:
            reply = await outputs_service(env).list()
            return [value for item in reply["items"] for value in item["values"]]

    values = asyncio.run(run())

    assert values
    assert values[0]["limits"] == {
        "minimum": "0",
        "maximum": "5000",
        "step": "100",
        "values": [],
        "unit": "W",
    }


def test_the_numbers_are_plain_text_without_trailing_zeros_or_exponent():
    point = WritePoint(
        point="p",
        minimum=Decimal("0.50"),
        maximum=Decimal("1E+3"),
        step=Decimal("1.0"),
        values=(Decimal("1.0"), Decimal("2.50")),
    )

    assert limits_of(point, None) == {
        "minimum": "0.5",
        "maximum": "1000",
        "step": "1",
        "values": ["1", "2.5"],
        "unit": None,
    }

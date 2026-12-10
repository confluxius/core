"""The connection test of the wizard for a Daly BMS behind a UART network bridge: the number of
cells the BMS reports decides which cells the test shows, a typed-in number takes precedence."""

import asyncio

from test_daly_reading import CELLS_MV, DATA
from test_setup_network import service_of
from test_shelly_end_to_end import free_port

from confluxius.simulator.daly import DalyBms, serve_daly_tcp


def draft(port, **settings):
    return {
        "plugin": "daly_bms",
        "resource": {"kind": "tcp", "host": "127.0.0.1", "port": port, "mode": "uart_over_tcp"},
        "settings": {"interval_seconds": 5, **settings},
        "profile": "bms",
        "variant": "tcp",
    }


async def against(port, body, tmp_path):
    server = await serve_daly_tcp(DalyBms(DATA, CELLS_MV), "127.0.0.1", port)
    try:
        return await service_of(tmp_path).test(body)
    finally:
        server.close()
        await server.wait_closed()


def test_the_test_shows_the_typed_in_cells_and_no_more(tmp_path):
    port = free_port()
    answer = asyncio.run(against(port, draft(port, cells=4), tmp_path))
    assert answer["ok"] is True and answer["problem"] is None
    points = {row["point"] for row in answer["entities"]}
    assert {"voltage", "cell_1", "cell_4"} <= points
    assert "cell_5" not in points


def test_without_a_typed_in_number_the_test_shows_the_cells_the_bms_reports(tmp_path):
    port = free_port()
    answer = asyncio.run(against(port, draft(port), tmp_path))
    assert answer["ok"] is True and answer["problem"] is None
    rows = {row["point"]: row for row in answer["entities"]}
    assert {"voltage", "cell_count", "cell_1", "cell_8"} <= set(rows)  # the BMS says 8
    assert "cell_9" not in rows


def test_a_silent_bms_without_a_typed_in_number_fails_the_test(tmp_path):
    port = free_port()

    async def silent():
        bms = DalyBms(DATA, CELLS_MV)
        bms.silent = True
        server = await serve_daly_tcp(bms, "127.0.0.1", port)
        try:
            return await service_of(tmp_path).test(draft(port))
        finally:
            server.close()
            await server.wait_closed()

    answer = asyncio.run(silent())
    assert answer["ok"] is False
    assert answer["problem"] == "timeout" and answer["entities"] == []

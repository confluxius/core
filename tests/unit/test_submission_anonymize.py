"""What a submission loses: meter numbers, addresses, names of places and serial numbers."""

import json
from pathlib import Path

import pytest

from confluxius.integrations.meter.d0 import D0Framer, parse_d0
from confluxius.integrations.meter.sml import SmlFramer, parse_sml
from confluxius.submission.anonymize_data import Span, anonymize_body, anonymize_registers
from confluxius.submission.anonymize_meter import anonymize_d0_frame, anonymize_sml_frame

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "meter"


def test_sml_frames_stay_valid_and_lose_the_server_id():
    frames = SmlFramer().feed((FIXTURES / "sml_basic.bin").read_bytes())
    assert frames
    for frame in frames:
        wire = anonymize_sml_frame(frame)
        again = SmlFramer().feed(wire)
        assert len(again) == 1 and parse_sml(again[0]).values
        server_id = bytes.fromhex(parse_sml(frame).server_id)
        replaced = bytes.fromhex(parse_sml(again[0]).server_id)
        assert replaced[2:5] == b"XXX" and len(replaced) == len(server_id)


@pytest.mark.parametrize("number", [b"AB12345678", bytes([9, 1, 2, 3, 4, 5, 6, 7, 8, 9])])
def test_sml_loses_a_meter_number_that_is_not_the_server_id(number):
    frame = SmlFramer().feed((FIXTURES / "sml_basic.bin").read_bytes())[0]
    server_id = bytes.fromhex(parse_sml(frame).server_id)
    entry = frame.index(bytes([1, 0, 96, 1, 0, 255]))  # the value of 96.1.0 gets its own number
    at = frame.index(server_id, entry)
    own = frame[:at] + number + frame[at + len(number) :]
    given = SmlFramer().feed(anonymize_sml_frame(own, keep=True))[0]
    assert number in given

    wire = anonymize_sml_frame(given)

    (again,) = SmlFramer().feed(wire)
    assert number not in again and parse_sml(again).values and len(again) == len(given)


def test_d0_loses_the_meter_number_and_keeps_the_values():
    frame = D0Framer().feed((FIXTURES / "d0_basic.txt").read_bytes())[0]
    result = anonymize_d0_frame(frame)
    assert b"TEST0001" not in result and b"XXXX0000" in result
    assert len(result) == len(frame)
    values = {v.code: v.value for v in parse_d0(result).values}
    assert any(code.startswith("1-0:1.8.0") for code in values)


@pytest.mark.parametrize(
    "line", ["1-0:96.1.0*255(1ABC0012345678)", "C.1.0(1ABC0012345678)", "0.0.1(1ABC0012345678)"]
)
def test_d0_other_spellings_of_the_meter_number(line):
    frame = f"/XXX5METER 99887766554\r\n\r\n{line}\r\n1.8.0(000001.5*kWh)\r\n!\r\n".encode()
    result = anonymize_d0_frame(frame)
    assert b"1ABC0012345678" not in result and b"99887766554" not in result
    assert b"000001.5" in result and len(result) == len(frame)


def _body(value, content_type="application/json", **options):
    return anonymize_body(json.dumps(value).encode(), content_type, **options)


def test_json_loses_network_and_credential_values():
    text = _body({"ssid": "Heim", "mac": "AA:BB:CC:11:22:33", "ip": "192.168.1.9", "power": 12})
    for secret in ("Heim", "AA:BB", "192.168.1.9"):
        assert secret not in text
    assert json.loads(text)["power"] == 12


def test_keys_are_matched_in_any_case():
    text = _body(
        {
            "Hostname": "tasmota-keller",
            "Wifi": {"SSId": "HeimNetz", "SSID1": "Zweitnetz"},
            "FriendlyName": ["Keller"],
        },
        "text/plain",
    )
    for secret in ("tasmota-keller", "HeimNetz", "Zweitnetz", "Keller"):
        assert secret not in text


def test_serial_numbers_go_even_as_numbers():
    text = _body([{"serial": "114182345678"}, {"SN": 4711}, {"x": "114182345678"}])
    assert "114182345678" not in text and "4711" not in text


def test_names_that_label_measurements_stay_but_lose_identifiers():
    text = _body({"name": "voltage", "id": "sensor-power", "value": 230, "info": "AB12345678"})
    parsed = json.loads(text)
    assert (parsed["name"], parsed["id"], parsed["value"]) == ("voltage", "sensor-power", 230)
    assert parsed["info"] == "[entfernt]"


def test_location_numbers_and_keys_of_objects():
    text = _body({"lat": 50.123, "longitude": "8.5", "AA:BB:CC:11:22:33": {"v": 1}})
    assert "50.123" not in text and "8.5" not in text and "AA:BB" not in text


def test_known_words_and_addresses_in_plain_text():
    text = anonymize_body(
        b"host meinwr at 10.1.1.1, mail a.b@example.org", "text/html", known=["meinwr"]
    )
    for secret in ("meinwr", "10.1.1.1", "a.b@example.org"):
        assert secret not in text


@pytest.mark.parametrize(
    "body,content_type", [(b"\x00\x01", "application/octet-stream"), (b"a\x00b", "text/plain")]
)
def test_what_cannot_be_checked_is_not_kept(body, content_type):
    assert anonymize_body(body, content_type) is None


def _registers(text: bytes, swapped=False):
    padded = text + b"\x00" * (len(text) % 2)
    pairs = [padded[i : i + 2] for i in range(0, len(padded), 2)]
    return [int.from_bytes(p[::-1] if swapped else p, "big") for p in pairs]


def _bytes(blocks, swapped=False):
    order = "little" if swapped else "big"
    return b"".join(r.to_bytes(2, order) for b in blocks for r in b.get("registers", []))


def _block(registers, start=0, table="holding"):
    return {"table": table, "start": start, "count": len(registers), "registers": registers}


@pytest.mark.parametrize("swapped", [False, True])
def test_serial_numbers_in_registers_go(swapped):
    blocks = [_block(_registers(b"AB12345678CD", swapped))]
    result, replaced = anonymize_registers(blocks, sunspec_base=None)
    assert b"AB12345678CD" not in _bytes(result, swapped)
    assert replaced == ["holding:0:6"]


def test_a_serial_number_across_two_blocks_goes():
    registers = _registers(b"AB12345678CD")
    blocks = [_block(registers[:3]), _block(registers[3:], start=3)]
    result, _ = anonymize_registers(blocks, sunspec_base=None)
    assert _bytes(result) == b"X" * 12


def test_a_model_name_stays():
    blocks = [_block(_registers(b"10000TL3"))]
    result, replaced = anonymize_registers(blocks, sunspec_base=None)
    assert result == blocks and replaced == []


def test_the_sunspec_serial_number_goes_however_short_it_is():
    image = [0x5375, 0x6E53, 1, 66] + [0] * 66
    image[52:54] = _registers(b"A1\x00\x00")
    result, replaced = anonymize_registers([_block(image, start=40000)], sunspec_base=40000)
    assert result[0]["registers"][52] == 0x5858 and result[0]["registers"][53] == 0
    assert replaced == ["holding:40052:1"]


def test_blank_and_keep_change_exactly_their_span():
    blocks = [_block(_registers(b"AB12345678CD")), _block([1, 2, 3, 4], start=100)]
    result, _ = anonymize_registers(
        blocks, sunspec_base=None, blank=[Span("holding", 101, 2)], keep=[Span("holding", 0, 1)]
    )
    assert result[0]["registers"] == [blocks[0]["registers"][0]] + [0x5858] * 5
    assert result[1]["registers"] == [1, 0x5858, 0x5858, 4]


def test_error_blocks_pass_through():
    blocks = [{"table": "input", "start": 0, "count": 2, "error": "response_timeout"}]
    assert anonymize_registers(blocks, sunspec_base=None) == (blocks, [])


STATUS = {
    "StatusNET": {"IP6Global": "2a02:8109:9c40:1f2:aabb:ccff:fe11:2233", "IP6Local": "fe80::1%3"},
    "StatusMQT": {"MqttHost": "mqtt.mueller-family.de", "MqttUser": "hansmueller"},
    "api_token": "xYz987abcQweRty",
    "auth_key": "k3yK3y",
    "mqtt_pass": "geheim99x",
    "Topic": "tasmota_F45678",
    "CustomName": "Dach Hof Mueller",
    "deviceId": 4012345678,
    "info": "Anbindung an wr.mueller-family.de",
    "Time": "2026-12-05T14:32:05",
    "Uptime": "12:34:56",
}


def test_addresses_credentials_and_device_names_under_other_keys_go():
    text = _body(STATUS)
    for secret in (
        "2a02:8109",
        "fe80::1",
        "mueller-family",
        "hansmueller",
        "xYz987abcQweRty",
        "k3yK3y",
        "geheim99x",
        "F45678",
        "Mueller",
        "4012345678",
    ):
        assert secret not in text
    kept = json.loads(text)
    assert (kept["Time"], kept["Uptime"]) == ("2026-12-05T14:32:05", "12:34:56")


def test_keys_lose_identifiers_and_no_object_is_lost():
    text = _body({"114182345678901": {"v": 1}, "AB12345678CD": {"v": 2}})
    assert "114182345678901" not in text and "AB12345678CD" not in text
    assert sorted(entry["v"] for entry in json.loads(text).values()) == [1, 2]


def _sunspec(*models):
    image = [0x5375, 0x6E53]
    for model, content in models:
        image += [model, len(content), *content]
    return [*image, 0xFFFF, 0]


def test_the_network_models_of_sunspec_are_blanked():
    mac = [0x0000, 0xAABB, 0xCCDD, 0xEEFF]
    addresses = _registers(b"192.168.178.44\x00\x00fritz.box\x00sma-wechselrichter")
    image = _sunspec((11, mac), (12, addresses), (103, [230, 0, 50]))
    result, replaced = anonymize_registers([_block(image, start=40000)], sunspec_base=40000)
    raw = _bytes(result)
    for secret in (
        b"192.168.178.44",
        b"fritz.box",
        b"wechselrichter",
        bytes.fromhex("aabbccddeeff"),
    ):
        assert secret not in raw
    assert result[0]["registers"][-5:] == [230, 0, 50, 0xFFFF, 0] and replaced


@pytest.mark.parametrize(
    "text", [b"at 192.168.178.44 ", b"AA:BB:CC:11:22:33", b"nas.mueller-family.de "]
)
def test_addresses_written_into_registers_go(text):
    result, _ = anonymize_registers([_block(_registers(text))], sunspec_base=None)
    assert text.strip() not in _bytes(result)

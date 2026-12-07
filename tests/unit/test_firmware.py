import time

from confluxius.plugin_api.firmware import compare_firmware, firmware_in_range, firmware_numbers


def test_numeric_not_text_order():
    assert compare_firmware(firmware_numbers("V2.13"), firmware_numbers("V2.9")) == 1


def test_shorter_sequence_padded():
    assert compare_firmware((2, 9, 0), (2, 9)) == 0
    assert firmware_in_range((2, 9, 0), None, "2.9") is True


def test_range_inclusive():
    assert firmware_in_range((1, 0), "1.0", "2.0") is True
    assert firmware_in_range((2, 0, 1), "1.0", "2.0") is False
    assert firmware_in_range((0, 9), "1.0", None) is False


def test_pattern_extracts_groups():
    assert firmware_numbers("FW 3.07 build 1234", r"FW (\d+)\.(\d+)") == (3, 7)


def test_pattern_without_match_is_unreadable():
    assert firmware_numbers("abc", r"(\d+)") is None


def test_unknown_firmware_with_bounds_is_unknown():
    assert firmware_in_range(None, "1.0", None) is None
    assert firmware_in_range(None, None, None) is True
    assert firmware_in_range((1,), "abc", None) is None


def test_hostile_firmware_text_is_unreadable():
    started = time.perf_counter()
    for text in ("9" * 10000, "1." * 200, "\x00\x1b", "", "٣.١"):
        assert firmware_numbers(text) is None
    assert time.perf_counter() - started < 0.1

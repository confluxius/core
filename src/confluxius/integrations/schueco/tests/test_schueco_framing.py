import pytest

from confluxius.integrations.schueco.framing import (
    MAX_FRAME,
    FrameError,
    checksum,
    frame_end,
    payload,
    request,
)

# "\n*010   1 296.9  0.00     0 227.1  0.00     0   1      0 " + 0xCB + CR, from a capture
REAL = bytes.fromhex(
    "0a2a30313020202031203239362e392020302e3030202020202030"
    "203232372e312020302e3030202020202030202020312020202020203020cb0d"
)
MODEL = b"\n*029 SG3502 i\r"


def frame(address, command, text):
    body = f"*{address:02d}{command}{text} ".encode("ascii")
    return b"\n" + body + bytes((checksum(body),)) + b"\r"


def text_with_checksum(target):
    candidates = (" " * k + str(n) for k in range(1, 12) for n in range(10000))
    return next(t for t in candidates if checksum(f"*010{t} ".encode()) == target)


CR_TEXT = text_with_checksum(0x0D)


def test_request_has_two_digit_address_and_cr():
    assert request(1, "0") == b"#010\r"
    assert request(42, "9") == b"#429\r"


def test_checksum_matches_the_capture():
    assert checksum(REAL[1:-2]) == 0xCB
    assert checksum(MODEL[1:-2]) == ord("i")


def test_payload_of_real_answers():
    assert payload(REAL, 1, "0").split()[1] == "296.9"
    assert payload(MODEL, 2, "9").split() == ["SG3502"]


def test_payload_without_leading_lf_is_accepted():
    assert payload(MODEL[1:], 2, "9").split() == ["SG3502"]


def test_frame_end_of_complete_and_partial_frames():
    assert frame_end(REAL) == len(REAL)
    assert frame_end(REAL[:-1]) is None
    assert frame_end(b"\n*01") is None
    assert frame_end(b"") is None


def test_frame_end_checksum_cr_waits_for_the_terminator():
    full = frame(1, "0", CR_TEXT)
    assert full.endswith(b" \r\r")
    assert frame_end(full[:-1]) is None
    assert frame_end(full) == len(full)
    assert payload(full, 1, "0") == CR_TEXT


def test_frame_end_checksum_space_is_complete():
    text = text_with_checksum(0x20)
    full = frame(1, "0", text)
    assert frame_end(full) == len(full)
    assert payload(full, 1, "0") == text


def test_frame_end_with_star_in_payload_and_checksum_cr():
    # frame_end and payload must agree where the answer starts
    text = next(
        t
        for t in (f"{n}*{m}" for n in range(10000) for m in range(10))
        if checksum(f"*010{t} ".encode()) == 0x0D
    )
    full = frame(1, "0", text)
    assert frame_end(full) == len(full)
    assert payload(full, 1, "0") == text


def test_frame_end_reports_bytes_after_the_frame():
    assert frame_end(REAL + b"\n*") == len(REAL)


def test_frame_end_without_star_ends_at_the_first_cr():
    assert frame_end(b"garbage\r") == len(b"garbage\r")


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (REAL[:-2] + bytes((REAL[-2] ^ 1,)) + b"\r", "checksum"),
        (frame(2, "0", " 1"), "address"),
        (frame(1, "9", " 1"), "command"),
        (b"\n#010 x\r", "start"),
        (b"\n\n" + REAL[1:], "start"),
        (b"\n*0\r", "format"),
        (frame(1, "0", " 1")[:-1] + b"x", "format"),
        (b"\n*010x" + bytes((checksum(b"*010x"),)) + b"\r", "format"),
    ],
)
def test_payload_rejects_wrong_frames(data, reason):
    with pytest.raises(FrameError) as caught:
        payload(data, 1, "0")
    assert caught.value.reason == reason


def test_payload_rejects_non_ascii_text():
    body = b"*010 \xe4 "
    with pytest.raises(FrameError) as caught:
        payload(b"\n" + body + bytes((checksum(body),)) + b"\r", 1, "0")
    assert caught.value.reason == "format"


def test_max_frame_covers_the_longest_real_answer():
    assert len(REAL) < MAX_FRAME

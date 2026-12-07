from pathlib import Path

from confluxius.integrations.meter.detect import StreamFramer

FIXTURES = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "meter"
START = bytes.fromhex("1b1b1b1b01010101")
SML = START + (FIXTURES / "sml_full.bin").read_bytes().split(START)[1]
D0 = b"/ISK5MT174-0001\r\n\r\n1-0:1.8.0*255(001234.5*kWh)\r\n!\r\n"
FALSE_IDENT = b"/ABC1 not a meter\r\n"


def test_fixed_format_uses_its_framer_from_the_start():
    stream = StreamFramer("sml")
    assert stream.format == "sml"
    found = stream.feed(b"xx" + SML)
    assert (found.format, len(found.frames), found.dropped) == ("sml", 1, 0)


def test_auto_decides_from_the_stream_and_returns_the_format_of_the_frames():
    stream = StreamFramer()
    assert stream.format is None
    assert stream.feed(b"noise")[:2] == (None, [])
    found = stream.feed(D0)
    assert (found.format, len(found.frames)) == ("d0", 1)
    assert stream.format == "d0"


def test_five_futile_frames_before_a_valid_telegram_start_the_detection_anew():
    stream = StreamFramer()
    found = stream.feed(FALSE_IDENT * 8)  # a D0 guess, every line an unfinished telegram
    assert found.dropped >= 5
    assert stream.format is None  # given up
    assert len(stream.feed(D0).frames) == 1


def test_failed_frames_count_like_dropped_ones_until_a_telegram_is_valid():
    stream = StreamFramer()
    stream.feed(D0)
    for _ in range(4):
        stream.failed()
    assert stream.format == "d0"
    stream.failed()
    assert stream.format is None
    stream.feed(D0)
    stream.succeeded()
    for _ in range(20):
        stream.failed()
    assert stream.format == "d0"  # proven: no more second thoughts


def test_the_sml_escape_beats_a_d0_guess_even_split_over_chunks():
    stream = StreamFramer()
    stream.feed(FALSE_IDENT)
    assert stream.format == "d0"
    frames = []
    for at in range(0, len(SML), 3):
        found = stream.feed(SML[at : at + 3])
        frames += found.frames if found.format == "sml" else []
    assert len(frames) == 1
    assert stream.format == "sml"


def test_redetect_only_for_auto():
    fixed = StreamFramer("d0")
    fixed.redetect()
    assert fixed.format == "d0"
    auto = StreamFramer()
    auto.feed(D0)
    auto.redetect()
    assert auto.format is None

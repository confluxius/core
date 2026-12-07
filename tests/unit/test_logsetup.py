import logging
import threading
import time
from datetime import UTC, datetime

import pytest

from confluxius.logsetup import RingBufferHandler, configure_logging, reset_logging


@pytest.fixture(autouse=True)
def clean_logging():
    yield
    reset_logging()


def test_ring_buffer_keeps_only_the_newest_records():
    ring = configure_logging(ring_buffer_size=3)
    log = logging.getLogger("confluxius.test")
    for n in range(5):
        log.info("message %d", n)
    records = ring.records()
    assert [record["message"] for record in records] == ["message 2", "message 3", "message 4"]
    assert records[0]["level"] == "INFO"
    assert records[0]["logger"] == "confluxius.test"
    assert records[0]["time"].endswith("Z")
    assert "+" not in records[0]["time"]


def test_ring_time_is_utc_with_z_and_matches_the_record():
    ring = configure_logging()
    logging.getLogger("confluxius.test").info("timed")
    entry = ring.records()[-1]
    parsed = datetime.fromisoformat(entry["time"])  # Python 3.11 reads the trailing Z
    assert parsed.tzinfo is not None and parsed.utcoffset().total_seconds() == 0
    assert abs((datetime.now(UTC) - parsed).total_seconds()) < 60


def test_level_filters_records():
    ring = configure_logging(level="WARNING")
    log = logging.getLogger("confluxius.test")
    log.info("quiet")
    log.warning("loud")
    assert [record["message"] for record in ring.records()] == ["loud"]


def test_log_file_rotates_at_the_size_limit(tmp_path):
    log_file = tmp_path / "logs" / "confluxius.log"
    configure_logging(log_file=log_file, max_bytes=500, backup_count=2)
    log = logging.getLogger("confluxius.test")
    for n in range(40):
        log.info("a fairly long line of text number %d", n)
    reset_logging()
    files = sorted(path.name for path in log_file.parent.iterdir())
    assert files == ["confluxius.log", "confluxius.log.1", "confluxius.log.2"]
    assert all(path.stat().st_size <= 600 for path in log_file.parent.iterdir())
    assert "number 39" in log_file.read_text(encoding="utf-8")


def test_reconfiguring_does_not_duplicate_handlers():
    configure_logging()
    ring = configure_logging()
    logging.getLogger("confluxius.test").info("once")
    assert len(ring.records()) == 1
    marked = [h for h in logging.getLogger().handlers if getattr(h, "_confluxius", False)]
    assert len(marked) == 2


def test_exception_stack_reaches_the_ring_buffer():
    ring = configure_logging(level="INFO")
    try:
        try:
            raise KeyError("x")
        except KeyError:
            logging.getLogger("t").exception("failed")
        record = ring.records()[-1]
        assert "KeyError" in record["exception"]
    finally:
        reset_logging()


def test_invalid_level_leaves_logging_as_it_was():
    ring = configure_logging(level="INFO")
    try:
        with pytest.raises(ValueError):
            configure_logging(level="LOUD")
        logging.getLogger("t").info("still here")
        assert ring.records()[-1]["message"] == "still here"
    finally:
        reset_logging()


def test_exception_messages_never_reach_ring_buffer_or_output(tmp_path):
    secret = "hunter" + "2"
    log_file = tmp_path / "c.log"
    ring = configure_logging(log_file=log_file)
    try:
        raise ValueError(secret)
    except ValueError:
        logging.getLogger("confluxius.test").exception("boom")
    entry = ring.records()[0]["exception"]
    assert "ValueError" in entry and "test_logsetup" in entry and secret not in entry
    for handler in logging.getLogger().handlers:
        handler.flush()
    text = log_file.read_text(encoding="utf-8")
    assert "ValueError" in text and "test_logsetup" in text and secret not in text


def test_empty_exc_info_adds_no_exception_entry():
    ring = configure_logging()
    logging.getLogger("confluxius.test").error("x", exc_info=(None, None, None))
    assert "exception" not in ring.records()[0]


def test_loop_exception_handler_logs_type_and_frames_only():
    import asyncio

    from confluxius.logsetup import loop_exception_handler

    before = logging.getLogger().level
    ring = configure_logging(level="ERROR")

    def fail():
        raise ValueError("password=hunter2")

    try:
        fail()
    except ValueError as error:
        context = {
            "message": "Task exception was never retrieved",
            "exception": error,
            "future": "<Task finished exception=ValueError('password=hunter2')>",
        }
    loop = asyncio.new_event_loop()
    loop_exception_handler(loop, context)
    loop.close()
    logging.getLogger().setLevel(before)
    (record,) = ring.records()
    assert "exception never retrieved" in record["message"]
    assert "ValueError" in record["message"] and "fail" in record["message"]
    assert "hunter2" not in repr(record)


def test_ring_entries_are_numbered_and_filterable():
    ring = RingBufferHandler(capacity=3)
    logger = logging.getLogger("test.ring.seq")
    logger.addHandler(ring)
    try:
        for n in range(5):
            logger.warning("entry %d", n)
    finally:
        logger.removeHandler(ring)
    assert [e["seq"] for e in ring.records()] == [3, 4, 5]
    assert [e["message"] for e in ring.records(after=4)] == ["entry 4"]


def test_ring_can_be_read_while_other_threads_log():
    ring = RingBufferHandler(capacity=50)
    logger = logging.getLogger("test.ring.threads")
    logger.addHandler(ring)
    stop = threading.Event()

    def writer():
        while not stop.is_set():
            logger.warning("busy")

    threads = [threading.Thread(target=writer) for _ in range(2)]
    for t in threads:
        t.start()
    try:
        for _ in range(2000):
            ring.records()  # must never raise "deque mutated during iteration"
        deadline = time.monotonic() + 5
        while len(ring.records()) < 50 and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        stop.set()
        for t in threads:
            t.join()
        logger.removeHandler(ring)
    entries = ring.records()
    assert len(entries) == 50  # the writers did write, and the ring is full
    seqs = [e["seq"] for e in entries]
    assert seqs == list(range(seqs[0], seqs[0] + 50))  # no gaps


def _secret_source_raiser():
    password = "s3cret"  # noqa: F841 - the source line must not appear
    raise ValueError("s3cret")


def test_safe_formatter_omits_source_lines(tmp_path):
    log_file = tmp_path / "out.log"
    configure_logging(log_file=log_file)
    try:
        try:
            _secret_source_raiser()
        except ValueError:
            logging.getLogger("t.source").exception("failed")
        for handler in logging.getLogger().handlers:
            handler.flush()
        text = log_file.read_text(encoding="utf-8")
    finally:
        reset_logging()
    assert "in _secret_source_raiser" in text
    assert "s3cret" not in text


def test_ring_seq_has_no_gap_when_message_fails():
    ring = RingBufferHandler(10)
    logger = logging.getLogger("test.ring.broken")
    logger.propagate = False  # the pytest capture handler would raise on the broken message
    logger.addHandler(ring)
    try:
        logger.error("ok")
        logger.error("broken %s %s", "only-one")  # noqa: PLE1206 - getMessage() raises
        logger.error("ok again")
    finally:
        logger.removeHandler(ring)
    entries = ring.records()
    assert [e["seq"] for e in entries] == [1, 2, 3]
    assert entries[1]["message"] == "broken %s %s [arguments could not be formatted]"


def test_broken_log_call_leaks_nothing_to_file_or_stderr(tmp_path, capsys):
    log_file = tmp_path / "broken.log"
    root = logging.getLogger()
    foreign = list(root.handlers)  # pytest's capture handlers would raise on the broken call
    for handler in foreign:
        root.removeHandler(handler)
    configure_logging(log_file=log_file)
    try:
        logging.getLogger("plugin.x").info("token %s %s", "SECRET-TOKEN")  # noqa: PLE1206
        for handler in logging.getLogger().handlers:
            handler.flush()
        text = log_file.read_text(encoding="utf-8")
    finally:
        reset_logging()
        for handler in foreign:
            root.addHandler(handler)
    assert "token %s %s [arguments could not be formatted]" in text
    err = capsys.readouterr().err
    assert "SECRET" not in err and "Logging error" not in err


def test_safe_message_survives_a_message_that_cannot_be_converted():
    from confluxius.logsetup import safe_message

    class Bad:
        def __str__(self):
            raise RuntimeError("SECRET")

    record = logging.LogRecord("t", logging.INFO, __file__, 1, Bad(), (), None)
    text = safe_message(record)
    assert "SECRET" not in text and "Bad" in text


def test_stack_info_has_no_source_lines(tmp_path):
    log_file = tmp_path / "stack.log"
    configure_logging(log_file=log_file)
    try:
        logging.getLogger("t.stack").info("here", stack_info=True)  # SOURCE-MARKER
        for handler in logging.getLogger().handlers:
            handler.flush()
        text = log_file.read_text(encoding="utf-8")
    finally:
        reset_logging()
    assert "test_stack_info_has_no_source_lines" in text
    assert "SOURCE-MARKER" not in text


def test_handler_failure_prints_only_the_exception_type(capsys):
    configure_logging()

    class BrokenStream:
        def write(self, _text):
            raise OSError("SECRET-PATH")

        def flush(self):
            pass

    try:
        (output,) = [
            h
            for h in logging.getLogger().handlers
            if getattr(h, "_confluxius", False) and isinstance(h, logging.StreamHandler)
        ]
        output.stream = BrokenStream()
        logging.getLogger("t.fail").error("SECRET-MESSAGE")
    finally:
        reset_logging()
    err = capsys.readouterr().err
    assert err.strip() == "confluxius logging error: OSError"


def test_loop_exception_handler_hides_callback_arguments(caplog):
    import asyncio

    from confluxius.logsetup import loop_exception_handler

    def cb(_arg):
        raise ValueError("boom")

    async def main():
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(loop_exception_handler)
        loop.call_soon(cb, "SECRET")
        await asyncio.sleep(0.1)

    with caplog.at_level(logging.ERROR):
        asyncio.run(main())
    assert "SECRET" not in caplog.text
    assert "exception in callback" in caplog.text and "ValueError" in caplog.text

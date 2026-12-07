from dataclasses import replace
from decimal import Decimal

from confluxius.core.command_rules import DedupBook, SpacingBook
from confluxius.core.commands import WriteTarget
from confluxius.plugin_api import EntityType, OutputAction, WritePoint


def target(point="brightness", interval=60.0, device_key="abc") -> WriteTarget:
    return WriteTarget(
        entity_id=f"number.{point}",
        integration="shelly",
        device_key=device_key,
        entity_type=EntityType.NUMBER,
        write_point=WritePoint(
            point=point,
            minimum=Decimal(0),
            maximum=Decimal(100),
            min_interval_seconds=interval,
        ),
    )


def test_an_identifier_stands_for_one_entity():
    book = DedupBook(60)
    book.anchor("k", 1, "button.up", Decimal(1), 0.0)
    assert book.check("k", "button.stop", Decimal(1), 1.0) == ("conflict", 1)
    assert book.held_by_another("k", "button.stop", 1.0)
    assert not book.held_by_another("k", "button.up", 1.0)
    assert not book.held_by_another("k", "button.stop", 60.0)  # the window is over
    assert not book.held_by_another("", "button.stop", 1.0)


def test_dedup_window_59_9_and_60_0():
    book = DedupBook(60)
    book.anchor("k", 1, "number.dimmer", Decimal(50), 0.0)
    assert book.check("k", "number.dimmer", Decimal(50), 59.9) == ("duplicate", 1)
    assert book.check("k", "number.dimmer", Decimal(50), 60.0) == ("new", None)


def test_a_duplicate_does_not_slide_the_window():
    book = DedupBook(60)
    book.anchor("k", 1, "number.dimmer", Decimal(50), 0.0)
    assert book.check("k", "number.dimmer", Decimal(50), 30.0) == ("duplicate", 1)
    assert book.check("k", "number.dimmer", Decimal(50), 60.0) == ("new", None)


def test_conflict_on_other_setpoint_and_decimal_equality():
    book = DedupBook(60)
    book.anchor("k", 7, "number.dimmer", Decimal(50), 0.0)
    assert book.check("k", "number.dimmer", Decimal("50.0"), 1.0) == ("duplicate", 7)
    assert book.check("k", "number.dimmer", Decimal(51), 1.0) == ("conflict", 7)
    assert book.check("other", "number.dimmer", Decimal(51), 1.0) == ("new", None)


def test_empty_key_never_dedups():
    book = DedupBook(60)
    book.anchor("", 1, "number.dimmer", Decimal(50), 0.0)
    assert book.check("", "number.dimmer", Decimal(50), 1.0) == ("new", None)


def test_only_anchored_commands_open_a_window():
    book = DedupBook(60)
    assert book.check("k", "number.dimmer", Decimal(50), 0.0) == ("new", None)
    # nothing was anchored
    assert book.check("k", "number.dimmer", Decimal(50), 1.0) == ("new", None)


def test_forget_and_prune():
    book = DedupBook(60)
    book.anchor("a", 1, "number.dimmer", Decimal(1), 0.0)
    book.anchor("b", 2, "number.dimmer", Decimal(1), 50.0)
    assert book.prune(61.0) == 1  # a expired, b not
    assert book.check("b", "number.dimmer", Decimal(1), 61.0) == ("duplicate", 2)
    book.forget("b")
    assert book.check("b", "number.dimmer", Decimal(1), 61.0) == ("new", None)


def test_spacing_per_point_and_per_device():
    book = SpacingBook(device_interval=2.0)
    a, b = target("a", 60.0), target("b", 60.0)
    book.mark_sent(a, 0.0)
    assert book.retry_after(a, 10.0) == 50.0
    assert book.retry_after(b, 1.0) == 1.0  # other point, same device: device interval
    assert book.retry_after(b, 2.0) == 0.0
    assert book.retry_after(target("c", 60.0, device_key="other"), 0.0) == 0.0


def test_a_reservation_blocks_other_commands_until_release():
    book = SpacingBook(device_interval=2.0)
    a, b = target("a", 60.0), target("b", 60.0)
    book.reserve(a, 1)
    assert book.retry_after(a, 5.0, own=2) == 60.0  # same point: the point interval from now
    assert book.retry_after(b, 5.0, own=2) == 2.0  # same device: the device interval
    assert book.retry_after(a, 5.0, own=1) == 0.0  # the holder itself is not blocked
    book.release(1)
    assert book.retry_after(a, 5.0, own=2) == 0.0


def test_a_zero_device_interval_lets_commands_queue():
    book = SpacingBook(device_interval=0.0)
    book.reserve(target("a", 0.0), 1)
    assert book.retry_after(target("b", 0.0), 0.0, own=2) == 0.0


def test_entries_from_the_log_count_as_sent_in_the_past():
    book = SpacingBook(device_interval=2.0)
    a = target("a", 60.0)
    book.mark_sent(a, -30.0)  # sent 30 s before the monotonic origin
    assert book.retry_after(a, 0.0) == 30.0


def test_seed_takes_the_keys_of_a_logged_command():
    book = SpacingBook(device_interval=2.0)
    a = target("a", 60.0)
    book.seed(a.point, -10.0)
    assert book.retry_after(a, 0.0) == 50.0
    assert book.retry_after(target("b", 60.0), 0.0) == 0.0  # the device interval is over


def test_reservations_can_be_left_out_for_the_recheck_before_sending():
    book = SpacingBook(device_interval=2.0)
    a, b = target("a", 60.0), target("b", 60.0)
    book.reserve(b, 2)  # a command queued behind the one that is about to be sent
    assert book.retry_after(a, 0.0, own=1) == 2.0
    assert book.retry_after(a, 0.0, own=1, reserved=False) == 0.0


# one device with two outputs: a relay that can also be pulsed (and has a stop), and a lamp
RELAY_VALUES = ("pulse", "relay")


def value(point, interval=0.0, *, output="relay", values=RELAY_VALUES, action=None) -> WriteTarget:
    base = target(point, interval)
    return replace(
        base,
        write_point=replace(base.write_point, output=output, action=action),
        output_points=values,
        stop_points=frozenset({"stop"}),
    )


def stop_value() -> WriteTarget:
    return value("stop", 10.0, action=OutputAction.STOP)


def other_output(interval=10.0) -> WriteTarget:
    return value("lamp", interval, output="lamp", values=("lamp",))


def test_the_interval_of_the_new_command_counts_from_any_value_of_the_output():
    book = SpacingBook(device_interval=2.0)
    book.mark_sent(value("relay"), 0.0)
    assert book.retry_after(value("pulse", 5.0), 1.0) == 4.0
    assert book.retry_after(value("pulse", 5.0), 5.0) == 0.0


def test_the_interval_counts_from_the_latest_value_of_the_output():
    book = SpacingBook(device_interval=2.0)
    book.mark_sent(value("pulse"), 3.0)
    book.mark_sent(value("relay"), 0.0)
    assert book.retry_after(value("relay", 5.0), 4.0) == 4.0


def test_another_output_only_waits_for_the_device_interval():
    book = SpacingBook(device_interval=2.0)
    book.mark_sent(value("relay", 60.0), 0.0)
    assert book.retry_after(other_output(60.0), 0.5) == 1.5
    assert book.retry_after(other_output(60.0), 2.0) == 0.0


def test_the_device_interval_applies_inside_an_output_too():
    book = SpacingBook(device_interval=30.0)
    book.mark_sent(value("relay"), 0.0)
    assert book.retry_after(value("pulse", 5.0), 1.0) == 29.0
    book = SpacingBook(device_interval=30.0)
    book.reserve(value("relay"), 1)
    assert book.retry_after(value("relay", 5.0), 1.0, own=2) == 30.0
    assert book.retry_after(value("pulse", 5.0), 1.0, own=2) == 30.0


def test_a_reservation_of_another_value_of_the_output_counts_with_the_interval():
    book = SpacingBook(device_interval=2.0)
    book.reserve(value("relay"), 1)
    assert book.retry_after(value("pulse", 5.0), 0.0, own=2) == 5.0
    assert book.retry_after(other_output(), 0.0, own=2) == 2.0
    assert book.retry_after(value("pulse", 5.0), 0.0, own=2, reserved=False) == 0.0


def test_a_stop_never_reserves():
    book = SpacingBook(device_interval=2.0)
    book.reserve(stop_value(), 1)
    assert book.retry_after(value("relay", 10.0), 0.0, own=2) == 0.0
    assert book.retry_after(other_output(), 0.0, own=2) == 0.0


def test_a_sent_stop_blocks_nothing():
    book = SpacingBook(device_interval=2.0)
    book.mark_sent(stop_value(), 0.0)
    assert book.retry_after(value("relay", 10.0), 0.5) == 0.0
    assert book.retry_after(other_output(), 0.5) == 0.0


def test_a_stop_from_the_log_blocks_nothing_after_a_restart():
    book = SpacingBook(device_interval=2.0)
    book.seed(stop_value().point, -0.5)  # the log knows the value, not that it is a stop
    assert book.retry_after(value("relay", 10.0), 0.0) == 0.0
    assert book.retry_after(other_output(), 0.0) == 0.0


def test_a_stop_does_not_hide_an_earlier_command():
    book = SpacingBook(device_interval=2.0)
    book.seed(value("relay").point, -1.5)
    book.seed(stop_value().point, -0.5)
    assert book.retry_after(value("pulse", 10.0), 0.0) == 8.5
    assert book.retry_after(other_output(), 0.0) == 0.5


def test_seed_never_moves_a_send_time_back():
    book = SpacingBook(device_interval=2.0)
    book.seed(value("relay").point, -1.0)
    book.seed(value("relay").point, -20.0)
    assert book.retry_after(value("relay", 10.0), 0.0) == 9.0

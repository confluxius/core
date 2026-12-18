"""What becomes of the conditions of the watched devices: outages and returns."""

from confluxius.core.outages import Condition, OpenOutage, OutageWatch, Watched

UP, DOWN, QUIET, UNKNOWN, ABSENT = (
    Condition.UP,
    Condition.DOWN,
    Condition.QUIET,
    Condition.UNKNOWN,
    Condition.ABSENT,
)
WAIT = 900.0
STEP = 5.0


class Run:
    """The watch with a time of its own: every step is five seconds."""

    def __init__(self, groups=None):
        self.watch = OutageWatch(WAIT)
        self.now = 1000.0
        self.groups = groups or {}

    def go(self, seconds=STEP, **conditions):
        """Steps for that long; the notices that came out."""
        notices = []
        for _ in range(round(seconds / STEP)):
            watched = [
                Watched(k, k.upper(), self.groups.get(k, k), c, "100 W")
                for k, c in conditions.items()
            ]
            notices += self.watch.step(self.now, watched)
            self.now += STEP
        return notices


def kinds(notices):
    return [(n.kind, n.names) for n in notices]


def test_a_short_outage_says_nothing():
    run = Run()
    assert run.go(WAIT - STEP, a=DOWN) == []
    assert run.go(WAIT, a=UP) == []
    assert run.watch.open() == []


def test_an_outage_is_reported_once_and_its_end_once():
    run = Run()
    run.go(a=UP)
    began = run.now
    (down,) = run.go(5 * WAIT, a=DOWN)
    assert (down.kind, down.instances, down.names) == ("down", ("a",), ("A",))
    assert (down.started, down.ended, down.last_value) == (began, None, "100 W")
    back = run.now
    (up,) = run.go(WAIT, a=UP)
    assert (up.kind, up.started, up.ended) == ("up", began, back)
    assert run.watch.open() == []


def test_the_report_comes_when_the_wait_is_over():
    run = Run()
    assert run.go(WAIT, a=DOWN) == []  # the last step was at WAIT - 5
    assert kinds(run.go(a=DOWN)) == [("down", ("A",))]


def test_the_last_value_is_that_of_the_beginning():
    watch = OutageWatch(WAIT)
    watch.step(0, [Watched("a", "A", "g", DOWN, "5 W")])
    (notice,) = watch.step(WAIT, [Watched("a", "A", "g", DOWN, None)])
    assert notice.last_value == "5 W"


def test_unknown_does_not_restart_the_wait():
    run = Run()
    notices = []
    for _ in range(60):
        notices += run.go(10, a=DOWN) + run.go(10, a=UNKNOWN)
    assert kinds(notices) == [("down", ("A",))]
    assert notices[0].started == 1000.0


def test_unknown_alone_is_never_reported():
    run = Run()
    assert run.go(3 * WAIT, a=UNKNOWN) == []
    run.go(a=DOWN)
    assert run.go(3 * WAIT, a=UNKNOWN) == []


def test_night_discards_an_unreported_outage():
    run = Run()
    run.go(WAIT - 10, a=DOWN)
    assert run.go(36000, a=QUIET) == []
    assert run.watch.open() == []
    assert run.go(WAIT - STEP, a=DOWN) == []


def test_a_reported_outage_stays_open_over_night():
    run = Run()
    run.go(2 * WAIT, a=DOWN)
    assert run.go(36000, a=QUIET) + run.go(60, a=UNKNOWN) + run.go(2 * WAIT, a=DOWN) == []
    assert [o.reported for o in run.watch.open()] == [True]
    (up,) = run.go(a=UP)
    assert (up.kind, up.started) == ("up", 1000.0)


def test_a_device_that_stays_silent_after_the_night_is_reported():
    run = Run()
    run.go(3600, a=QUIET)
    run.go(30, a=UNKNOWN)
    morning = run.now
    (down,) = run.go(WAIT + STEP, a=DOWN)
    assert down.started == morning


def test_two_devices_of_a_group_give_one_message():
    run = Run({"a": "bus", "b": "bus"})
    run.go(40, a=DOWN, b=UP)
    (notice,) = run.go(2 * WAIT, a=DOWN, b=DOWN)
    assert notice.names == ("A", "B")
    assert (notice.started, notice.last_value) == (1000.0, None)


def test_a_later_outage_of_the_group_is_a_message_of_its_own():
    run = Run({"a": "bus", "b": "bus"})
    run.go(65, a=DOWN, b=UP)
    assert kinds(run.go(2 * WAIT, a=DOWN, b=DOWN)) == [("down", ("A",)), ("down", ("B",))]


def test_the_wait_for_a_second_device_ends_when_it_returns():
    run = Run({"a": "bus", "b": "bus"})
    run.go(40, a=DOWN, b=UP)
    run.go(WAIT - 40, a=DOWN, b=DOWN)
    assert kinds(run.go(a=DOWN, b=UP)) == [("down", ("A",))]


def test_devices_of_different_groups_are_not_joined():
    assert kinds(Run().go(2 * WAIT, a=DOWN, b=DOWN)) == [("down", ("A",)), ("down", ("B",))]


def test_the_return_of_a_group_is_one_message():
    run = Run({"a": "bus", "b": "bus"})
    run.go(2 * WAIT, a=DOWN, b=DOWN)
    assert run.go(30, a=UP, b=DOWN) == []
    last = run.now
    (up,) = run.go(a=UP, b=UP)
    assert (up.names, up.started, up.ended) == (("A", "B"), 1000.0, last)


def test_the_return_waits_at_most_60_seconds():
    run = Run({"a": "bus", "b": "bus"})
    run.go(2 * WAIT, a=DOWN, b=DOWN)
    assert run.go(60, a=UP, b=DOWN) == []
    assert kinds(run.go(a=UP, b=DOWN)) == [("up", ("A",))]
    assert [o.instance for o in run.watch.open()] == ["b"]
    assert kinds(run.go(a=UP, b=UP)) == [("up", ("B",))]


def test_a_return_that_does_not_last_is_not_reported():
    run = Run({"a": "bus", "b": "bus"})
    run.go(2 * WAIT, a=DOWN, b=DOWN)
    run.go(10, a=UP, b=DOWN)
    assert run.go(120, a=DOWN, b=DOWN) == []
    assert len(run.watch.open()) == 2


def test_a_restart_of_the_instance_keeps_the_outage():
    run = Run()
    run.go(2 * WAIT, a=DOWN)
    assert run.go(30, a=ABSENT) + run.go(30) + run.go(30, a=UNKNOWN) + run.go(60, a=DOWN) == []
    assert [o.reported for o in run.watch.open()] == [True]


def test_a_removed_device_ends_without_a_message():
    for gone in ({"a": ABSENT}, {}):
        run = Run()
        run.go(2 * WAIT, a=DOWN)
        assert run.go(55, **gone) == []
        assert run.watch.open() != []
        assert run.go(10, **gone) == []
        assert run.watch.open() == []


def test_a_restored_outage_is_not_reported_again_but_its_return_is():
    run = Run()
    run.watch.restore([OpenOutage("a", "A", "a", -5000.0, True)])
    assert run.go(2 * WAIT, a=DOWN) == []
    (up,) = run.go(a=UP)
    assert (up.kind, up.started) == ("up", -5000.0)


def test_a_shorter_wait_applies_to_a_running_outage():
    run = Run()
    run.go(400, a=DOWN)
    run.watch.set_after(300)
    assert kinds(run.go(a=DOWN)) == [("down", ("A",))]


def test_clear_forgets_everything():
    run = Run()
    run.go(2 * WAIT, a=DOWN)
    run.watch.clear()
    assert run.watch.open() == []
    assert run.go(60, a=UP) == []

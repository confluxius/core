from datetime import UTC, datetime
from decimal import Decimal

from confluxius.core.state import State
from confluxius.plugin_api.export import Matcher
from confluxius.plugin_api.vocabulary import Quality
from confluxius.storage.history_policy import PolicyResolver, StrategyFilter, Subject
from confluxius.storage.history_settings import HistorySettings, Policy, Rule

T0 = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


def state(value, quality=Quality.VALID):
    return State(entity_uid="e1", value=value, measured_at=T0, received_at=T0, quality=quality)


def policy(strategy, threshold=0, interval=10.0, support=60.0):
    return Policy(strategy, Decimal(threshold), interval, support)


def test_every_accepts_each_state_and_never_none():
    every = StrategyFilter(policy("every"))
    never = StrategyFilter(policy("never"))

    assert [every.accept(state(Decimal(1)), t) for t in (0.0, 0.1)] == [True, True]
    assert [never.accept(state(Decimal(1)), t) for t in (0.0, 100.0)] == [False, False]


def test_on_change_with_a_threshold_compares_to_the_last_stored_value():
    flt = StrategyFilter(policy("on_change", threshold=5))

    assert flt.accept(state(Decimal(100)), 0.0) is True
    assert flt.accept(state(Decimal(103)), 1.0) is False
    assert flt.accept(state(Decimal(105)), 2.0) is True
    assert flt.accept(state(Decimal(101)), 3.0) is False  # 4 away from the stored 105


def test_on_change_with_threshold_zero_stores_any_difference():
    flt = StrategyFilter(policy("on_change"))

    assert flt.accept(state(Decimal(1)), 0.0) is True
    assert flt.accept(state(Decimal(1)), 1.0) is False
    assert flt.accept(state(Decimal("1.001")), 2.0) is True


def test_on_change_stores_every_change_of_a_bool_or_text():
    flt = StrategyFilter(policy("on_change", threshold=5))

    assert flt.accept(state(True), 0.0) is True
    assert flt.accept(state(True), 1.0) is False
    assert flt.accept(state(False), 2.0) is True
    assert flt.accept(state("a"), 3.0) is True
    assert flt.accept(state("a"), 4.0) is False
    assert flt.accept(state(Decimal(1)), 5.0) is True  # a bool is not the number 1
    assert flt.accept(state(True), 6.0) is True


def test_on_change_writes_a_support_value_after_the_support_time():
    flt = StrategyFilter(policy("on_change", support=60.0))

    assert flt.accept(state(Decimal(1)), 0.0) is True
    assert flt.accept(state(Decimal(1)), 3599.0) is False
    assert flt.accept(state(Decimal(1)), 3600.0) is True


def test_a_quality_change_is_always_a_change():
    on_change = StrategyFilter(policy("on_change", threshold=5))
    interval = StrategyFilter(policy("interval", interval=10.0))

    for flt in (on_change, interval):
        assert flt.accept(state(Decimal(1)), 0.0) is True
        assert flt.accept(state(Decimal(1), Quality.STALE), 1.0) is True
        assert flt.accept(state(Decimal(1), Quality.STALE), 2.0) is False


def test_interval_stores_the_first_state_and_then_after_the_interval():
    flt = StrategyFilter(policy("interval", interval=10.0))

    assert flt.accept(state(Decimal(1)), 0.0) is True
    assert flt.accept(state(Decimal(2)), 9.0) is False
    assert flt.accept(state(Decimal(3)), 10.0) is True


def settings(rules=(), raw_days=7):
    from datetime import time

    return HistorySettings(True, 30, raw_days, 2048, time(3, 30), tuple(rules))


def counter(key):
    return key == "energy"


def subject(entity_id="sensor.sgi_power", integration="sgi", device_key="1", cls="power"):
    return Subject(entity_id, integration, device_key, cls)


def test_defaults_depend_on_the_measurement_class():
    resolver = PolicyResolver(settings(), counter)

    energy = resolver.resolve(subject(cls="energy"))
    power = resolver.resolve(subject(cls="power"))

    assert energy.policy == Policy("on_change", Decimal(0), 10.0, 60.0)
    assert power.policy == Policy("interval", Decimal(0), 10.0, 60.0)
    assert energy.keep_days == power.keep_days == 7


def test_the_first_matching_rule_wins_and_decides_the_retention():
    first = Rule(
        Matcher.from_settings({"entities": ["sensor.sgi_*"]}),
        frozenset({"power"}),
        policy("on_change", threshold=5),
        30,
    )
    second = Rule(Matcher(), frozenset(), policy("every"), 99)
    resolver = PolicyResolver(settings([first, second]), counter)

    hit = resolver.resolve(subject())
    other_class = resolver.resolve(subject(cls="voltage"))
    other_entity = resolver.resolve(subject(entity_id="sensor.meter"))

    assert hit.policy.strategy == "on_change" and hit.keep_days == 30
    assert other_class.policy.strategy == "every" and other_class.keep_days == 99
    assert other_entity.policy.strategy == "every"


def test_a_rule_without_a_policy_changes_only_the_retention():
    rule = Rule(Matcher.from_settings({"integrations": ["sgi"]}), frozenset(), None, 90)
    resolver = PolicyResolver(settings([rule]), counter)

    resolved = resolver.resolve(subject(cls="energy"))

    assert resolved.policy.strategy == "on_change"
    assert resolved.keep_days == 90


def test_a_rule_can_match_a_device():
    rule = Rule(Matcher.from_settings({"devices": ["sgi/1"]}), frozenset(), policy("never"), None)
    resolver = PolicyResolver(settings([rule]), counter)

    assert resolver.resolve(subject(device_key="1")).policy.strategy == "never"
    assert resolver.resolve(subject(device_key="2")).policy.strategy == "interval"


def test_numbers_at_the_decimal_limits_do_not_raise():
    flt = StrategyFilter(policy("on_change", threshold=5))

    assert flt.accept(state(Decimal("9E+999999")), 0.0) is True
    assert flt.accept(state(Decimal("-9E+999999")), 1.0) is True

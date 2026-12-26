"""The model of an automation and the check of its configuration (Automationen 2a).

A rule is `triggers` (any of them fires), an optional `condition` (a tree of `all`, `any`,
`not` and leaves) and `actions` in order: commands to outputs, messages over the way the page
"notifications" set up, and MQTT messages to a broker resource. `parse_rules` takes what the
`automations` section holds and returns the valid rules together with the issues found; a
rule with any issue is not returned. The paths of the issues start with the index of the
rule. Nothing here looks at devices or entities: whether they exist is the engine's business.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import time
from decimal import Decimal, InvalidOperation
from typing import TypeVar

from confluxius.plugin_api.schema import Issue

MAX_RULES = 100
MAX_TRIGGERS = 10
MAX_ACTIONS = 10
MAX_DEPTH = 5
MAX_NAME = 80
MAX_TEXT = 128
MIN_INTERVAL = 10
MAX_INTERVAL = 86_400
DEFAULT_INTERVAL = 60
MAX_FOR_MINUTES = 1440
MAX_OFFSET = 180
MAX_MESSAGE = 1000  # text of a message, payload of an MQTT message
MAX_TOPIC = 256

_T = TypeVar("_T")

_ID = re.compile(r"[a-z0-9_]{1,64}")
_CLOCK = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_DAYS = {"mo": 0, "di": 1, "mi": 2, "do": 3, "fr": 4, "sa": 5, "so": 6}
_SUN_EVENTS = ("sunrise", "sunset")
_ACTIONS = ("on", "off", "pulse", "up", "down", "stop", "position", "level", "set")
_WITH_VALUE = ("position", "level")
_RESOURCE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_RULE_KEYS = frozenset(
    {"id", "name", "enabled", "min_interval_seconds", "trigger", "condition", "action"}
)

Scalar = Decimal | str


@dataclass(frozen=True, slots=True)
class ValueTrigger:
    entity: str
    above: Decimal | None
    below: Decimal | None
    equals: Scalar | None
    for_minutes: int


@dataclass(frozen=True, slots=True)
class TimeTrigger:
    at: time
    days: frozenset[int]  # Monday is 0; empty: every day


@dataclass(frozen=True, slots=True)
class SunTrigger:
    event: str  # "sunrise" | "sunset"
    offset_minutes: int


@dataclass(frozen=True, slots=True)
class ValueCond:
    entity: str
    above: Decimal | None
    below: Decimal | None
    equals: Scalar | None


@dataclass(frozen=True, slots=True)
class TimeBetween:
    start: time
    end: time


@dataclass(frozen=True, slots=True)
class SunIs:
    night: bool


@dataclass(frozen=True, slots=True)
class All:
    items: tuple


@dataclass(frozen=True, slots=True)
class AnyOf:
    items: tuple


@dataclass(frozen=True, slots=True)
class Not:
    item: object


@dataclass(frozen=True, slots=True)
class OutputAction:
    device: str
    output: str
    do: str
    value: Decimal | int | None  # int for position and level, a number for set


@dataclass(frozen=True, slots=True)
class NotifyAction:
    """A message over ntfy or Telegram; an empty title is the name of the rule."""

    title: str
    text: str


@dataclass(frozen=True, slots=True)
class MqttAction:
    """A message to the broker of an `mqtt` resource."""

    resource: str
    topic: str
    payload: str
    retain: bool
    qos: int


Action = OutputAction | NotifyAction | MqttAction


def needs_control(action: object) -> bool:
    """Whether the main switch of the control must be on: an MQTT message may switch a
    device as well, only a message to a person goes out without it."""
    return not isinstance(action, NotifyAction)


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    name: str
    enabled: bool
    min_interval_seconds: int
    triggers: tuple
    condition: object | None
    actions: tuple[Action, ...]


class _Bad(Exception):
    """A part of a rule is wrong; `reason` is the token of the issue."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _text(value: object, longest: int = MAX_TEXT) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= longest:
        raise _Bad("")
    return value


def _clock(value: object) -> time:
    match = _CLOCK.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise _Bad("")
    return time(int(match.group(1)), int(match.group(2)))


def _decimal(value: object) -> Decimal:
    if not _is_number(value):
        raise _Bad("")
    try:
        number = Decimal(str(value))
    except InvalidOperation as error:
        raise _Bad("") from error
    if not number.is_finite():
        raise _Bad("")
    return number


def _threshold(
    node: Mapping, allowed: frozenset[str]
) -> tuple[Decimal | None, Decimal | None, Scalar | None]:
    """`above`, `below` and `equals` of a value trigger or condition: exactly one is set."""
    if set(node) - allowed:
        raise _Bad("")
    given = [key for key in ("above", "below", "equals") if key in node]
    if len(given) != 1:
        raise _Bad("")
    key = given[0]
    if key == "equals" and isinstance(node["equals"], str):
        return None, None, _text(node["equals"])
    number = _decimal(node[key])
    return (
        number if key == "above" else None,
        number if key == "below" else None,
        number if key == "equals" else None,
    )


def _one_key(node: object) -> tuple[str, object]:
    if not isinstance(node, Mapping) or len(node) != 1:
        raise _Bad("")
    ((key, value),) = node.items()
    return str(key), value


def _trigger(node: object) -> ValueTrigger | TimeTrigger | SunTrigger:
    kind, body = _one_key(node)
    if not isinstance(body, Mapping):
        raise _Bad("")
    if kind == "sun":
        return _sun_trigger(body)
    if kind == "time":
        return _time_trigger(body)
    if kind == "value":
        return _value_trigger(body)
    raise _Bad("")


def _sun_trigger(body: Mapping) -> SunTrigger:
    if set(body) - {"event", "offset_minutes"} or body.get("event") not in _SUN_EVENTS:
        raise _Bad("")
    offset = body.get("offset_minutes", 0)
    if not _is_int(offset) or abs(offset) > MAX_OFFSET:
        raise _Bad("")
    return SunTrigger(str(body["event"]), int(offset))


def _time_trigger(body: Mapping) -> TimeTrigger:
    if set(body) - {"at", "days"} or "at" not in body:
        raise _Bad("")
    days = _weekdays(body["days"]) if "days" in body else frozenset()
    return TimeTrigger(_clock(body["at"]), days)


def _weekdays(days: object) -> frozenset[int]:
    if not isinstance(days, list) or not days:
        raise _Bad("")
    if any(not isinstance(day, str) or day not in _DAYS for day in days):
        raise _Bad("")
    return frozenset(_DAYS[day] for day in days)


def _value_trigger(body: Mapping) -> ValueTrigger:
    above, below, equals = _threshold(
        {k: v for k, v in body.items() if k not in ("entity", "for_minutes")},
        frozenset({"above", "below", "equals"}),
    )
    for_minutes = body.get("for_minutes", 0)
    if set(body) - {"entity", "above", "below", "equals", "for_minutes"}:
        raise _Bad("")
    if not _is_int(for_minutes) or not 0 <= for_minutes <= MAX_FOR_MINUTES:
        raise _Bad("")
    return ValueTrigger(_text(body.get("entity")), above, below, equals, int(for_minutes))


def _condition(node: object, depth: int = 1) -> object:
    """One node of a condition tree; `depth` counts this node (a leaf is 1)."""
    if depth > MAX_DEPTH:
        raise _Bad("condition_too_deep")
    kind, body = _one_key(node)
    if kind in ("all", "any"):
        if not isinstance(body, list) or not body:
            raise _Bad("")
        items = tuple(_condition(item, depth + 1) for item in body)
        return All(items) if kind == "all" else AnyOf(items)
    if kind == "not":
        if not isinstance(body, Mapping):
            raise _Bad("")
        return Not(_condition(body, depth + 1))
    if not isinstance(body, Mapping):
        raise _Bad("")
    return _leaf_condition(kind, body)


def _leaf_condition(kind: str, body: Mapping) -> ValueCond | TimeBetween | SunIs:
    """A condition that holds no other conditions."""
    if kind == "value":
        above, below, equals = _threshold(
            {k: v for k, v in body.items() if k != "entity"},
            frozenset({"above", "below", "equals"}),
        )
        return ValueCond(_text(body.get("entity")), above, below, equals)
    if kind == "time_between":
        if set(body) != {"from", "to"}:
            raise _Bad("")
        return TimeBetween(_clock(body["from"]), _clock(body["to"]))
    if kind == "sun":
        if set(body) != {"is"} or body["is"] not in ("day", "night"):
            raise _Bad("")
        return SunIs(body["is"] == "night")
    raise _Bad("")


def _action(node: object) -> Action:
    kind, body = _one_key(node)
    parse = _ACTION_KINDS.get(kind)
    if parse is None or not isinstance(body, Mapping):
        raise _Bad("")
    return parse(body)


def _text_of(body: Mapping, key: str, longest: int, *, empty: bool) -> str:
    value = body.get(key, "" if empty else None)
    if not isinstance(value, str) or len(value) > longest or (not empty and not value.strip()):
        raise _Bad("")
    if "\x00" in value:
        raise _Bad("")
    return value


def _notify_action(body: Mapping) -> NotifyAction:
    if set(body) - {"title", "text"}:
        raise _Bad("")
    return NotifyAction(
        _text_of(body, "title", MAX_TEXT, empty=True).strip(),
        _text_of(body, "text", MAX_MESSAGE, empty=False),
    )


def _mqtt_action(body: Mapping) -> MqttAction:
    if set(body) - {"resource", "topic", "payload", "retain", "qos"}:
        raise _Bad("")
    resource, topic = body.get("resource"), body.get("topic")
    if not isinstance(resource, str) or _RESOURCE.fullmatch(resource) is None:
        raise _Bad("")
    if (
        not isinstance(topic, str)
        or not 0 < len(topic) <= MAX_TOPIC
        or any(c in topic for c in "+#\x00")
        or topic.startswith("$")
    ):
        raise _Bad("")
    retain, qos = body.get("retain", False), body.get("qos", 0)
    if not isinstance(retain, bool) or qos not in (0, 1) or isinstance(qos, bool):
        raise _Bad("")
    return MqttAction(
        resource, topic, _text_of(body, "payload", MAX_MESSAGE, empty=True), retain, int(qos)
    )


def _output_action(body: Mapping) -> OutputAction:
    if set(body) - {"device", "output", "do", "value"} or body.get("do") not in _ACTIONS:
        raise _Bad("")
    do = str(body["do"])
    return OutputAction(
        _text(body.get("device")), _text(body.get("output")), do, _action_value(do, body)
    )


_ACTION_KINDS: dict[str, Callable[[Mapping], Action]] = {
    "output": _output_action,
    "notify": _notify_action,
    "mqtt": _mqtt_action,
}


def _action_value(do: str, body: Mapping) -> Decimal | int | None:
    """The `value` of an action: a whole number 0..100 for position and level, any finite
    number for set (its limits are checked by the command path), none for the others."""
    if do == "set":
        return _decimal(body.get("value"))
    if do not in _WITH_VALUE:
        if "value" in body:
            raise _Bad("")
        return None
    value = body.get("value")
    if not _is_int(value) or not 0 <= value <= 100:
        raise _Bad("")
    return int(value)


def _items(raw: object, limit: int, empty: str, many: str, wrong: str) -> list:
    if not isinstance(raw, list):
        raise _Bad(wrong if raw is not None else empty)
    if not raw:
        raise _Bad(empty)
    if len(raw) > limit:
        raise _Bad(many)
    return raw


def _rule(index: int, raw: Mapping, taken: set[str], issues: list[Issue]) -> Rule | None:
    """The rule, or None with its issues added."""
    before = len(issues)

    def bad(path: tuple, reason: str) -> None:
        issues.append(Issue((index, *path), "automation_invalid", {"reason": reason}))

    for key in raw:
        if key not in _RULE_KEYS:
            bad((str(key),), "unknown_key")
    rule_id, name, enabled, interval = _header(raw, taken, bad)
    triggers = _entries(
        raw.get("trigger"),
        _trigger,
        bad,
        "trigger",
        (MAX_TRIGGERS, "no_trigger", "too_many_triggers", "trigger_invalid"),
    )
    condition = None
    if raw.get("condition") is not None:
        try:
            condition = _condition(raw["condition"])
        except _Bad as problem:
            bad(("condition",), problem.reason or "condition_invalid")
    actions = _entries(
        raw.get("action"),
        _action,
        bad,
        "action",
        (MAX_ACTIONS, "no_action", "too_many_actions", "action_invalid"),
    )
    if len(issues) > before:
        return None
    return Rule(
        str(rule_id),
        str(name),
        bool(enabled),
        int(interval),
        tuple(triggers),
        condition,
        tuple(actions),
    )


def _header(
    raw: Mapping, taken: set[str], bad: Callable[[tuple, str], None]
) -> tuple[object, object, object, object]:
    """`id`, `name`, `enabled` and `min_interval_seconds` of a rule, each checked; a valid id
    not taken yet is added to `taken`."""
    rule_id = raw.get("id")
    if not isinstance(rule_id, str) or _ID.fullmatch(rule_id) is None:
        bad(("id",), "id_invalid")
    elif rule_id in taken:
        bad(("id",), "id_duplicate")
    else:
        taken.add(rule_id)

    name = raw.get("name")
    if not isinstance(name, str) or not 0 < len(name) <= MAX_NAME:
        bad(("name",), "name_invalid")

    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        bad(("enabled",), "enabled_invalid")

    interval = raw.get("min_interval_seconds", DEFAULT_INTERVAL)
    if not _is_int(interval) or not MIN_INTERVAL <= interval <= MAX_INTERVAL:
        bad(("min_interval_seconds",), "min_interval_invalid")
    return rule_id, name, enabled, interval


def _entries(
    raw: object,
    parse: Callable[[object], _T],
    bad: Callable[[tuple, str], None],
    key: str,
    limits: tuple[int, str, str, str],
) -> list[_T]:
    """The parsed entries of the list `key` (`trigger` or `action`). `limits`: the most
    entries, and the reasons for none, too many and an invalid entry."""
    limit, empty, many, wrong = limits
    try:
        entries = _items(raw, limit, empty, many, wrong)
    except _Bad as problem:
        bad((key,), problem.reason)
        entries = []
    parsed: list[_T] = []
    for number, entry in enumerate(entries):
        try:
            parsed.append(parse(entry))
        except _Bad:
            bad((key, number), wrong)
    return parsed


def parse_rules(raw: object) -> tuple[list[Rule], list[Issue]]:
    """The valid rules of the `automations` section and the issues of the others. `None`
    (no section) is no rules."""
    if raw is None:
        return [], []
    if not isinstance(raw, list):
        return [], [Issue((), "automation_invalid", {"reason": "not_a_list"})]
    issues: list[Issue] = []
    if len(raw) > MAX_RULES:
        issues.append(Issue((), "automation_invalid", {"reason": "too_many_rules"}))
    rules: list[Rule] = []
    taken: set[str] = set()
    for index, entry in enumerate(raw):
        if not isinstance(entry, Mapping):
            issues.append(Issue((index,), "automation_invalid", {"reason": "not_a_mapping"}))
            continue
        rule = _rule(index, entry, taken, issues)
        if rule is not None:
            rules.append(rule)
    return rules, issues


def _has_time(node: object) -> bool:
    if isinstance(node, TimeBetween):
        return True
    if isinstance(node, All | AnyOf):
        return any(_has_time(item) for item in node.items)
    return isinstance(node, Not) and _has_time(node.item)


def uses_local_time(rules: Iterable[Rule]) -> bool:
    """Whether a rule has a fixed time of day, which depends on the time zone."""
    return any(
        any(isinstance(trigger, TimeTrigger) for trigger in rule.triggers)
        or _has_time(rule.condition)
        for rule in rules
    )

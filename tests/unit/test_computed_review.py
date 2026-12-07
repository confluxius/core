"""Review and preview of a draft of a computed device."""

import asyncio
import threading
import time
from collections import Counter
from decimal import Decimal as D

import pytest
from test_computed_plugin import counted, counter, play, resetting, source, target, value

from confluxius import computed_review
from confluxius.computed_review import Checked, EditorService
from confluxius.core.catalog import CatalogError, default_catalog
from confluxius.core.registry import RegistryError
from confluxius.core.tool_errors import ToolError
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.integrations.computed.plugin import ComputedValues
from confluxius.integrations.computed.review import Finding, Preview, review
from confluxius.plugin_api import Quality, SourceValue
from confluxius.plugin_api.schema import Issue as SchemaIssue
from confluxius.plugin_api.schema import validate
from confluxius.plugins.source_watch import Reach, source_value

OWN = "computed:calc:"


def own(key):
    return OWN + key


def checked(*entries):
    """The entries as the schema leaves them."""
    settings, issues = validate(ComputedValues.settings_schema, {"values": list(entries)})
    assert issues == []
    return settings["values"]


class FakeWorld:
    def __init__(self):
        self.sources = {}  # uid -> SourceValue
        self.behaviors = {}
        self.declared = {}
        self.taken = set()  # uids the registry knows

    def add(self, uid, number=None, unit="W", behavior="measurement", **more):
        value = None if number is None else D(number)
        self.sources[uid] = SourceValue(value, None, unit, **more)
        self.behaviors[uid] = behavior
        return uid

    def source(self, uid):
        return self.sources.get(uid)

    def behavior(self, uid):
        return self.behaviors.get(uid, "")

    def label(self, uid):
        return f"label({uid})"

    def edges(self):
        return self.declared

    def check_entity(self, description):
        try:
            default_catalog().check(description)
        except CatalogError as error:
            return error.code
        return None

    def known(self, uid):
        return uid in self.taken

    def reach(self, edges):
        return Reach(edges, lambda uid: self.behavior(uid) == "total_resetting")


@pytest.fixture
def world():
    made = FakeWorld()
    made.add("x", 1)
    made.add("y", 2)
    made.add("kilo", 3, unit="kW")
    made.add("day1", 10, unit="Wh", behavior="total_resetting")
    made.add("day2", 20, unit="Wh", behavior="total_resetting")
    return made


def run(world, entries, stored=None):
    entries = checked(*entries)
    stored = None if stored is None else checked(*stored)
    keys = [e["key"] for e in entries] + [e["key"] for e in stored or []]
    return review(entries, stored, {key: own(key) for key in keys}, world, OWN)


def summary(findings):
    return [(f.severity, f.code, f.index, f.field, f.input, dict(f.params)) for f in findings]


XY = {"a": "x", "b": "y"}


def test_a_good_draft_has_no_finding_and_a_preview(world):
    findings, previews = run(world, [value("s", "a + b", XY)])

    assert findings == []
    assert (previews["s"].value, previews["s"].incomplete, previews["s"].reason) == (
        D(3),
        False,
        None,
    )


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        (
            value("v", "a + * b", XY),
            ("error", "formula_invalid", 0, "formula", None, {"position": 4}),
        ),
        (
            value("v", "a + c", {"a": "x"}),
            ("error", "unknown_name", 0, "formula", None, {"name": "c"}),
        ),
        (value("v", "1 + 2", {}), ("error", "no_inputs", 0, "formula", None, {})),
        (value("v", "a + b", XY, unit="Wh"), ("error", "unit_not_allowed", 0, "unit", None, {})),
        (
            value("v", "a", {"a": "x"}, value_behavior="total_increasing"),
            ("error", "behavior_needs_counter", 0, "value_behavior", None, {}),
        ),
        (
            value("v", "a", {"a": "x"}, measurement_class="warp"),
            ("error", "unknown_entry", 0, "measurement_class", None, {}),
        ),
        (
            counter("v", "a + b", {"a": "day1", "b": "day2"}),
            ("error", "resetting_inputs", 0, "value_behavior", None, {}),
        ),
    ],
)
def test_each_fault_is_one_finding(world, entry, expected):
    findings, previews = run(world, [entry])

    assert summary(findings) == [expected]
    assert previews["v"].value is None and previews["v"].reason == expected[1]


def test_a_doubled_input_name_is_named(world):
    entry = value("v", "a", {"a": "x"})
    entry["inputs"].append({"name": "a", "source": "y"})

    findings, _ = run(world, [entry])

    assert summary(findings) == [("error", "duplicate_input", 0, "inputs", 1, {"name": "a"})]


def test_a_doubled_key_is_refused_once(world):
    findings, previews = run(world, [value("v", "a", {"a": "x"}), value("v", "a", {"a": "y"})])

    assert summary(findings) == [("error", "duplicate_key", 1, "key", None, {})]
    assert previews["v"].value == D(1)


def test_a_cycle_names_its_values(world):
    entries = [
        value("one", "a", {"a": own("two")}, name="Eins"),
        value("two", "a", {"a": own("one")}, name="Zwei"),
        value("free", "a", {"a": "x"}),
    ]

    findings, previews = run(world, entries)

    assert [(f.code, f.index, f.field) for f in findings] == [
        ("cycle", 0, "inputs"),
        ("cycle", 1, "inputs"),
    ]
    assert findings[0].params == {"values": "Eins → Zwei → Eins"}
    assert previews["one"].reason == "cycle" and previews["free"].value == D(1)


def test_a_cycle_through_another_device_is_found(world):
    other = "computed:other:o"
    world.declared = {other: frozenset({own("v")})}
    world.add(other, 5)

    findings, _ = run(world, [value("v", "a", {"a": other}, name="Meins")])

    assert findings[0].code == "cycle"
    assert findings[0].params == {"values": f"Meins → label({other}) → Meins"}


def test_the_draft_replaces_the_own_edges(world):
    world.declared = {own("v"): frozenset({own("w")}), own("w"): frozenset({own("v")})}

    findings, previews = run(world, [value("v", "a", {"a": "x"}), value("w", "a", {"a": own("v")})])

    assert findings == []
    assert previews["w"].value == D(1)


def test_a_removed_value_takes_its_edges_along(world):
    world.declared = {own("gone"): frozenset({own("v")}), own("v"): frozenset({"x"})}

    findings, previews = run(world, [value("v", "a", {"a": own("gone")})])

    assert [f.code for f in findings] == ["source_missing"]
    assert previews["v"].reason == "source_missing"


def test_hints_do_not_refuse(world):
    entries = [
        value("v", "a + b", {"a": "x", "b": "kilo", "c": "y"}),
        value("w", "sum(a, b)", {"a": "x", "b": "gone"}),
        value("old", "a", {"a": own("removed")}),
    ]

    world.add(own("removed"), 9)  # the running device still has it

    findings, previews = run(world, entries, stored=[value("removed", "a", {"a": "x"})])

    assert {f.severity for f in findings} == {"hint"}
    assert summary(findings) == [
        ("hint", "unused_input", 0, "inputs", 2, {"name": "c"}),
        ("hint", "mixed_units", 0, "inputs", None, {"units": "W, kW"}),
        ("hint", "source_missing", 1, "inputs", 1, {"name": "b"}),
        ("hint", "source_missing", 2, "inputs", 0, {"name": "a"}),
    ]
    assert previews["w"].value == D(1) and previews["w"].incomplete
    assert (previews["old"].reason, previews["old"].names) == ("source_missing", ("a",))


def test_what_the_change_does_to_other_devices_is_a_hint(world):
    total, reader = "computed:other:total", "computed:other:reader"
    world.add(total, 1, unit="Wh", behavior="total_increasing")
    world.add(reader, 1)
    world.declared = {
        total: frozenset({own("v")}),
        own("v"): frozenset({"day1"}),
        reader: frozenset({own("gone")}),
    }

    findings, _ = run(
        world,
        [value("v", "a + b", {"a": "day1", "b": "day2"}, unit="Wh", measurement_class="energy")],
        stored=[
            value("v", "a", {"a": "day1"}, unit="Wh", measurement_class="energy"),
            value("gone", "a", {"a": "x"}, name="Weg"),
        ],
    )

    assert summary(findings) == [
        ("hint", "breaks_other", None, None, None, {"label": f"label({total})"}),
        (
            "hint",
            "read_by_other",
            None,
            None,
            None,
            {"label": f"label({reader})", "removed": "Weg"},
        ),
    ]


def test_locked_compares_values_after_the_schema_defaults(world):
    world.taken = {own("v")}  # the platform has created it
    stored = [value("v", "a", {"a": "x"}, measurement_class="other", unit="W")]

    renamed = value("v", "b * 2", {"b": "y"}, measurement_class="other", unit="W", name="Neu")
    assert run(world, [renamed], stored)[0] == []

    without_unit = value("v", "a", {"a": "x"}, measurement_class="other")
    del without_unit["unit"]  # the default "" applies: that is a change
    findings, previews = run(world, [without_unit], stored)
    assert summary(findings) == [("error", "locked", 0, "unit", None, {})]
    assert previews["v"].value == D(1)  # a rule for saving, the computation is fine

    changed = value(
        "v",
        "a",
        {"a": "x"},
        measurement_class="energy",
        unit="Wh",
        value_behavior="total_increasing",
    )
    assert [(f.code, f.field) for f in run(world, [changed], stored)[0]] == [
        ("locked", "measurement_class"),
        ("locked", "unit"),
        ("locked", "value_behavior"),
    ]


def test_a_known_key_is_refused_only_when_new(world):
    world.taken = {own("v")}
    entry = value("v", "a", {"a": "x"})

    assert run(world, [entry], stored=[entry])[0] == []
    for stored in (None, [value("w", "a", {"a": "x"})]):
        findings, _ = run(world, [entry], stored)
        assert [(f.severity, f.code, f.field) for f in findings if f.severity == "error"] == [
            ("error", "key_used", "key")
        ]


def test_previews_build_on_each_other(world):
    entries = [
        value("twice", "a * 2", {"a": own("total")}),  # listed before what it reads
        value("total", "sum(a, b)", {"a": "x", "b": "gone"}),
        counter("meter", "a", {"a": own("total")}),
    ]

    _, previews = run(world, entries)

    assert (previews["total"].value, previews["total"].incomplete) == (D(1), True)
    assert (previews["twice"].value, previews["twice"].incomplete) == (D(2), True)
    assert (previews["meter"].value, previews["meter"].reason) == (None, "waiting")


def test_preview_reasons(world):
    world.add("asleep")

    _, previews = run(
        world,
        [
            value("waiting", "a + b", {"a": "x", "b": "asleep"}),
            value("gone", "a", {"a": "nowhere"}),
            value("zero", "a / (a - a)", {"a": "x"}),
        ],
    )

    assert {k: (p.reason, p.names) for k, p in previews.items()} == {
        "waiting": ("waiting", ("b",)),
        "gone": ("source_missing", ("a",)),
        "zero": ("no_result", ()),
    }


class Live:
    """The review world over the platform of the plugin tests."""

    def __init__(self, platform):
        self.platform = platform

    def source(self, uid):
        return source_value(self.platform.registry, self.platform.states, uid)

    def behavior(self, uid):
        try:
            return self.platform.registry.entity(uid).description.value_behavior
        except RegistryError:
            return ""

    def label(self, uid):
        return uid

    def edges(self):
        return self.platform.graph.declarations()

    def check_entity(self, description):
        try:
            self.platform.registry.catalog.check(description)
        except CatalogError as error:
            return error.code
        return None

    def known(self, uid):
        return True

    def reach(self, edges):
        return Reach(edges, lambda uid: self.behavior(uid) == "total_resetting")


def test_review_agrees_with_the_running_plugin():
    async def body(platform):
        platform.add_counters()
        first = [
            value("total", "sum(a, b)", {"a": source("a"), "b": source("b")}),
            value("replaced", "a + b", {"a": source("a"), "b": (source("c"), 7)}),
            value("days", "a + b", {"a": counted("day1"), "b": counted("day2")}),
        ]
        second = [
            value("twice", "a * 2", {"a": target("total", "first")}),
            counter("strict", "a", {"a": target("total", "first")}),
            {**counter("hidden", "a", {"a": target("days", "first")})},
            resetting("single", "a / 1000", {"a": counted("day1")}),
        ]
        await platform.start(first, "first")
        running, _ = await platform.start(second, "calc")
        await platform.send("a", 5)
        await platform.send("b", None, quality=Quality.UNAVAILABLE)
        await platform.count("day1", 100)
        await platform.count("day2", 200)

        settings = checked(*second)
        targets = {e["key"]: target(e["key"]) for e in settings}
        _, previews = review(settings, settings, targets, Live(platform), OWN)

        codes = running.describe()["problems"]
        assert codes == {"hidden": "resetting_inputs"}
        for key, preview in previews.items():
            state = platform.state(key)
            if state.quality is Quality.VALID:
                assert (preview.value, preview.incomplete) == (state.value, bool(state.flags)), key
            else:
                assert preview.value is None, key
            if key in codes:
                assert preview.reason == codes[key]

    play(body)


def test_a_full_size_draft_is_reviewed_quickly(world):
    names = [f"i{n}" for n in range(32)]
    entries = []
    for n in range(100):
        used = {name: "x" for name in names}
        if n:
            used["i0"] = own(f"v{n - 1}")
        entries.append(value(f"v{n}", f"sum({', '.join(names[:12])})", used))

    started = time.perf_counter()
    _, previews = run(world, entries)

    assert time.perf_counter() - started < 1.0
    assert previews["v99"].value is not None


def test_a_device_needs_a_value(world):
    findings, previews = run(world, [])

    assert summary(findings) == [("error", "no_values", None, None, None, {})]
    assert previews == {}


def translator():
    made = Translator()
    made.load_namespace("core", CORE_LOCALES)
    return made


def editor(reviewer=None, saved=None, plugin_of=lambda _: None):
    async def nothing(_):
        return 7, None

    return EditorService(
        catalog=default_catalog(),
        translator=translator(),
        reviewer=lambda: reviewer,
        saved=saved or nothing,
        plugin_of=plugin_of,
    )


class FakeReviewer:
    def __init__(self, checked):
        self.checked = checked
        self.asked = []

    def review(self, instance, settings, stored, draft=None):
        self.asked.append((instance, settings, stored))
        return self.checked


def test_the_catalog_names_the_units_of_every_class():
    found = editor().catalog()
    classes = {c["key"]: c for c in found["measurement_classes"]}

    assert classes["power"] == {"key": "power", "units": ["W", "kW"], "counter": False}
    assert classes["other"]["units"] is None and classes["other"]["counter"] is True
    assert "ct/kWh" in found["units"]


def test_a_check_answers_with_texts_and_numbers_as_text():
    checked_ = Checked(
        uids={"v": own("v")},
        findings=[
            Finding(
                severity="hint",
                code="unused_input",
                index=0,
                field="inputs",
                input=1,
                params={"name": "b"},
            )
        ],
        previews={
            "v": Preview(D("2.23")),
            "w": Preview(None, reason="waiting", names=("a",)),
        },
        schema=[],
    )
    saved_settings = {"values": [{"key": "v"}]}

    async def saved(_):
        return 49, {"id": "calc", "plugin": "computed", "settings": saved_settings}

    reviewer = FakeReviewer(checked_)
    reply = asyncio.run(editor(reviewer, saved).check("computed", "calc", {"values": []}, "de"))

    assert reviewer.asked == [("calc", {"values": []}, saved_settings)]
    assert reply["revision"] == 49 and reply["uids"] == {"v": own("v")}
    (finding,) = reply["findings"]
    assert (finding["severity"], finding["code"], finding["index"], finding["input"]) == (
        "hint",
        "unused_input",
        0,
        1,
    )
    assert "„b“" in finding["message"] and finding["hint"]
    assert reply["previews"]["v"] == {"value": "2.23", "incomplete": False, "reason": None}
    waiting = reply["previews"]["w"]
    assert waiting["value"] is None
    assert (waiting["reason"]["code"], waiting["reason"]["names"]) == ("waiting", ["a"])
    assert waiting["reason"]["message"] != "core.computed.reason.waiting"


def test_findings_of_the_schema_keep_their_place():
    issues = [
        SchemaIssue(("values", 2, "inputs", 1, "source"), "required"),
        SchemaIssue(("values",), "required"),
    ]
    reviewer = FakeReviewer(Checked({}, [], {}, issues))

    reply = asyncio.run(editor(reviewer).check("computed", "calc", {}, "de"))

    assert [
        (f["severity"], f["code"], f["index"], f["field"], f["input"]) for f in reply["findings"]
    ] == [
        ("error", "required", 2, "inputs", 1),
        ("error", "required", None, None, None),
    ]
    assert reply["findings"][0]["message"] and reply["previews"] == {}


@pytest.mark.parametrize(
    ("plugin", "entry", "running", "code"),
    [
        ("meter", None, None, "unknown_plugin"),
        ("computed", {"plugin": "meter"}, "meter", "id_taken"),
        ("computed", None, "computed", "from_yaml"),
        ("computed", None, "awattar", "id_taken"),
    ],
)
def test_what_cannot_be_checked(plugin, entry, running, code):
    async def saved(_):
        return 1, entry

    service = editor(FakeReviewer(None), saved, lambda _: running)

    with pytest.raises(ToolError) as refused:
        asyncio.run(service.check(plugin, "calc", {}, "de"))
    assert refused.value.code == code


def test_without_a_platform_nothing_is_checked():
    with pytest.raises(ToolError) as refused:
        asyncio.run(editor().check("computed", "calc", {}, "de"))
    assert refused.value.code == "not_available"


def test_checks_run_one_after_the_other_and_leave_room_between():
    running, seen, started = [0], [], []

    async def saved(_):
        running[0] += 1
        seen.append(running[0])
        await asyncio.sleep(0.01)
        running[0] -= 1
        return 1, None

    class Slow(FakeReviewer):
        def review(self, instance, settings, stored, draft=None):
            started.append(time.perf_counter())
            time.sleep(0.05)
            return super().review(instance, settings, stored)

    service = editor(Slow(Checked({}, [], {}, [])), saved)

    async def two():
        await asyncio.gather(*(service.check("computed", "c", {}, "de") for _ in range(2)))

    asyncio.run(two())

    assert seen == [1, 1]
    assert started[1] - started[0] >= 0.05 * 3  # the platform gets time for its data in between


def test_every_reason_has_its_text_in_both_languages():
    made = translator()
    for language in ("de", "en"):
        for code in (
            "waiting",
            "source_missing",
            "no_result",
            "failed",
            "cycle",
            "resetting_inputs",
            "counter_replacement",
            "formula_invalid",
            "unknown_name",
            "duplicate_input",
            "no_inputs",
            "unknown_entry",
            "unit_not_allowed",
            "behavior_needs_counter",
        ):
            key = f"core.computed.reason.{code}"
            assert made.translate(key, language) != key, (language, key)


def test_a_counter_replacement_is_refused_but_previewed_as_it_runs(world):
    findings, previews = run(
        world, [counter("v", "a", {"a": ("day1", 0)}), value("w", "a * 2", {"a": own("v")})]
    )

    assert summary(findings) == [("error", "counter_replacement", 0, "inputs", 0, {})]
    assert (previews["v"].value, previews["v"].reason) == (D(10), None)
    assert previews["w"].value == D(20)


def test_a_value_the_platform_never_created_can_be_corrected(world):
    stored = [value("v", "a", {"a": "x"}, unit="kw")]  # the catalog refuses "kw"

    findings, previews = run(world, [value("v", "a", {"a": "x"}, unit="kW")], stored)

    assert findings == []
    assert previews["v"].value == D(1)


class CountedEdges(dict):
    """An edge map that counts how often the sources of a target are looked up."""

    def __init__(self, edges, looked_up):
        super().__init__(edges)
        self.looked_up = looked_up

    def __getitem__(self, key):
        self.looked_up[key] += 1
        return super().__getitem__(key)

    def get(self, key, default=None):
        self.looked_up[key] += 1
        return super().get(key, default)


class Asked:
    def __init__(self, reach, targets):
        self.reach, self.targets = reach, targets

    def cyclic(self, of):
        self.targets.add(of)
        return self.reach.cyclic(of)

    def origins(self, of):
        self.targets.add(of)
        return self.reach.origins(of)


class Counting(FakeWorld):
    def __init__(self):
        super().__init__()
        self.judged = set()  # targets whose cycles or origins were asked for
        self.looked_up = Counter()

    def reach(self, edges):
        return Asked(super().reach(CountedEdges(edges, self.looked_up)), self.judged)


def test_only_devices_that_read_this_one_are_looked_at():
    world = Counting()
    world.add("x", 1)
    for n in range(300):  # other computed devices with nothing to do with the draft
        world.declared[f"computed:far:v{n}"] = frozenset({"x"})
    world.declared["computed:near:a"] = frozenset({own("v")})
    world.declared["computed:near:b"] = frozenset({"computed:near:a"})

    run(world, [value("v", "a", {"a": "x"})])

    assert {uid for uid in world.judged if uid.startswith("computed:far:")} == set()
    assert {"computed:near:a", "computed:near:b"} <= world.judged


def test_the_graph_is_walked_once_however_long_the_chains_are():
    """The draft's graph and the current one, each at most once per target: a walk per
    value would look the first link of a chain up a hundred times."""
    world = Counting()
    world.add("x", 1, unit="Wh", behavior="total_increasing")
    energy = {"measurement_class": "energy", "unit": "Wh"}
    previous = own("v99")
    for n in range(100):
        world.declared[f"computed:near:v{n}"] = frozenset({previous})
        previous = f"computed:near:v{n}"
        world.add(previous, 1, unit="Wh", behavior="total_increasing")
    entries = [
        {**counter(f"v{n}", "a", {"a": own(f"v{n - 1}") if n else "x"}), **energy}
        for n in range(100)
    ]

    run(world, entries)

    assert max(world.looked_up.values()) <= 4  # two graphs, a test and a read in each


def test_a_change_breaks_a_device_further_down_the_chain(world):
    first, second = "computed:other:first", "computed:other:second"
    world.add(first, 1)
    world.add(second, 1, unit="Wh", behavior="total_increasing")
    world.declared = {
        first: frozenset({own("v")}),
        second: frozenset({first}),
        own("v"): frozenset({"day1"}),
    }
    energy = {"measurement_class": "energy", "unit": "Wh"}

    findings, _ = run(
        world,
        [value("v", "a + b", {"a": "day1", "b": "day2"}, **energy)],
        stored=[value("v", "a", {"a": "day1"}, **energy)],
    )

    assert [(f.code, f.params["label"]) for f in findings if f.code == "breaks_other"] == [
        ("breaks_other", f"label({second})")
    ]


def test_a_full_size_draft_among_full_size_devices_is_reviewed_quickly(world):
    names = [f"i{n}" for n in range(32)]
    for device in ("one", "two"):
        previous = "day1"
        for n in range(100):
            target_ = f"computed:{device}:v{n}"
            world.add(target_, 1, unit="Wh", behavior="total_increasing")
            world.declared[target_] = frozenset({previous, *(f"day{k}" for k in range(1, 32))})
            previous = target_
    entries = []
    for n in range(100):
        used = {name: f"day{k + 1}" for k, name in enumerate(names)}
        if n:
            used["i0"] = own(f"v{n - 1}")
        entries.append(counter(f"v{n}", f"sum({', '.join(names[:12])})", used))

    started = time.perf_counter()
    run(world, entries)

    assert time.perf_counter() - started < 0.5


def test_the_advice_for_a_refused_counter_does_not_lead_into_the_lock():
    made = translator()
    for code in ("resetting_inputs", "counter_replacement"):
        assert "neuen Wert" in made.translate(f"core.computed.advice.{code}", "de"), code
        assert "new value" in made.translate(f"core.computed.advice.{code}", "en"), code


def test_the_schema_of_a_draft_is_checked_beside_the_event_loop(monkeypatch):
    """It is most of the time a large check takes, and it only looks at the request."""
    threads, drafts = [], []
    real = computed_review.read_draft

    def read_draft(settings):
        threads.append(threading.current_thread())
        return real(settings)

    class Taking(FakeReviewer):
        def review(self, instance, settings, stored, draft=None):
            drafts.append(draft)
            return super().review(instance, settings, stored)

    monkeypatch.setattr(computed_review, "read_draft", read_draft)
    service = editor(Taking(Checked({}, [], {}, [])))
    settings = {"values": [value("v", "a", {"a": "x"})]}

    asyncio.run(service.check("computed", "calc", settings, "de"))

    assert len(threads) == 1 and threads[0] is not threading.main_thread()
    assert drafts == [real(settings)]  # and it is not checked a second time

import pytest

from confluxius.plugin_api.schema import Field, Issue, Secret, validate

SCHEMA = Field(
    kind="object",
    fields={
        "host": Field(kind="string", required=True),
        "port": Field(kind="integer", minimum=1, maximum=65535, default=502),
        "factor": Field(kind="number", default=1.0),
        "enabled": Field(kind="boolean", default=True),
        "parity": Field(kind="choice", choices=("none", "even", "odd"), default="none"),
        "token": Field(kind="string", secret=True),
        "retry": Field(kind="object", fields={"count": Field(kind="integer", default=3)}),
        "tags": Field(kind="list", item=Field(kind="string"), default=[]),
    },
)


def test_valid_data_gets_defaults_including_nested_ones():
    value, issues = validate(SCHEMA, {"host": "10.0.0.5", "factor": 2})
    assert issues == []
    assert value == {
        "host": "10.0.0.5",
        "port": 502,
        "factor": 2,
        "enabled": True,
        "parity": "none",
        "token": None,
        "retry": {"count": 3},
        "tags": [],
    }


def test_missing_required_field_is_reported_with_its_path():
    _, issues = validate(SCHEMA, {})
    assert issues == [Issue(("host",), "required")]


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"port": "502"}, Issue(("port",), "wrong_type", {"expected": "a whole number"})),
        ({"port": True}, Issue(("port",), "wrong_type", {"expected": "a whole number"})),
        ({"port": 1.5}, Issue(("port",), "wrong_type", {"expected": "a whole number"})),
        ({"factor": "x"}, Issue(("factor",), "wrong_type", {"expected": "a number"})),
        ({"enabled": "yes"}, Issue(("enabled",), "wrong_type", {"expected": "true or false"})),
        ({"host": 5}, Issue(("host",), "wrong_type", {"expected": "text"})),
        ({"port": 0}, Issue(("port",), "too_small", {"minimum": 1})),
        ({"port": 70000}, Issue(("port",), "too_large", {"maximum": 65535})),
        (
            {"parity": "mark"},
            Issue(("parity",), "not_in_choices", {"choices": "none, even, odd"}),
        ),
        ({"retry": 5}, Issue(("retry",), "wrong_type", {"expected": "a group of settings"})),
        (
            {"retry": {"count": "x"}},
            Issue(("retry", "count"), "wrong_type", {"expected": "a whole number"}),
        ),
        ({"tags": "a"}, Issue(("tags",), "wrong_type", {"expected": "a list"})),
        ({"tags": ["a", 7]}, Issue(("tags", 1), "wrong_type", {"expected": "text"})),
        ({"hots": "typo"}, Issue(("hots",), "unknown_key")),
    ],
)
def test_each_kind_of_mistake_yields_one_precise_issue(data, expected):
    _, issues = validate(SCHEMA, {"host": "h", **data})
    assert issues == [expected]


def test_all_issues_are_collected_not_just_the_first():
    _, issues = validate(SCHEMA, {"port": 0, "parity": "mark"})
    assert [issue.code for issue in issues] == ["required", "too_small", "not_in_choices"]


def test_secret_field_is_wrapped_and_never_shown():
    value, issues = validate(SCHEMA, {"host": "h", "token": "s3cr3t"})
    assert issues == []
    assert isinstance(value["token"], Secret)
    assert value["token"].reveal() == "s3cr3t"
    assert "s3cr3t" not in repr(value)
    assert "s3cr3t" not in f"{value['token']}"


def test_issues_never_contain_the_offending_value():
    _, issues = validate(SCHEMA, {"host": "h", "port": "s3cr3t", "parity": "s3cr3t"})
    assert "s3cr3t" not in repr(issues)


def test_top_level_must_be_a_group():
    value, issues = validate(SCHEMA, ["not", "a", "mapping"])
    assert value is None
    assert issues == [Issue((), "wrong_type", {"expected": "a group of settings"})]


def test_invalid_schema_definitions_are_rejected_early():
    with pytest.raises(ValueError):
        Field(kind="text")
    with pytest.raises(ValueError):
        Field(kind="list")


def test_defaults_are_not_shared_between_calls():
    first, _ = validate(SCHEMA, {"host": "h"})
    first["tags"].append("changed")
    second, _ = validate(SCHEMA, {"host": "h"})
    assert second["tags"] == []


def test_default_of_a_secret_field_is_wrapped():
    schema = Field(
        kind="object",
        fields={"token": Field(kind="string", secret=True, default="s3cr3t")},
    )
    value, issues = validate(schema, {})
    assert issues == []
    assert value["token"] == Secret("s3cr3t")
    assert "s3cr3t" not in repr(value)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_nan_and_infinity_are_rejected(value):
    _, issues = validate(Field(kind="number"), value)
    assert [i.code for i in issues] == ["not_finite"]


def test_required_group_must_be_present():
    schema = Field(
        kind="object",
        fields={"g": Field(kind="object", required=True, fields={"x": Field(kind="integer")})},
    )
    _, issues = validate(schema, {})
    assert [(i.path, i.code) for i in issues] == [(("g",), "required")]


def test_required_list_item_must_not_be_empty():
    schema = Field(kind="list", item=Field(kind="string", required=True))
    _, issues = validate(schema, ["a", None])
    assert [(i.path, i.code) for i in issues] == [((1,), "required")]


@pytest.mark.parametrize(
    "field",
    [
        {"kind": "integer", "minimum": 1, "maximum": 5, "default": 9},
        {"kind": "number", "minimum": 1.0, "default": 0.5},
        {"kind": "choice", "choices": ("a", "b"), "default": "c"},
    ],
)
def test_default_outside_its_own_bounds_is_a_schema_error(field):
    with pytest.raises(ValueError):
        Field(**field)


def test_pattern_mismatch_does_not_quote_value():
    schema = Field(kind="object", fields={"id": Field(kind="string", pattern=r"[a-z]+")})
    _, issues = validate(schema, {"id": "Geheim1"})
    assert issues == [Issue(("id",), "pattern_mismatch")]
    _, issues = validate(schema, {"id": "abc"})
    assert issues == []


def test_pattern_applies_to_secret_strings():
    schema = Field(kind="object", fields={"id": Field(kind="string", secret=True, pattern=r"\d+")})
    _, issues = validate(schema, {"id": "nope"})
    assert issues == [Issue(("id",), "pattern_mismatch")]


def test_hidden_field_is_not_required_and_rejects_values():
    schema = Field(
        kind="object",
        fields={
            "mode": Field(kind="choice", choices=("cloud", "local"), default="cloud"),
            "host": Field(kind="string", required=True, visible_when={"mode": "local"}),
        },
    )
    data, issues = validate(schema, {"mode": "cloud"})
    assert issues == [] and "host" not in data
    _, issues = validate(schema, {"mode": "cloud", "host": "x"})
    assert issues == [Issue(("host",), "not_applicable")]
    _, issues = validate(schema, {"mode": "local"})
    assert issues == [Issue(("host",), "required")]


def test_visibility_uses_defaults_of_omitted_siblings():
    schema = Field(
        kind="object",
        fields={
            "mode": Field(kind="choice", choices=("cloud", "local"), default="cloud"),
            "region": Field(kind="string", default="eu", visible_when={"mode": "cloud"}),
            "host": Field(kind="string", default="h", visible_when={"mode": "local"}),
        },
    )
    data, issues = validate(schema, {})
    assert issues == [] and data == {"mode": "cloud", "region": "eu"}


def test_visible_when_needs_every_condition():
    schema = Field(
        kind="object",
        fields={
            "a": Field(kind="boolean", default=False),
            "b": Field(kind="boolean", default=False),
            "c": Field(kind="string", visible_when={"a": True, "b": True}),
        },
    )
    _, issues = validate(schema, {"a": True, "c": "x"})
    assert issues == [Issue(("c",), "not_applicable")]
    _, issues = validate(schema, {"a": True, "b": True, "c": "x"})
    assert issues == []


def test_choice_from_runtime_source_accepts_any_text():
    schema = Field(kind="object", fields={"site": Field(kind="choice", options_from="sites")})
    _, issues = validate(schema, {"site": "abc"})
    assert issues == []
    _, issues = validate(schema, {"site": 3})
    assert issues == [Issue(("site",), "wrong_type", {"expected": "text"})]


def test_any_kind_passes_value_through():
    schema = Field(kind="object", fields={"raw": Field(kind="any", default={})})
    data, issues = validate(schema, {"raw": {"a": [1, 2]}})
    assert data == {"raw": {"a": [1, 2]}} and issues == []
    data, issues = validate(schema, {})
    assert data == {"raw": {}} and issues == []


def test_field_definition_errors():
    with pytest.raises(ValueError):
        Field(kind="integer", pattern="a")
    with pytest.raises(ValueError):
        Field(kind="string", options_from="x")
    with pytest.raises(ValueError):
        Field(kind="choice", choices=("a",), options_from="x")
    with pytest.raises(ValueError):
        Field(kind="string", pattern="(")


def test_choice_default_with_runtime_source_is_not_checked_against_choices():
    assert Field(kind="choice", options_from="sites", default="anything").default == "anything"


CHAINED = Field(
    kind="object",
    fields={
        "mode": Field(kind="choice", choices=("simple", "expert"), default="simple"),
        "transport": Field(
            kind="choice", choices=("tcp", "rtu"), default="tcp", visible_when={"mode": "expert"}
        ),
        "port": Field(kind="integer", default=502, visible_when={"transport": "tcp"}),
        "flag": Field(kind="boolean", default=False),
        "extra": Field(kind="integer", visible_when={"flag": True}),
        "count": Field(kind="integer", default=1),
        "one": Field(kind="string", visible_when={"count": True}),
    },
)


def test_visibility_follows_hidden_fields():
    data, issues = validate(CHAINED, {"mode": "simple"})
    assert "transport" not in data and "port" not in data
    assert issues == []


def test_visibility_is_type_strict():
    _data, issues = validate(CHAINED, {"count": 1, "one": "x"})
    assert [(i.path, i.code) for i in issues] == [(("one",), "not_applicable")]


def test_visibility_cycle_is_hidden():
    cyclic = Field(
        kind="object",
        fields={
            "a": Field(kind="integer", default=1, visible_when={"b": 1}),
            "b": Field(kind="integer", default=1, visible_when={"a": 1}),
        },
    )
    data, issues = validate(cyclic, {})
    assert data == {} and issues == []


def test_visible_when_with_a_tuple_means_one_of():
    spec = Field(
        kind="object",
        fields={
            "kind": Field(kind="choice", choices=("a", "b", "c"), default="a"),
            "extra": Field(kind="string", default="", visible_when={"kind": ("a", "b")}),
        },
    )
    assert validate(spec, {"kind": "b", "extra": "x"})[1] == []
    _, issues = validate(spec, {"kind": "c", "extra": "x"})
    assert [i.code for i in issues] == ["not_applicable"]


# --- texts for the entries of a list ---------------------------------------------------------


def test_the_entries_of_a_choice_and_of_a_small_whole_range_can_have_texts():
    choice = Field(kind="choice", choices=("a", "b"), option_keys={"a": "o.a", "b": "o.b"})
    whole = Field(kind="integer", minimum=0, maximum=1, option_keys={"0": "o.0", "1": "o.1"})
    assert choice.option_keys["a"] == "o.a" and whole.option_keys["1"] == "o.1"
    assert validate(whole, 1) == (1, [])  # the value stays what it was


@pytest.mark.parametrize(
    "arguments",
    [
        {"kind": "choice", "choices": ("a", "b"), "option_keys": {"a": "o.a"}},
        {"kind": "choice", "choices": ("a",), "option_keys": {"a": "o.a", "b": "o.b"}},
        {"kind": "choice", "options_from": "ports", "option_keys": {"a": "o.a"}},
        {"kind": "integer", "minimum": 0, "maximum": 1, "option_keys": {"0": "o.0"}},
        {"kind": "integer", "minimum": 0, "option_keys": {"0": "o.0"}},
        # a wider range is typed, not chosen: its texts would never be seen
        {
            "kind": "integer",
            "minimum": 0,
            "maximum": 5,
            "option_keys": {str(i): "o" for i in range(6)},
        },
        {"kind": "string", "option_keys": {"a": "o.a"}},
    ],
)
def test_texts_have_to_fit_the_entries_exactly(arguments):
    with pytest.raises(ValueError, match="option_keys"):
        Field(**arguments)

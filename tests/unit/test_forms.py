import pytest

from confluxius.plugin_api.forms import (
    FieldError,
    Form,
    FormStep,
    Option,
    check_form,
    check_step,
    step_schema,
)
from confluxius.plugin_api.schema import Field

SCHEMA = Field(
    kind="object",
    fields={
        "token": Field(kind="string", required=True, secret=True, label_key="field.token"),
        "site": Field(kind="choice", options_from="sites", required=True),
    },
)


def test_check_form_finds_missing_and_doubled_fields():
    good = Form(
        steps=(FormStep("auth", "step.auth", ("token",)), FormStep("site", "step.site", ("site",)))
    )
    assert check_form(good, SCHEMA) == []
    bad = Form(steps=(FormStep("auth", "step.auth", ("token", "token")),))
    assert check_form(bad, SCHEMA) == [
        "field 'token' appears in more than one step",
        "field 'site' appears in no step",
    ]


def test_check_form_finds_unknown_fields():
    form = Form(steps=(FormStep("auth", "step.auth", ("token", "site", "ghost")),))
    assert check_form(form, SCHEMA) == ["step 'auth' names unknown field 'ghost'"]


def test_step_schema_contains_only_its_fields():
    form = Form(
        steps=(FormStep("auth", "step.auth", ("token",)), FormStep("site", "step.site", ("site",)))
    )
    assert list(step_schema(form, SCHEMA, "site").fields) == ["site"]
    assert step_schema(form, SCHEMA, "site").kind == "object"


def test_step_schema_unknown_step():
    with pytest.raises(KeyError):
        step_schema(Form(steps=()), SCHEMA, "nope")


def test_option_and_field_error_are_plain_values():
    assert Option("a", "label.a").value == "a"
    assert FieldError(("site",), "bad").params == {}


def test_check_step_sees_earlier_steps():
    schema = Field(
        kind="object",
        fields={
            "kind": Field(kind="choice", choices=("a", "b"), required=True),
            "port": Field(kind="integer", required=True, visible_when={"kind": "a"}),
        },
    )
    form = Form(steps=(FormStep("one", "t.one", ("kind",)), FormStep("two", "t.two", ("port",))))
    assert check_step(form, schema, "two", {"kind": "b"}) == []
    assert [(i.path, i.code) for i in check_step(form, schema, "two", {"kind": "a"})] == [
        (("port",), "required")
    ]
    with pytest.raises(KeyError):
        check_step(form, schema, "missing", {})

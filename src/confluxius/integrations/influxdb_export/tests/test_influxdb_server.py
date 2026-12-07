import base64
import json
from pathlib import Path

import pytest

from confluxius.integrations.influxdb_export.server import Kind, Target, classify, write_request
from confluxius.plugin_api import Secret

FIXTURES = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "influxdb"
RECORDED = [
    (version, case)
    for version in (1, 2)
    for case in json.loads((FIXTURES / f"v{version}.json").read_text("utf-8"))["cases"]
]
# answers to written lines; those to an empty write (the connection test) stand apart
CASES = [(v, c) for v, c in RECORDED if not c["case"].startswith("empty_")]
EMPTY = [(v, c) for v, c in RECORDED if c["case"].startswith("empty_")]
IDS = [f"v{version}-{case['case']}" for version, case in CASES]

EXPECTED = {
    "ok": Kind.OK,
    "bad_password": Kind.AUTH,
    "no_credentials": Kind.AUTH,
    "no_write_permission": Kind.AUTH,
    "unknown_database": Kind.UNKNOWN_TARGET,
    "unknown_org": Kind.UNKNOWN_TARGET,
    "unknown_retention_policy": Kind.UNKNOWN_TARGET,
    "too_large": Kind.TOO_LARGE,
}
CAUSES = {
    "type_conflict": "type_conflict",
    "retention": "outside_retention",
    "unparsable": "unparsable",
}


@pytest.mark.parametrize(("version", "case"), CASES, ids=IDS)
def test_a_recorded_answer(version, case):
    answer = classify(version, case["status"], case["body"].encode(), case["retry_after"])
    name = case["case"]
    if name in EXPECTED:
        assert answer.kind is EXPECTED[name]
        return
    assert name.startswith(tuple(CAUSES))
    assert answer.kind in (Kind.PARTIAL, Kind.REJECTED)
    if (
        name == "type_conflict_and_retention"
    ):  # a mixed answer may name either, never retention only
        assert answer.cause != "outside_retention"
    else:
        assert answer.cause == next(c for prefix, c in CAUSES.items() if name.startswith(prefix))
    if answer.kind is Kind.PARTIAL:  # only a count that matches what was read back
        assert answer.rejected == case["rejected"]


@pytest.mark.parametrize(("version", "case"), EMPTY, ids=[f"v{v}-{c['case']}" for v, c in EMPTY])
def test_an_empty_write_stores_nothing(version, case):
    assert case["stored"] == 0


@pytest.mark.parametrize("version", [1, 2])
def test_every_answer_to_an_empty_write_shows_an_influxdb(version):
    cases = [c for v, c in EMPTY if v == version]
    assert len(cases) >= 8
    assert all("x-influxdb-version" in c["marker"] for c in cases)


@pytest.mark.parametrize("version", [1, 2])
def test_a_count_is_believed_only_where_every_recording_confirms_it(version):
    recorded = [
        (case, classify(version, case["status"], case["body"].encode()))
        for number, case in CASES
        if number == version
    ]
    partial = {answer.cause for _case, answer in recorded if answer.kind is Kind.PARTIAL}

    assert partial == {"outside_retention"}
    # the rest was read back as written at least once, also across two shard groups
    assert {
        case["case"] for case, a in recorded if a.cause in partial and case["others_written"]
    } == {
        "retention_mixed",
        "retention_across_shards",
    }


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize(
    ("status", "body"),
    [
        (200, b"<html>"),
        (201, b""),
        (301, b""),
        (400, b""),
        (400, b'{"error":"something new"}'),
        (400, b'{"error":"partial write: max-values-per-tag limit exceeded dropped=3"}'),
        (400, b'{"error":"partial write: shard 5 is pending deletion dropped=3"}'),
        (
            400,
            b'{"message":"failure writing points to database: partial write: shard 5 dropped=3"}',
        ),
        (400, b"\xff\xfe"),
        (400, b"partial write: points beyond retention policy dropped=3"),
        (400, b'["partial write: field type conflict: x"]'),
        (400, b'{"error":5,"message":null}'),
        (400, b"[" * 100_000),
        (422, b""),
        (429, b""),
        (500, b"boom"),
        (500, b'{"error":"partial write: field type conflict: x dropped=1"}'),
        (503, b""),
    ],
)
def test_what_is_not_known_waits(version, status, body):
    assert classify(version, status, body).kind is Kind.RETRY


@pytest.mark.parametrize(
    "body",
    [
        (
            b'{"error":"partial write: unable to parse \'m text=\\"partial write: points beyond '
            b'retention policy dropped=1\\"\': bad dropped=0"}'
        ),
        b'{"error":"partial write: field type conflict: points beyond retention policy dropped=1"}',
    ],
)
def test_words_of_a_sent_line_never_make_an_answer_a_retention_one(body):
    answer = classify(1, 400, body)

    assert (answer.kind, answer.cause != "outside_retention") == (Kind.REJECTED, True)


def test_a_retention_count_of_zero_is_not_a_partial_write():
    body = b'{"error":"partial write: points beyond retention policy dropped=0"}'

    assert classify(1, 400, body).kind is Kind.REJECTED


def test_the_cause_is_our_own_word_not_the_servers_text():
    assert classify(2, 503, b'{"message":"secret line"}').cause == "status_503"
    assert classify(1, 401, b'{"error":"secret line"}').cause == "auth"


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("5", 5.0),
        ("99999", 3600.0),
        ("9" * 5000, 3600.0),
        ("0", None),
        ("-3", None),
        ("1.5", None),
        ("²", None),
        ("٣", None),
        ("５", None),
        ("soon", None),
        (None, None),
    ],
)
def test_retry_after(text, seconds):
    assert classify(1, 503, b"", text).retry_after == seconds


def headers_of(target):
    return dict(write_request(target)[2])


def test_version_1_logs_in_with_a_header_not_in_the_address():
    target = Target(version=1, database="db", username="ü", password=Secret("p:w"))
    path, query, headers = write_request(target)

    assert (path, query) == ("/write", {"db": "db", "precision": "ms"})
    assert ("Authorization", "Basic " + base64.b64encode("ü:p:w".encode()).decode()) in headers
    assert ("Content-Type", "text/plain; charset=utf-8") in headers


def test_version_1_without_a_user_sends_no_login():
    assert "Authorization" not in headers_of(Target(version=1, database="db"))


def test_a_retention_policy_is_passed_on():
    target = Target(version=1, database="db", retention_policy="long")

    assert write_request(target)[1] == {"db": "db", "precision": "ms", "rp": "long"}


def test_version_2_sends_org_bucket_and_token():
    target = Target(version=2, org="home", bucket="data", token=Secret("t0k"))
    path, query, _headers = write_request(target)

    assert (path, query) == ("/api/v2/write", {"org": "home", "bucket": "data", "precision": "ms"})
    assert headers_of(target)["Authorization"] == "Token t0k"


def test_a_target_does_not_show_its_secrets():
    assert "hunter2" not in repr(
        Target(version=2, token=Secret("hunter2"), password=Secret("hunter2"))
    )

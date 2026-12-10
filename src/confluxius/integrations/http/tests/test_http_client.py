import asyncio
import base64
import re

import pytest

from confluxius.integrations.http.client import (
    MAX_BODY_BYTES,
    MAX_COOKIES,
    MAX_HEADER_BYTES,
    MAX_HEADER_LINES,
    HttpClient,
)
from confluxius.integrations.http.plugin import HttpAdapter
from confluxius.plugin_api import CommunicationError, Credentials, Secret


class FakeLink:
    """Link that answers every send with the next scripted answer.

    An answer is an iterable of chunks (bytes, or an exception to raise from
    receive_some). An exception instead of an answer is raised from send."""

    address = ""

    def __init__(self, *answers, credentials=None, peer="device.local"):
        self._answers = list(answers)
        self._chunks = iter(())
        self.credentials = credentials
        self.peer = peer
        self.memo = {}
        self.sent = []
        self.resets = 0
        self.read = 0

    async def send(self, data):
        self.sent.append(bytes(data))
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        self._chunks = iter(answer)

    async def receive(self, size):
        raise AssertionError("an HTTP client never reads a fixed size")

    async def receive_some(self):
        item = next(self._chunks, None)
        if item is None:
            raise CommunicationError("response_timeout")
        if isinstance(item, Exception):
            raise item
        self.read += len(item)
        return item

    def reset(self):
        self.resets += 1


def response(status=200, headers=(), body=b"", reason="OK", version="1.1"):
    head = f"HTTP/{version} {status} {reason}\r\n"
    lines = list(headers)
    if not any(h.lower().startswith("content-length") for h in lines):
        lines.append(f"Content-Length: {len(body)}")
    return (head + "".join(f"{line}\r\n" for line in lines) + "\r\n").encode("latin-1") + body


def run(coro):
    return asyncio.run(coro)


def get(link, path="/x", **kwargs):
    return run(HttpClient(link).get(path, **kwargs))


def header_of(sent: bytes, name: str) -> str | None:
    found = re.search(rb"\r\n" + name.encode() + rb": ([^\r]*)\r\n", sent, re.IGNORECASE)
    return found.group(1).decode("latin-1") if found else None


def test_get_sends_host_and_parses_a_content_length_response():
    link = FakeLink([response(body=b"hello", headers=["X-A: b", "x-a: c"])], peer="dev:8080")
    result = get(link, "/status", query={"id": "1"})
    assert link.sent[0].startswith(b"GET /status?id=1 HTTP/1.1\r\n")
    assert header_of(link.sent[0], "Host") == "dev:8080"
    assert header_of(link.sent[0], "User-Agent") == "confluxius"
    assert (result.status, result.reason, result.body) == (200, "OK", b"hello")
    assert result.header_values("x-a") == ("b", "c")
    assert link.resets == 0


def test_response_in_small_pieces_is_assembled():
    raw = response(body=b"0123456789")
    link = FakeLink([raw[i : i + 3] for i in range(0, len(raw), 3)])
    assert get(link).body == b"0123456789"
    assert link.resets == 0


def test_chunked_response_is_assembled():
    raw = (
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
        b"5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n"
    )
    link = FakeLink([raw])
    assert get(link).body == b"hello world"
    assert link.resets == 0


def test_connection_close_in_the_response_resets_the_link():
    link = FakeLink([response(body=b"x", headers=["Connection: close"])])
    assert get(link).body == b"x"
    assert link.resets == 1


def test_informational_response_is_skipped():
    link = FakeLink([b"HTTP/1.1 100 Continue\r\n\r\n" + response(body=b"ok")])
    result = get(link)
    assert (result.status, result.body) == (200, b"ok")


def test_trailing_data_after_the_response_resets_the_link():
    link = FakeLink([response(body=b"ok") + b"HTTP/1.1 200 OK\r\n"])
    assert get(link).body == b"ok"
    assert link.resets == 1


def test_http_10_response_without_keep_alive_resets_the_link():
    link = FakeLink([response(body=b"ok", version="1.0")])
    assert get(link).body == b"ok"
    assert link.resets == 1


def test_head_response_has_no_body_and_keeps_the_link():
    link = FakeLink([b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\n"])
    result = run(HttpClient(link).request("HEAD", "/"))
    assert (result.status, result.body) == (200, b"")
    assert link.resets == 0


def test_close_delimited_body_completes_on_connection_closed():
    link = FakeLink(
        [b"HTTP/1.0 200 OK\r\n\r\npart one, ", b"part two", CommunicationError("connection_closed")]
    )
    result = get(link)
    assert result.body == b"part one, part two"
    assert link.resets == 1


def test_connection_closed_inside_a_content_length_body_is_frame_error():
    link = FakeLink(
        [
            b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nabc",
            CommunicationError("connection_closed"),
        ]
    )
    with pytest.raises(CommunicationError) as info:
        get(link)
    assert (info.value.code, info.value.params) == ("frame_error", {"reason": "http"})
    assert link.resets == 1


def test_connection_closed_inside_the_head_is_frame_error():
    link = FakeLink([b"HTTP/1.1 200 OK\r\nContent-", CommunicationError("connection_closed")])
    with pytest.raises(CommunicationError) as info:
        get(link)
    assert info.value.code == "frame_error"


def test_endless_chunked_body_is_cut_at_the_limit():
    def endless():
        yield b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
        chunk = b"10000\r\n" + b"a" * 0x10000 + b"\r\n"
        while True:
            yield chunk

    link = FakeLink(endless())
    with pytest.raises(CommunicationError) as info:
        get(link)
    assert info.value.code == "response_too_large"
    assert link.resets == 1
    assert link.read <= MAX_BODY_BYTES + 65536 + 200


def test_declared_content_length_above_the_limit_is_cut_at_once():
    link = FakeLink(
        [f"HTTP/1.1 200 OK\r\nContent-Length: {MAX_BODY_BYTES + 1}\r\n\r\nabc".encode()]
    )
    with pytest.raises(CommunicationError) as info:
        get(link)
    assert info.value.code == "response_too_large"
    assert link.resets == 1


def test_body_exactly_at_the_limit_is_accepted():
    link = FakeLink([response(body=b"a" * MAX_BODY_BYTES)])
    assert len(get(link).body) == MAX_BODY_BYTES


def test_too_many_header_lines_is_response_too_large():
    lines = [f"X-{i}: v" for i in range(MAX_HEADER_LINES + 1)]
    link = FakeLink([response(headers=lines)])
    with pytest.raises(CommunicationError) as info:
        get(link)
    assert info.value.code == "response_too_large"
    assert link.resets == 1


def test_exactly_the_maximum_of_header_lines_is_accepted():
    lines = [f"X-{i}: v" for i in range(MAX_HEADER_LINES - 1)]  # plus Content-Length
    assert get(FakeLink([response(headers=lines)])).status == 200


def test_too_long_header_is_response_too_large():
    link = FakeLink([response(headers=["X-Big: " + "a" * (MAX_HEADER_BYTES + 10)])])
    with pytest.raises(CommunicationError) as info:
        get(link)
    assert info.value.code == "response_too_large"
    assert link.resets == 1


def test_invalid_response_is_frame_error_with_reason_http():
    link = FakeLink([b"this is not http\r\n\r\n"])
    with pytest.raises(CommunicationError) as info:
        get(link)
    assert (info.value.code, info.value.params) == ("frame_error", {"reason": "http"})
    assert info.value.__cause__ is None
    assert info.value.__context__ is None
    assert link.resets == 1


def test_content_encoding_gzip_is_frame_error_with_reason_encoding():
    link = FakeLink([response(headers=["Content-Encoding: gzip"], body=b"zz")])
    with pytest.raises(CommunicationError) as info:
        get(link)
    assert (info.value.code, info.value.params) == ("frame_error", {"reason": "encoding"})
    assert link.resets == 1


def test_content_encoding_identity_is_accepted():
    link = FakeLink([response(headers=["Content-Encoding: identity"], body=b"ok")])
    assert get(link).body == b"ok"


def test_response_timeout_goes_to_the_caller():
    link = FakeLink([])
    with pytest.raises(CommunicationError) as info:
        get(link)
    assert info.value.code == "response_timeout"


def test_idempotent_request_is_sent_again_after_connection_closed():
    link = FakeLink([CommunicationError("connection_closed")], [response(body=b"ok")])
    assert get(link).body == b"ok"
    assert len(link.sent) == 2
    assert link.sent[0] == link.sent[1]


def test_idempotent_request_is_sent_again_after_connection_closed_on_send():
    link = FakeLink(CommunicationError("connection_closed"), [response(body=b"ok")])
    assert get(link).body == b"ok"
    assert len(link.sent) == 2


def test_idempotent_request_is_sent_again_only_once():
    link = FakeLink(
        [CommunicationError("connection_closed")], [CommunicationError("connection_closed")]
    )
    with pytest.raises(CommunicationError) as info:
        get(link)
    assert info.value.code == "connection_closed"
    assert len(link.sent) == 2


def test_a_once_get_is_not_sent_again_after_connection_closed():
    link = FakeLink([CommunicationError("connection_closed")], [response(body=b"ok")])
    with pytest.raises(CommunicationError) as info:
        get(link, once=True)
    assert info.value.code == "connection_closed"
    assert len(link.sent) == 1


def test_a_once_get_is_not_sent_again_after_connection_closed_on_send():
    link = FakeLink(CommunicationError("connection_closed"), [response(body=b"ok")])
    with pytest.raises(CommunicationError) as info:
        get(link, once=True)
    assert info.value.code == "connection_closed"
    assert len(link.sent) == 1


def test_a_once_get_still_answers_a_digest_challenge():
    creds = Credentials("user", Secret("pw"))
    challenge = 'WWW-Authenticate: Digest realm="r", nonce="n1", qop="auth", opaque="o"'
    link = FakeLink([response(401, [challenge])], [response(body=b"ok")], credentials=creds)
    assert get(link, once=True).body == b"ok"
    assert len(link.sent) == 2
    assert header_of(link.sent[0], "Authorization") is None
    assert header_of(link.sent[1], "Authorization").startswith("Digest ")


def test_the_login_answer_of_a_once_get_is_not_sent_again():
    creds = Credentials("user", Secret("pw"))
    challenge = 'WWW-Authenticate: Digest realm="r", nonce="n1", qop="auth", opaque="o"'
    link = FakeLink(
        [response(401, [challenge])],
        [CommunicationError("connection_closed")],
        [response(body=b"ok")],
        credentials=creds,
    )
    with pytest.raises(CommunicationError) as info:
        get(link, once=True)
    assert info.value.code == "connection_closed"
    assert len(link.sent) == 2


def test_post_is_not_sent_again_after_connection_closed():
    link = FakeLink([CommunicationError("connection_closed")], [response()])
    with pytest.raises(CommunicationError) as info:
        run(HttpClient(link).request("POST", "/x", body=b"data"))
    assert info.value.code == "connection_closed"
    assert len(link.sent) == 1


def test_post_sends_content_length_and_body():
    link = FakeLink([response()])
    run(
        HttpClient(link).request(
            "POST", "/x", headers=[("Content-Type", "text/plain")], body=b"abc"
        )
    )
    assert header_of(link.sent[0], "Content-Length") == "3"
    assert header_of(link.sent[0], "Content-Type") == "text/plain"
    assert link.sent[0].endswith(b"\r\n\r\nabc")


def test_basic_retry_after_401_and_preemptive_afterwards():
    creds = Credentials("user", Secret("pw"))
    link = FakeLink(
        [response(401, ['WWW-Authenticate: Basic realm="x"'], reason="Unauthorized")],
        [response(body=b"one")],
        [response(body=b"two")],
        credentials=creds,
    )
    client = HttpClient(link)
    assert run(client.get("/a")).body == b"one"
    assert run(client.get("/b")).body == b"two"
    expected = "Basic " + base64.b64encode(b"user:pw").decode()
    assert header_of(link.sent[0], "Authorization") is None
    assert header_of(link.sent[1], "Authorization") == expected
    assert header_of(link.sent[2], "Authorization") == expected


def test_digest_retry_after_401_counts_nc_up():
    creds = Credentials("user", Secret("pw"))
    challenge = 'WWW-Authenticate: Digest realm="r", nonce="n1", qop="auth", opaque="o"'
    link = FakeLink(
        [response(401, [challenge])],
        [response()],
        [response()],
        credentials=creds,
    )
    client = HttpClient(link)
    run(client.get("/a"))
    run(client.get("/b?q=1"))
    first = header_of(link.sent[1], "Authorization")
    second = header_of(link.sent[2], "Authorization")
    assert "nc=00000001" in first
    assert "nc=00000002" in second
    assert 'uri="/a"' in first
    assert 'uri="/b?q=1"' in second
    assert 'opaque="o"' in second
    assert re.search(r'cnonce="[0-9a-f]{16}"', first)
    assert re.search(r'cnonce="[0-9a-f]{16}"', second)


def test_digest_session_is_kept_in_the_memo_not_in_the_client():
    creds = Credentials("user", Secret("pw"))
    challenge = 'WWW-Authenticate: Digest realm="r", nonce="n1", qop="auth"'
    link = FakeLink([response(401, [challenge])], [response()], [response()], credentials=creds)
    run(HttpClient(link).get("/a"))
    run(HttpClient(link).get("/b"))  # a new client for the same link continues the session
    assert "nc=00000002" in header_of(link.sent[2], "Authorization")
    assert 'username="user"' in header_of(link.sent[2], "Authorization")


def test_stale_nonce_is_retried_once():
    creds = Credentials("user", Secret("pw"))
    first = 'WWW-Authenticate: Digest realm="r", nonce="n1", qop="auth"'
    stale = 'WWW-Authenticate: Digest realm="r", nonce="n2", qop="auth", stale=true'
    link = FakeLink(
        [response(401, [first])],
        [response()],
        [response(401, [stale])],
        [response(body=b"ok")],
        [response(body=b"next")],
        credentials=creds,
    )
    client = HttpClient(link)
    run(client.get("/a"))
    assert run(client.get("/a")).body == b"ok"
    assert len(link.sent) == 4
    assert 'nonce="n2"' in header_of(link.sent[3], "Authorization")
    assert "nc=00000001" in header_of(link.sent[3], "Authorization")
    run(client.get("/a"))
    assert 'nonce="n2"' in header_of(link.sent[4], "Authorization")
    assert "nc=00000002" in header_of(link.sent[4], "Authorization")


def test_stored_login_refused_with_a_new_nonce_is_retried_once():
    creds = Credentials("user", Secret("pw"))
    first = 'WWW-Authenticate: Digest realm="r", nonce="n1", qop="auth"'
    renewed = 'WWW-Authenticate: Digest realm="r", nonce="n2", qop="auth"'
    link = FakeLink(
        [response(401, [first])],
        [response()],
        [response(401, [renewed])],
        [response(body=b"ok")],
        credentials=creds,
    )
    client = HttpClient(link)
    run(client.get("/a"))
    assert run(client.get("/a")).body == b"ok"
    assert len(link.sent) == 4
    retry = header_of(link.sent[3], "Authorization")
    assert 'nonce="n2"' in retry
    assert "nc=00000001" in retry


def test_stored_login_refused_again_is_returned_and_forgotten():
    creds = Credentials("user", Secret("pw"))
    challenge = 'WWW-Authenticate: Digest realm="r", nonce="n", qop="auth"'
    link = FakeLink(
        [response(401, [challenge])],
        [response()],
        [response(401, [challenge])],
        [response(401, [challenge])],
        [response(401, [challenge])],
        [response()],
        credentials=creds,
    )
    client = HttpClient(link)
    run(client.get("/a"))
    assert run(client.get("/a")).status == 401
    assert len(link.sent) == 4
    assert run(client.get("/a")).status == 200  # asks again from scratch
    assert header_of(link.sent[4], "Authorization") is None


def test_repeat_after_connection_closed_uses_a_fresh_nc():
    creds = Credentials("user", Secret("pw"))
    challenge = 'WWW-Authenticate: Digest realm="r", nonce="n", qop="auth"'
    link = FakeLink(
        [response(401, [challenge])],
        [response()],
        [CommunicationError("connection_closed")],
        [response()],
        credentials=creds,
    )
    client = HttpClient(link)
    run(client.get("/a"))
    run(client.get("/a"))
    assert "nc=00000002" in header_of(link.sent[2], "Authorization")
    assert "nc=00000003" in header_of(link.sent[3], "Authorization")


def test_wrong_password_returns_401_after_one_retry():
    creds = Credentials("user", Secret("wrong"))
    challenge = 'WWW-Authenticate: Digest realm="r", nonce="n", qop="auth"'
    link = FakeLink([response(401, [challenge])], [response(401, [challenge])], credentials=creds)
    result = get(link)
    assert result.status == 401
    assert len(link.sent) == 2


def test_no_credentials_returns_401_without_retry():
    link = FakeLink([response(401, ['WWW-Authenticate: Basic realm="x"'])])
    assert get(link).status == 401
    assert len(link.sent) == 1


def test_challenge_is_found_among_several_www_authenticate_lines():
    creds = Credentials("user", Secret("pw"))
    link = FakeLink(
        [
            response(
                401,
                [
                    'WWW-Authenticate: Basic realm="x"',
                    'WWW-Authenticate: Digest realm="r", nonce="n", qop="auth"',
                ],
            )
        ],
        [response()],
        credentials=creds,
    )
    get(link)
    assert header_of(link.sent[1], "Authorization").startswith("Digest ")


def test_unknown_algorithm_challenge_is_not_retried():
    creds = Credentials("user", Secret("pw"))
    link = FakeLink(
        [response(401, ['WWW-Authenticate: Digest realm="r", nonce="n", algorithm=FOO'])],
        credentials=creds,
    )
    assert get(link).status == 401
    assert len(link.sent) == 1


def test_cookies_are_stored_sent_and_deleted_with_max_age_zero():
    link = FakeLink(
        [response(headers=["Set-Cookie: sid=abc; Path=/; HttpOnly", "Set-Cookie: theme=dark"])],
        [response(headers=["Set-Cookie: sid=abc2"])],
        [response(headers=["Set-Cookie: theme=; Max-Age=0"])],
        [response()],
    )
    client = HttpClient(link)
    for _ in range(4):
        run(client.get("/"))
    assert header_of(link.sent[0], "Cookie") is None
    assert header_of(link.sent[1], "Cookie") == "sid=abc; theme=dark"
    assert header_of(link.sent[2], "Cookie") == "theme=dark; sid=abc2"
    assert header_of(link.sent[3], "Cookie") == "sid=abc2"


def test_a_cookie_with_a_passed_expires_is_deleted():
    link = FakeLink(
        [response(headers=["Set-Cookie: sid=abc", "Set-Cookie: keep=1"])],
        [response(headers=["Set-Cookie: sid=; Expires=Thu, 01 Jan 1970 00:00:00 GMT; Path=/"])],
        [response(headers=["Set-Cookie: keep=2; Expires=Wed, 21 Oct 2099 07:28:00 GMT"])],
        [response(headers=["Set-Cookie: odd=1; Expires=someday"])],
        [
            response(
                headers=["Set-Cookie: keep=3; Max-Age=60; Expires=Thu, 01-Jan-1970 00:00:01 GMT"]
            )
        ],
        [response()],
    )
    client = HttpClient(link)
    for _ in range(6):
        run(client.get("/"))
    assert header_of(link.sent[2], "Cookie") == "keep=1"
    assert header_of(link.sent[3], "Cookie") == "keep=2"  # a future date keeps it
    assert header_of(link.sent[4], "Cookie") == "keep=2; odd=1"  # an unreadable date too
    assert header_of(link.sent[5], "Cookie") == "odd=1; keep=3"  # Max-Age comes first


def test_cookie_jar_keeps_at_most_the_newest_cookies():
    cookies = [f"Set-Cookie: c{i}=v" for i in range(MAX_COOKIES + 1)]
    link = FakeLink([response(headers=cookies)], [response()])
    client = HttpClient(link)
    run(client.get("/"))
    run(client.get("/"))
    sent = header_of(link.sent[1], "Cookie").split("; ")
    assert len(sent) == MAX_COOKIES
    assert "c0=v" not in sent
    assert f"c{MAX_COOKIES}=v" in sent


def test_memo_cleared_by_the_link_starts_a_new_session():
    link = FakeLink([response(headers=["Set-Cookie: a=b"])], [response()])
    client = HttpClient(link)
    run(client.get("/"))
    link.memo.clear()
    run(client.get("/"))
    assert header_of(link.sent[1], "Cookie") is None


@pytest.mark.parametrize("path", ["status", "", "http://x/y"])
def test_path_without_leading_slash_is_value_error(path):
    link = FakeLink()
    with pytest.raises(ValueError):
        get(link, path)
    assert link.sent == []


def test_invalid_header_is_value_error_without_leaking_text():
    link = FakeLink()
    with pytest.raises(ValueError) as info:
        run(HttpClient(link).get("/", headers=[("X-A", "bad\r\nvalue-SECRET")]))
    assert "SECRET" not in str(info.value)
    assert link.sent == []


def test_query_is_percent_encoded():
    link = FakeLink([response()])
    get(link, "/q", query={"a b": "c&d=é", "k": "v"})
    assert link.sent[0].startswith(b"GET /q?a+b=c%26d%3D%C3%A9&k=v HTTP/1.1\r\n")


def test_adapter_builds_an_http_client_and_rejects_other_names():
    adapter = HttpAdapter()
    assert isinstance(adapter.client("http", FakeLink()), HttpClient)
    with pytest.raises(ValueError):
        adapter.client("modbus_tcp", FakeLink())

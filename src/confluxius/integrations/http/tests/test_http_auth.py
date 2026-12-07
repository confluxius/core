import base64

from confluxius.integrations.http.auth import (
    Challenge,
    basic_header,
    digest_header,
    parse_challenge,
)
from confluxius.plugin_api import Credentials, Secret


def test_digest_md5_matches_rfc_2617_example():
    # RFC 2617, section 3.5
    challenge = Challenge(
        scheme="digest",
        realm="testrealm@host.com",
        nonce="dcd98b7102dd2f0e8b11d0f600bfb0c093",
        opaque="5ccc069c403ebaf9f0171e9517f40e41",
        qop="auth",
    )
    credentials = Credentials("Mufasa", Secret("Circle Of Life"))
    header = digest_header(challenge, credentials, "GET", "/dir/index.html", 1, "0a4f113b")
    assert 'response="6629fae49393a05397450978507c4ef1"' in header
    assert "nc=00000001" in header
    assert 'cnonce="0a4f113b"' in header
    assert 'opaque="5ccc069c403ebaf9f0171e9517f40e41"' in header
    assert header.startswith("Digest ")


def test_digest_sha256_matches_rfc_7616_example():
    # RFC 7616, section 3.9.1
    challenge = Challenge(
        scheme="digest",
        realm="http-auth@example.org",
        nonce="7ypf/xlj9XXwfDPEoM4URrv/xwf94BcCAzFZH4GiTo0v",
        opaque="FQhe/qaU925kfnzjCev0ciny7QMkPqMAFRtzCUYo5tdS",
        algorithm="SHA-256",
        qop="auth",
    )
    credentials = Credentials("Mufasa", Secret("Circle of Life"))
    header = digest_header(
        challenge,
        credentials,
        "GET",
        "/dir/index.html",
        1,
        "f2/wE4q74E6zIJEtWaHKaf5wv/H5QzzpXusqGemxURZJ",
    )
    assert 'response="753927fa0e85d155564e2e272a28d1802ca10daf4496794697cf8db5856cb6c1"' in header
    assert "algorithm=SHA-256" in header


def test_digest_without_qop_uses_the_form_of_rfc_2069():
    challenge = Challenge(scheme="digest", realm="r", nonce="n")
    header = digest_header(challenge, Credentials("u", Secret("p")), "GET", "/", 1, "c")
    assert "nc=" not in header
    assert "cnonce" not in header
    assert "qop" not in header


def test_digest_header_escapes_quotes_in_the_user_name():
    challenge = Challenge(scheme="digest", realm="r", nonce="n", qop="auth")
    header = digest_header(challenge, Credentials('a"b', Secret("p")), "GET", "/", 1, "c")
    assert 'username="a\\"b"' in header


def test_basic_header_is_base64_of_user_and_password():
    header = basic_header(Credentials("user", Secret("pä:ss")))
    assert header.startswith("Basic ")
    assert base64.b64decode(header[6:]).decode("utf-8") == "user:pä:ss"


def test_parse_challenge_reads_basic_and_digest_with_stale():
    basic = parse_challenge(['Basic realm="Gate"'])
    assert basic == Challenge(scheme="basic", realm="Gate")
    digest = parse_challenge(
        [
            'Digest realm="shelly", nonce="abc", opaque="xyz", algorithm=SHA-256, qop="auth", stale=TRUE'
        ]
    )
    assert digest == Challenge(
        scheme="digest",
        realm="shelly",
        nonce="abc",
        opaque="xyz",
        algorithm="SHA-256",
        qop="auth",
        stale=True,
    )


def test_parse_challenge_prefers_digest_over_basic_when_both_are_offered():
    found = parse_challenge(['Basic realm="a"', 'Digest realm="b", nonce="n"'])
    assert found is not None
    assert found.scheme == "digest"
    assert found.realm == "b"
    # both in one header value, Basic first
    found = parse_challenge(['Basic realm="a", Digest realm="b", nonce="n", qop="auth,auth-int"'])
    assert found is not None
    assert (found.scheme, found.realm, found.qop) == ("digest", "b", "auth")


def test_parse_challenge_reads_escaped_quotes_and_unquoted_values():
    found = parse_challenge(['Digest realm="a\\"b", nonce=abc123'])
    assert found is not None
    assert (found.realm, found.nonce) == ('a"b', "abc123")


def test_unknown_algorithm_gives_no_challenge():
    assert parse_challenge(['Digest realm="r", nonce="n", algorithm=SHA-512-256']) is None
    assert parse_challenge(['Bearer realm="r"']) is None
    assert parse_challenge([]) is None


def test_unknown_digest_algorithm_falls_back_to_basic_when_offered():
    found = parse_challenge(['Digest realm="r", nonce="n", algorithm=FOO', 'Basic realm="r"'])
    assert found is not None
    assert found.scheme == "basic"


def test_digest_without_a_usable_qop_gives_no_challenge():
    assert parse_challenge(['Digest realm="r", nonce="n", qop="auth-int"']) is None


def test_challenge_repr_hides_nonce_and_opaque():
    text = repr(Challenge(scheme="digest", realm="r", nonce="SECRETNONCE", opaque="OPAQUEVALUE"))
    assert "SECRETNONCE" not in text
    assert "OPAQUEVALUE" not in text


def test_digest_sha256_sess_hashes_the_session_key_and_echoes_the_spelling():
    import hashlib

    def h(text):
        return hashlib.sha256(text.encode()).hexdigest()

    challenge = Challenge(
        scheme="digest", realm="r", nonce="n", algorithm="SHA-256-sess", qop="auth"
    )
    header = digest_header(challenge, Credentials("u", Secret("p")), "GET", "/x", 1, "cn")
    ha1 = h(f"{h('u:r:p')}:n:cn")
    expected = h(f"{ha1}:n:00000001:cn:auth:{h('GET:/x')}")
    assert f'response="{expected}"' in header
    assert "algorithm=SHA-256-sess" in header


def test_digest_with_a_username_beyond_latin1_uses_username_star():
    challenge = Challenge(scheme="digest", realm="r", nonce="n", qop="auth")
    for name, encoded in (("Jörg", "J%C3%B6rg"), ("用户", "%E7%94%A8%E6%88%B7")):
        header = digest_header(challenge, Credentials(name, Secret("p")), "GET", "/", 1, "c")
        assert f"username*=UTF-8''{encoded}" in header
        assert "username=" not in header
        header.encode("latin-1")  # what the client sends must not fail
    ascii_header = digest_header(challenge, Credentials("admin", Secret("p")), "GET", "/", 1, "c")
    assert 'username="admin"' in ascii_header

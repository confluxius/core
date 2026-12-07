import pytest

from confluxius.core.credentials import (
    MIN_PASSWORD_LENGTH,
    SETUP_ALPHABET,
    Role,
    dummy_verify,
    hash_password,
    new_setup_code,
    new_token,
    normalize_setup_code,
    token_hash,
    verify_password,
)


def test_hash_roundtrip():
    stored = hash_password("correct horse")
    assert verify_password("correct horse", stored)
    assert not verify_password("correct horsf", stored)


def test_hash_is_salted_and_carries_its_parameters():
    first = hash_password("correct horse")
    second = hash_password("correct horse")
    assert first != second
    kind, n, r, p, salt, digest = first.split("$")
    assert (kind, n, r, p) == ("scrypt", str(2**14), "8", "1")
    assert len(bytes.fromhex(salt)) == 16 and len(bytes.fromhex(digest)) == 32


def test_short_password_is_refused():
    with pytest.raises(ValueError, match="password_too_short"):
        hash_password("x" * (MIN_PASSWORD_LENGTH - 1))
    assert hash_password("x" * MIN_PASSWORD_LENGTH)


@pytest.mark.parametrize(
    "garbage", ["", "plain", "scrypt$1$2", "scrypt$a$b$c$zz$yy", "md5$1$1$1$00$00"]
)
def test_verify_rejects_garbage_entry(garbage):
    assert verify_password("correct horse", garbage) is False


def test_dummy_verify_does_not_raise():
    dummy_verify("whatever it is")


def test_new_token_is_not_stored_in_clear():
    token, digest = new_token()
    assert token.startswith("cx_") and digest == token_hash(token)
    assert digest != token and len(digest) == 64
    assert new_token()[0] != token


def test_setup_code_shape_and_alphabet():
    code = new_setup_code()
    assert len(code) == 14 and code.count("-") == 2
    assert set(code.replace("-", "")) <= set(SETUP_ALPHABET)


def test_normalize_setup_code():
    assert normalize_setup_code(" abcd-efgh-jkmn ") == "ABCDEFGHJKMN"


def test_role_allows():
    assert Role.OPERATOR.allows(Role.VIEWER)
    assert Role.OPERATOR.allows(Role.OPERATOR)
    assert Role.VIEWER.allows(Role.VIEWER)
    assert not Role.VIEWER.allows(Role.OPERATOR)

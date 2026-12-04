"""FieldEncryption.decrypt must survive a binary-backed column.

WHAT BROKE. `EncryptedString` declares `impl = String`, so its columns are
expected to be VARCHAR — and users.encrypted_phone / users.encrypted_full_name
are. But llm_provider_configs.api_key_encrypted was created as BYTEA (v958), and
psycopg2 returns BYTEA as a `memoryview`. decrypt() called `.encode("utf-8")` on
it:

    AttributeError: 'memoryview' object has no attribute 'encode'

It stayed invisible while the column was empty — every provider row had a NULL
key because credentials came from environment variables — and fired the first
time a key was actually stored, on 2026-07-22. It did not degrade gracefully:
the exception escaped during row loading, so ANY select over
llm_provider_configs raised. That is the query llm_factory._build_from_db uses to
build the plan-generation chain, and admin_llm.py is the supported way to set a
provider key.

Migration v1036 corrects the column type. These tests pin the defensive half, so
a binary-backed column can never resurrect the bug.
"""

import pytest
from cryptography.fernet import Fernet

from app.core.encryption import FieldEncryption


@pytest.fixture
def enc():
    # Fernet key: 32 url-safe base64 bytes.
    return FieldEncryption(Fernet.generate_key().decode())


SECRET = "sk-test-abcdef0123456789"


def test_roundtrip_str(enc):
    assert enc.decrypt(enc.encrypt(SECRET)) == SECRET


def test_roundtrip_bytes(enc):
    """A driver returning bytes must not break decryption."""
    token = enc.encrypt(SECRET)
    assert enc.decrypt(token.encode("utf-8")) == SECRET


def test_roundtrip_memoryview(enc):
    """THE regression. psycopg2 hands back BYTEA as a memoryview, and
    memoryview has no .encode — this raised AttributeError and made every row
    in the table unreadable."""
    token = enc.encrypt(SECRET)
    assert enc.decrypt(memoryview(token.encode("utf-8"))) == SECRET


def test_roundtrip_bytearray(enc):
    token = enc.encrypt(SECRET)
    assert enc.decrypt(memoryview(bytearray(token.encode("utf-8")))) == SECRET


@pytest.mark.parametrize("empty", ["", None])
def test_empty_values_pass_through(enc, empty):
    """NULL / empty must stay cheap and non-raising — the state every provider
    row was in before a key was ever stored."""
    assert enc.decrypt(empty) == empty


def test_a_real_provider_key_shape_survives_the_binary_path(enc):
    """The exact scenario: a long provider key stored in a BYTEA column."""
    key = "AIzaSy" + "x" * 33  # Google API key shape, 39 chars
    token = enc.encrypt(key)
    assert enc.decrypt(memoryview(token.encode("utf-8"))) == key


def test_corrupted_binary_still_raises(enc):
    """The permissive decoding must not swallow genuine corruption — a wrong key
    or tampered ciphertext has to stay loud."""
    with pytest.raises(Exception):
        enc.decrypt(memoryview(b"not-a-valid-fernet-token"))

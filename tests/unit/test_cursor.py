import base64

import pytest

from mcp_postgres.core.exceptions import InvalidCursorError
from mcp_postgres.services.cursor import SQL_HASH_LEN, decode_cursor, encode_cursor, hash_sql

SECRET = "s3cret"


def test_roundtrip() -> None:
    cursor = encode_cursor("abcd", 100, SECRET)
    assert decode_cursor(cursor, SECRET) == ("abcd", 100)


def test_cursor_is_urlsafe() -> None:
    cursor = encode_cursor(hash_sql("SELECT 1"), 42, SECRET)
    assert "+" not in cursor and "/" not in cursor


def test_tampered_payload_detected() -> None:
    cursor = encode_cursor("abcd", 100, SECRET)
    raw = bytearray(base64.urlsafe_b64decode(cursor))
    raw[-3] ^= 0x01  # flip a bit in the offset digits
    with pytest.raises(InvalidCursorError):
        decode_cursor(base64.urlsafe_b64encode(bytes(raw)).decode(), SECRET)


def test_wrong_secret_rejected() -> None:
    cursor = encode_cursor("abcd", 100, SECRET)
    with pytest.raises(InvalidCursorError):
        decode_cursor(cursor, "other")


def test_garbage_rejected() -> None:
    with pytest.raises(InvalidCursorError):
        decode_cursor("not-a-cursor", SECRET)


def test_sql_hash_is_stable_and_short() -> None:
    assert hash_sql("SELECT 1") == hash_sql("SELECT 1")
    assert hash_sql("SELECT 1") != hash_sql("SELECT 2")
    assert len(hash_sql("SELECT 1")) == SQL_HASH_LEN

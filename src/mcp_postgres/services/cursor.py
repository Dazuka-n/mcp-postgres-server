"""Opaque, HMAC-signed pagination cursors (ADR-003).

The cursor carries ``{sql_hash, offset}``; the signature stops a client from forging an
offset for a different query.
"""

import base64
import hashlib
import hmac
import json
from typing import NamedTuple

from mcp_postgres.core.exceptions import InvalidCursorError

SQL_HASH_LEN = 16
_SIG_LEN = 32  # raw SHA-256 digest size


class Cursor(NamedTuple):
    """Decoded cursor payload."""

    sql_hash: str
    offset: int


def hash_sql(normalized_sql: str) -> str:
    """Short, stable identity of a normalized statement."""
    return hashlib.sha256(normalized_sql.encode()).hexdigest()[:SQL_HASH_LEN]


def encode_cursor(sql_hash: str, offset: int, secret: str) -> str:
    """Serialize and sign a cursor as urlsafe base64."""
    payload = json.dumps({"h": sql_hash, "o": offset}, separators=(",", ":")).encode()
    sig = hmac.new(secret.encode(), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(sig + payload).decode()


def decode_cursor(cursor: str, secret: str) -> Cursor:
    """Verify the signature and return the payload.

    Raises:
        InvalidCursorError: if the cursor is malformed or the signature does not match.
    """
    try:
        raw = base64.urlsafe_b64decode(cursor.encode())
        sig, payload = raw[:_SIG_LEN], raw[_SIG_LEN:]
        expected = hmac.new(secret.encode(), payload, hashlib.sha256).digest()
        if not hmac.compare_digest(sig, expected):
            raise InvalidCursorError("cursor signature mismatch")
        data = json.loads(payload)
        return Cursor(sql_hash=str(data["h"]), offset=int(data["o"]))
    except InvalidCursorError:
        raise
    except (ValueError, KeyError, TypeError) as exc:
        raise InvalidCursorError("malformed cursor") from exc

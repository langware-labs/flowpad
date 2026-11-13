"""Stateless continuation: a cursor carries everything needed to resume, so a source remembers nothing.

A ``CollectionSource`` cursor is "resume after this key", bound to the query that produced it
(``encode`` / ``decode``). A source with more to carry keeps a small dict (``encode_state`` / ``decode_state``).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from bisect import bisect_right
from typing import Any, Optional, Sequence

from flow_sdk.sources.errors import InvalidCursor
from flow_sdk.sources.values.query import DataQuery

MAX_CURSOR_LENGTH = 4096


def query_token(query: Optional[DataQuery]) -> str:
    """A short fingerprint of the query a cursor belongs to."""
    if query is None:
        return ""
    digest = hashlib.blake2b(digest_size=8)
    digest.update(type(query).__qualname__.encode())
    digest.update(query.model_dump_json().encode())
    return digest.hexdigest()


def encode(after: str, token: str) -> str:
    return base64.urlsafe_b64encode(json.dumps([after, token]).encode()).decode()


def _load(cursor: object, malformed: str) -> Any:
    if not isinstance(cursor, str):
        raise TypeError(f"cursor must be a string, got {type(cursor).__name__}")
    if len(cursor) > MAX_CURSOR_LENGTH:
        raise InvalidCursor("cursor is too long")
    try:
        return json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except (ValueError, TypeError, RecursionError, binascii.Error) as exc:
        raise InvalidCursor(malformed) from exc


def decode(cursor: object, token: str) -> str:
    loaded = _load(cursor, "malformed cursor")
    try:
        after, owner = loaded
    except (ValueError, TypeError) as exc:  # not a pair
        raise InvalidCursor("malformed cursor") from exc
    if not isinstance(after, str) or owner != token:
        raise InvalidCursor("cursor does not belong to this query")
    return after


def encode_state(state: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(state, sort_keys=True).encode()).decode()


def decode_state(cursor: object, malformed: str = "malformed cursor") -> dict:
    """The dict ``encode_state`` wrote; ``InvalidCursor(malformed)`` when it is not one. The caller checks its keys."""
    state = _load(cursor, malformed)
    if not isinstance(state, dict):
        raise InvalidCursor(malformed)
    return state


def slice_after(
    entries: Sequence[tuple[str, Any]], after: Optional[str], limit: int
) -> tuple[Sequence[tuple[str, Any]], Optional[str]]:
    """Up to ``limit`` key-sorted entries after ``after``, and the key to resume from."""
    start = 0 if after is None else bisect_right([key for key, _ in entries], after)
    page = entries[start : start + limit]
    more = start + limit < len(entries)
    return page, (page[-1][0] if more and page else None)

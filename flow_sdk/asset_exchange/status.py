"""An install in progress, or one that failed, and the news that something changed. Kept in memory: after a restart the
line follows from the messages again and offers Install."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator, Optional

#: Said whenever what a conversation's asset lines show has changed without a message: read them again.
CHANGED_TAG = "asset_exchange.changed"

_INSTALLING: set[tuple[str, str]] = set()
_FAILED: dict[tuple[str, str], str] = {}


def installing(conversation_id: str, typeid: str) -> bool:
    return (conversation_id, typeid) in _INSTALLING


def failure(conversation_id: str, typeid: str) -> str:
    return _FAILED.get((conversation_id, typeid), "")


def changed(conversation_id: str, *, here: bool = False) -> None:
    """``here``: what is on this machine changed, and not only what a line says about it."""
    from flow_sdk.tags.envelope import target_of  # noqa: PLC0415
    from flow_sdk.tags.relay import tell_app  # noqa: PLC0415

    tell_app(CHANGED_TAG, target_of("conversation", conversation_id), {"here": here})


@contextmanager
def install_shown(conversation_id: str, typeid: str) -> Iterator[bool]:
    """One install of an asset in a conversation, shown while it runs and, when it fails, after it. Yields False when
    the same install already runs."""
    key = (conversation_id, typeid)
    if key in _INSTALLING:
        yield False
        return
    _INSTALLING.add(key)
    _FAILED.pop(key, None)
    changed(conversation_id)
    reason: Optional[str] = None
    try:
        yield True
    except Exception as exc:
        reason = str(exc) or type(exc).__name__
        raise
    finally:
        _INSTALLING.discard(key)
        if reason:
            _FAILED[key] = reason
        changed(conversation_id)

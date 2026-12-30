"""A capabilities value for a test's own channel class: everything off, the test turns on what it uses."""

from __future__ import annotations

from typing import Any

from flow_sdk.sources.capabilities import (
    Calls,
    ChannelCapabilitiesSpec,
    EventCapabilitiesSpec,
    History,
    Link,
    People,
    ReadState,
    Seen,
    Threads,
)
from flow_sdk.sources.files import FileSupport


_OFF: dict[str, Any] = {
    "arrival": frozenset(),
    "edits": Seen.NEVER,
    "deletes": Seen.NEVER,
    "permalink": Link.NONE,
    "verify": False,
    "picker": False,
    "account_key": "address",
}


def no_capabilities(**changes: Any) -> ChannelCapabilitiesSpec:
    """A channel that does nothing, with ``changes`` applied."""
    return ChannelCapabilitiesSpec(
        **{
            **_OFF,
            "history": History.NONE,
            "threads": Threads.NONE,
            "thread_read": False,
            "send_new": False,
            "reply": False,
            "send_into_thread": False,
            "recipients_max": 1,
            "people": People.NONE,
            "files_in": False,
            "files_out": FileSupport(),
            "reactions_in": False,
            "reactions_out": False,
            "reactions_per_actor": 0,
            "read_marking": False,
            "read_state": ReadState.NONE,
            "keeps_unread": False,
            "echoes_sends": False,
            "calls": Calls.NONE,
            **changes,
        }
    )


def no_event_capabilities(**changes: Any) -> EventCapabilitiesSpec:
    """A calendar that only stands there, with ``changes`` applied."""
    return EventCapabilitiesSpec(
        **{
            **_OFF,
            "answers": False,
            "writes": False,
            "repeats": False,
            "cancelled": False,
            "own_events": False,
            **changes,
        }
    )

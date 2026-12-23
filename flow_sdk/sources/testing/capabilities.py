"""A capabilities value for a test's own channel class: everything off, the test turns on what it uses."""

from __future__ import annotations

from typing import Any

from flow_sdk.sources.capabilities import Calls, ChannelCapabilitiesSpec, History, Link, People, Seen, Threads
from flow_sdk.sources.files import FileSupport


def no_capabilities(**changes: Any) -> ChannelCapabilitiesSpec:
    """A channel that does nothing, with ``changes`` applied."""
    return ChannelCapabilitiesSpec(
        **{
            "arrival": frozenset(),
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
            "edits": Seen.NEVER,
            "deletes": Seen.NEVER,
            "echoes_sends": False,
            "permalink": Link.NONE,
            "verify": False,
            "picker": False,
            "calls": Calls.NONE,
            "account_key": "address",
            **changes,
        }
    )

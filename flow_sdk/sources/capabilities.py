"""What a message channel can do, stated once: ``MessageChannel.capabilities``.

Every field is required. A channel says ``False`` / ``none`` for what it lacks, so a missing feature is a
declaration and never a default; the driver loader refuses a class whose value disagrees with the
protocols it implements (``flow_sdk.sources.families.capability_problems``), and the shared channel suite
picks a channel's cases from it. The rules are ``docs/message_channels.md``.
"""

from __future__ import annotations

from enum import StrEnum
from typing import ClassVar

from pydantic import Field

from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.sources.files import FileSupport


class Arrival(StrEnum):
    """How a message reaches us."""

    POLL = "poll"  # a pass reads the provider (``fetch``)
    PUSH = "push"  # the provider calls our webhook or endpoint
    BUS = "bus"  # Flowpad's own event bus wakes a read


class History(StrEnum):
    NONE = "none"  # nothing can be read back
    FORWARD = "forward"  # from a cursor on
    BOTH = "both"  # and older than what we hold, on request


class Threads(StrEnum):
    NATIVE = "native"  # the provider has threads; a reply joins its root
    QUOTE = "quote"  # a reply quotes one message, in the same chat
    CONVERSATION = "conversation"  # the whole conversation is the one thread
    NONE = "none"


class Seen(StrEnum):
    """Whether a change made at the provider (an edit, a deletion) reaches us."""

    POLL = "poll"
    PUSH = "push"
    NEVER = "never"


class Link(StrEnum):
    ITEM = "item"  # every item carries the provider's own URL
    FORMULA = "formula"  # ``permalink()`` builds one from the ids
    NONE = "none"


class People(StrEnum):
    """Whether the people of a conversation can be changed from here, and what adding one means."""

    NONE = "none"  # they are changed at the provider only
    RECIPIENTS = "recipients"  # whoever a message is addressed to (email): an added person is copied on the next reply


class Calls(StrEnum):
    """How a person starts a call on the channel; the UI offers the matching control from this alone."""

    NONE = "none"
    WEBRTC = "webrtc"  # this browser's microphone and speakers
    CLIP = "clip"  # a recorded sound file handed in; the answer comes back as one
    DIAL = "dial"  # a number the agent calls

    @property
    def live(self) -> bool:
        """The caller is on the line while we answer (a clip was recorded before)."""
        return self in (Calls.WEBRTC, Calls.DIAL)


class ChannelCapabilitiesSpec(DataSpec):
    spec_kind: ClassVar[str] = "channel.capabilities"

    #: Empty: nothing arrives by itself (a channel that only sends).
    arrival: frozenset[Arrival]
    history: History
    threads: Threads
    #: One thread can be read alone (``fetch(narrow={"conversation": ...})``).
    thread_read: bool
    #: A person with no conversation yet can be written to by their address: a send may open one. ``False`` when a
    #: send needs a place that exists (a ticket, a pull request, a team's channel) or reaches only our own account.
    #: What New conversation offers (``DataDriver.starts_with``).
    send_new: bool
    #: A person can be answered on one message (``reply(origin)`` reaches them).
    reply: bool
    send_into_thread: bool
    #: Most recipients of one send; 0: no limit of the channel's own.
    recipients_max: int = Field(ge=0)
    #: Whether a person can be added to a conversation, and how (``People``).
    people: People
    #: An inbound file's bytes can be read (``Openable``).
    files_in: bool
    #: What ``send`` accepts; ``FileSupport()`` takes none.
    files_out: FileSupport
    reactions_in: bool
    reactions_out: bool
    #: Reactions one person keeps on a message: 1 = a new one replaces; 0 = any number, or none at all.
    reactions_per_actor: int = Field(ge=0)
    read_marking: bool
    edits: Seen
    deletes: Seen
    #: A send comes back as a record of its own.
    echoes_sends: bool
    permalink: Link
    verify: bool
    picker: bool
    calls: Calls
    #: The config key that names the account a source serves; "" when the credential is the account.
    account_key: str


__all__ = ["Arrival", "Calls", "ChannelCapabilitiesSpec", "History", "Link", "People", "Seen", "Threads"]

"""What a channel can do, stated once: ``MessageChannel.capabilities`` and ``EventChannel.capabilities``.

Every field is required. A channel says ``False`` / ``none`` for what it lacks, so a missing feature is a
declaration and never a default; the driver loader refuses a class whose value disagrees with the
protocols it implements (``flow_sdk.sources.families.capability_problems``), and the shared suites pick a
channel's cases from it. The rules are ``docs/message_channels.md`` and ``docs/event_channels.md``.
"""

from __future__ import annotations

from enum import StrEnum
from typing import ClassVar

from pydantic import Field

from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.sources.files import FileSupport


class Arrival(StrEnum):
    """How what the channel carries reaches us."""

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


class ReadState(StrEnum):
    """Whether the channel says what the account's owner has read at the provider."""

    NONE = "none"  # it does not say
    ARRIVAL = "arrival"  # each message says so as it arrives (``MessageData.read``)
    FOLLOWED = "followed"  # and a later change there reaches us (``ReadData``)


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


class CapabilitiesSpec(DataSpec):
    """What every channel states, whatever it carries."""

    spec_kind: ClassVar[str] = "source.capabilities"

    #: Empty: nothing arrives by itself (a channel that only sends).
    arrival: frozenset[Arrival]
    #: Whether what somebody changes, or removes, at the provider reaches us.
    edits: Seen
    deletes: Seen
    permalink: Link
    verify: bool
    picker: bool
    #: The config key that names the account a source serves; "" when the credential is the account.
    account_key: str


class ChannelCapabilitiesSpec(CapabilitiesSpec):
    """What a message channel can do."""

    spec_kind: ClassVar[str] = "channel.capabilities"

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
    #: What is read, or marked unread, here can be written to the provider (``ReadMarking``).
    read_marking: bool
    read_state: ReadState
    #: A pull leaves a message the owner has not read unread at the provider. ``False`` only when reading there cannot
    #: avoid marking it, nor put it back.
    keeps_unread: bool
    #: A send comes back as a record of its own.
    echoes_sends: bool
    calls: Calls


class EventCapabilitiesSpec(CapabilitiesSpec):
    """What an event channel (a calendar) can do."""

    spec_kind: ClassVar[str] = "event_channel.capabilities"

    #: An invitation can be answered Yes / No / Maybe from here (``EntryAnswering``).
    answers: bool
    #: An event can be made, changed and removed from here (``Mutable``).
    writes: bool
    #: A repeating event is one entry per occurrence.
    repeats: bool
    #: A meeting its organizer called off stays on the calendar, marked cancelled.
    cancelled: bool
    #: The calendar Flowpad's own events live on, one per person and made by itself: there is no outside provider.
    own_events: bool


__all__ = [
    "Arrival",
    "Calls",
    "CapabilitiesSpec",
    "ChannelCapabilitiesSpec",
    "EventCapabilitiesSpec",
    "History",
    "Link",
    "People",
    "ReadState",
    "Seen",
    "Threads",
]

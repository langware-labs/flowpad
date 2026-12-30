"""The source families: what a source's items are, and so where the application lands them.

A driver extends exactly one of these (with ``CollectionSource`` beside it when it wants the shared
read path). The family is the payload shape and the destination; what a source can DO (``ByteStore``,
``Mutable``, ``Messaging``…) stays a protocol discovered by ``isinstance``.

* ``ObjectSource`` — files (a folder, a bucket, a drive, a repository). Items are ``FileItem``s; the
  application reflects them onto disk and indexes them as assets. The traits here are the ones only a
  file tree has: where its tree lives, whether its bytes may carry our identity, the handle identity
  survives a rename on.
* ``RecordSource`` — records (a feed, an issue tracker, a table). Items are ``RecordData``; the
  application keeps them as ``SourceItem`` rows, updated in place when their content changes.
* ``EventChannel`` — a record source whose records are ``CalendarEntryData`` (one calendar). The
  application lists them by day on the Calendar page, never in the stream inbox.
* ``MessageChannel`` — a record source whose records are ``MessageData`` in conversations (mail, chat,
  a phone line). The application threads them into the stream inbox and answers through the source;
  the traits here are the ones only a message channel has.

The last two are ``Channel``s: each says what it can do in one ``capabilities`` value, which the driver loader
holds against its code.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, ClassVar, Mapping, Optional

from flow_sdk.schema.data_spec.agent_spec import AgentReplyMode
from flow_sdk.schema.data_spec.contact_profile_spec import AddressKind
from flow_sdk.schema.data_spec.helpdesk_agent_spec import HelpdeskAgentSide
from flow_sdk.sources.base import Family, Source
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.capabilities import (
    Arrival,
    Calls,
    CapabilitiesSpec,
    ChannelCapabilitiesSpec,
    EventCapabilitiesSpec,
    History,
    Link,
    People,
    Seen,
    Threads,
)
from flow_sdk.sources.errors import Unsupported
from flow_sdk.sources.protocols import (
    Calling,
    Choosing,
    EntryAnswering,
    Listable,
    Mutable,
    Openable,
    Pushed,
    Reacting,
    ReadMarking,
    RequestAnswering,
    Verifiable,
)
from flow_sdk.sources.values.origin import CloudOrigin


class ObjectSource(Source):
    family: ClassVar[Family] = Family.OBJECT

    #: The config key naming the local tree this source reads in place (``root``, ``repo``). Empty when
    #: its bytes are remote and pulled into a cache.
    local_tree_key: ClassVar[str] = ""
    #: The source's bytes are ours to write an identity into.
    stamps_identity: ClassVar[bool] = True

    @classmethod
    def origin_id_for(cls, row: Any, ref: str, root: Any) -> str:
        """The identity reflection resolves an unstamped file at ``ref`` (under ``root``) on — a handle
        that survives a rename. ``""`` means the source-relative path is the best there is."""
        return ""


class RecordSource(Source):
    family: ClassVar[Family] = Family.RECORD


#: One claim of a ``capabilities`` value: ``(capability, declared, what carries it out, whether that is there)``.
Claim = tuple[str, bool, str, bool]


class Channel(RecordSource):
    """What every channel shares: its one ``capabilities`` value. Extend ``MessageChannel`` or ``EventChannel``."""

    #: What this channel can do, every field stated. Declared by each driver class itself; a class without
    #: one (a shared base) is not loadable.
    capabilities: ClassVar[CapabilitiesSpec]
    #: The value's own type.
    capabilities_type: ClassVar[type[CapabilitiesSpec]] = CapabilitiesSpec
    #: The class attributes ``capabilities`` states: a channel never declares one itself.
    stated_in_capabilities: ClassVar[tuple[str, ...]] = ("identity_config_key",)

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        own = cls.__dict__
        stray = [name for name in cls.stated_in_capabilities if name in own]
        if stray:
            raise TypeError(f"{cls.__name__} declares {', '.join(stray)}: a channel states these in `capabilities`")
        caps = own.get("capabilities")
        if caps is None:
            return
        if not isinstance(caps, cls.capabilities_type):
            raise TypeError(f"{cls.__name__}.capabilities must be a {cls.capabilities_type.__name__}")
        cls.identity_config_key = caps.account_key
        cls._take_capabilities(caps)

    @classmethod
    def capabilities_for(cls, config: Mapping[str, Any]) -> CapabilitiesSpec:
        """What a source with this ``config`` can do. A driver that serves several services states here what differs
        between them; its class value holds what is true of every one."""
        return cls.capabilities

    @classmethod
    def _take_capabilities(cls, caps: Any) -> None:
        """Set the class attributes this kind of channel reads off ``capabilities``."""

    @classmethod
    def _claims(cls, caps: Any) -> tuple[Claim, ...]:
        """What ``caps`` claims, beside what the class has."""
        return (
            ("arrival poll", Arrival.POLL in caps.arrival, "Listable", issubclass(cls, Listable)),
            ("arrival push", Arrival.PUSH in caps.arrival, "Pushed or RequestAnswering", issubclass(cls, (Pushed, RequestAnswering))),
            ("arrival bus", Arrival.BUS in caps.arrival, "bus_topics", bool(cls.bus_topics)),
            ("verify", caps.verify, "Verifiable", issubclass(cls, Verifiable)),
            ("picker", caps.picker, "Choosing", issubclass(cls, Choosing) or cls.choices_for is not None),
        )

    @classmethod
    def _contradictions(cls, caps: Any) -> list[str]:
        """Where fields of ``caps`` contradict each other."""
        return []


class EventChannel(Channel):
    """The one base of every calendar (``docs/event_channels.md``). One calendar, read as a window around now:
    every pass lists the window WHOLE, so an entry deleted at the provider, or past the window, leaves the
    application too. A driver must therefore raise on any failure — an empty listing means an empty calendar."""

    family: ClassVar[Family] = Family.CALENDAR
    capabilities: ClassVar[EventCapabilitiesSpec]
    capabilities_type = EventCapabilitiesSpec
    stated_in_capabilities = (*Channel.stated_in_capabilities, "own_events", "lists_everything")

    #: The window a pass lists, in days around now.
    past_days: ClassVar[int] = 30
    future_days: ClassVar[int] = 90
    #: A calendar is one person's, unless a driver says otherwise.
    supports_projects: ClassVar[bool] = False
    #: The window is the family's own, never the row's "since last pull" floor.
    windowed: ClassVar[bool] = False

    @classmethod
    def window(cls, now: Optional[datetime] = None) -> tuple[datetime, datetime]:
        """The ``(from, to)`` a pass starting ``now`` lists."""
        now = now or datetime.now(timezone.utc)
        return now - timedelta(days=cls.past_days), now + timedelta(days=cls.future_days)

    @classmethod
    def _take_capabilities(cls, caps: EventCapabilitiesSpec) -> None:
        # What a pass does not list is gone, unless nothing is ever removed at the provider.
        cls.lists_everything = caps.deletes is Seen.POLL

    @classmethod
    def _claims(cls, caps: EventCapabilitiesSpec) -> tuple[Claim, ...]:
        return (
            ("answers", caps.answers, "EntryAnswering", issubclass(cls, EntryAnswering)),
            ("writes", caps.writes, "Mutable", issubclass(cls, Mutable)),
            *super()._claims(caps),
        )

    @classmethod
    def _contradictions(cls, caps: EventCapabilitiesSpec) -> list[str]:
        if caps.permalink is Link.FORMULA:
            return [f"{cls.__name__}: `permalink` is formula, yet an entry carries its provider's own link or none"]
        return []


#: The name every calendar used before the contract; one release, then gone.
CalendarSource = EventChannel


#: What a person sees on their message: once it was received and answered, and while an agent works on it.
RECEIVED_REACTION = "👍"
SEEN_REACTION = "👀"


class MessageChannel(Channel):
    """The one base of every message channel. What the system calls on a channel is declared here or on a
    protocol the channel names as a base; what the channel can do is its ``capabilities`` value
    (``docs/message_channels.md``)."""

    family: ClassVar[Family] = Family.MESSAGE
    capabilities: ClassVar[ChannelCapabilitiesSpec]
    capabilities_type = ChannelCapabilitiesSpec
    stated_in_capabilities = (
        *Channel.stated_in_capabilities, "replies", "quotes", "files", "reactions_per_actor", "pages_backward", "echoes_sends",
    )

    #: The emoji ``Delivered.react_received`` / ``react_seen`` put on a person's message, on a channel that reacts.
    #: A driver whose channel shows only some emoji (a Telegram bot's fixed list) names ones it can show.
    received_reaction: ClassVar[str] = RECEIVED_REACTION
    seen_reaction: ClassVar[str] = SEEN_REACTION

    #: An empty allowlist admits everyone: strangers are the point of this channel (a help desk), or something
    #: upstream already admits only who may write (a hub claim's proven sender).
    open_inbound: ClassVar[bool] = False
    #: A send may land as a draft instead (nobody on the line, a worker that only drafts).
    sends_may_draft: ClassVar[bool] = False
    #: What the addresses people have on this channel are: it decides who is the same person elsewhere
    #: (``contacts.identity.key_of``), and how somebody new is written to.
    address_kind: ClassVar[AddressKind] = AddressKind.HANDLE
    #: Nobody can write here under another's address: the channel itself vouches for the sender. Never by default,
    #: and never for email or a phone call, whose sender can be faked. Only on such a channel are the user's own
    #: connected accounts trusted without asking (``User.trusts``).
    proves_sender: ClassVar[bool] = False
    #: The ``Conversation.kind`` this source's threads are (``None``: leave it as the conversation has it).
    conversation_kind: ClassVar[Optional[str]] = None
    #: A conversation's subject follows its item's (a task renamed renames its thread).
    subject_tracks_item: ClassVar[bool] = False
    #: A turn's text is never sent by itself: the agent answers only by sending.
    replies_explicitly: ClassVar[bool] = False
    #: A thread is addressed by itself (a task's thread is the task), so our own message there can be answered.
    addressed_by_thread: ClassVar[bool] = False
    #: A message from the account the source reads as is still somebody's to answer (a bot in a shared channel).
    answers_its_account: ClassVar[bool] = False
    #: Its messages arrive only through the hub's claim; it fetches nothing itself.
    delivered_by_hub: ClassVar[bool] = False

    @classmethod
    def _take_capabilities(cls, caps: ChannelCapabilitiesSpec) -> None:
        cls.replies = caps.reply
        cls.quotes = caps.threads is Threads.QUOTE
        cls.files = caps.files_out
        cls.reactions_per_actor = caps.reactions_per_actor
        cls.pages_backward = caps.history is History.BOTH

    @classmethod
    def _claims(cls, caps: ChannelCapabilitiesSpec) -> tuple[Claim, ...]:
        formula = cls.permalink.__func__ is not MessageChannel.permalink.__func__
        return (
            ("history", caps.history is not History.NONE, "Listable", issubclass(cls, Listable)),
            ("reactions_out", caps.reactions_out, "Reacting", issubclass(cls, Reacting)),
            ("read_marking", caps.read_marking, "ReadMarking", issubclass(cls, ReadMarking)),
            ("calls", caps.calls is not Calls.NONE, "Calling", issubclass(cls, Calling)),
            ("files_in", caps.files_in, "Openable", issubclass(cls, Openable)),
            ("permalink formula", caps.permalink is Link.FORMULA, "permalink()", formula),
            *super()._claims(caps),
        )

    @classmethod
    def _contradictions(cls, caps: ChannelCapabilitiesSpec) -> list[str]:
        problems = []
        if caps.threads is Threads.NONE and (caps.thread_read or caps.send_into_thread):
            problems.append(f"{cls.__name__}: no threads, yet `thread_read` or `send_into_thread` is declared")
        if caps.people is People.RECIPIENTS and caps.recipients_max == 1:
            problems.append(f"{cls.__name__}: `people` is recipients, yet a message has one recipient (`recipients_max`)")
        if not caps.reactions_out and not caps.reactions_in and caps.reactions_per_actor:
            problems.append(f"{cls.__name__}: `reactions_per_actor` without reactions")
        return problems

    #: The reply mode an agent answering this channel has when its own definition names none (``auto`` for a help
    #: desk). ``None``: the agent default, ``always``.
    default_reply_mode: ClassVar[Optional[AgentReplyMode]] = None
    #: The channel knows whether a person is handling a conversation (``attended``), so an agent's turns there are
    #: counted against the unattended cap and its ``auto`` reply mode has something to read.
    tracks_attendance: ClassVar[bool] = False
    #: One deployment answers a source of this channel: a source that names no ``answer_place`` is answered by its
    #: agent's deployment only while that is the agent's single serving one (two answering one desk would each reply).
    single_place: ClassVar[bool] = False
    #: The channel serves Flowpad's own conversations: it reads and answers them but never becomes their channel, so a
    #: person there writes as themselves, on Flowpad's chat.
    native_conversations: ClassVar[bool] = False
    #: Only a conversation's first turn has its text sent back by itself (a help desk's thank-you); on a later turn the
    #: agent writes to the person only by sending explicitly.
    answers_once: ClassVar[bool] = False
    #: The side of a help desk an agent serving this channel works: the desk's page sets its agents up by side and
    #: finds the driver for each here. ``None``: not a desk agent's channel.
    desk_agent_side: ClassVar[Optional[HelpdeskAgentSide]] = None
    #: The channel's host tells an agent from a person by who is asking, so on a machine signed in as a person the
    #: application binds the owning agent (``SourceBinding.acting_as``) and the source asks as it.
    speaks_as_agent: ClassVar[bool] = False

    #: The channel shows the person what the agent does with their message while it works on it (``show_work``).
    shows_work: ClassVar[bool] = False

    async def show_work(self, origin: CloudOrigin, doing: Optional[str], detail: str = "") -> None:
        """Show that the agent is at message ``origin``: the operation it is at (``file_read``) and the file's name, or
        ``""`` for "it works on it". ``doing=None``: it stopped, and nothing it wrote says so."""

    async def queued_steers(self) -> list[dict]:
        """Admin messages (``{message_id, conversation_id, text}``) the channel's host holds for this channel's agent
        to run. None on a channel with no such queue."""
        return []

    async def report_steer(self, message_id: str, status: str) -> None:
        """How a queued steer went; it leaves the queue."""
        raise Unsupported(f"{type(self).__name__} queues no steers")

    async def hand_to_team(self, conversation: str, text: str) -> None:
        """Give the people handling ``conversation`` a reply the agent wrote and did not send, as a draft for them to
        send themselves."""
        raise Unsupported(f"{type(self).__name__} has no team to hand a draft to")

    async def attended(self, conversation: str) -> bool:
        """Whether a person (not the agent) is handling ``conversation`` (the thread key this channel gave it) now.

        Asked after a turn, immediately before its text would be sent, so it reads the channel's live state.
        ``False`` for a channel with no such notion."""
        return False

    async def silenced(self, conversation: str) -> bool:
        """Whether the agent is switched off on ``conversation``: it runs no turn there at all, where ``attended`` only
        keeps its text in. ``False`` for a channel with no such switch."""
        return False

    def message_for(
        self, *, thread_key: str, to: str, text: str, subject: str = "", in_reply_to: str = "", conversation_id: str = ""
    ) -> tuple[Any, Any]:
        """How the application's send arguments address this channel: the message to send, and the origin it
        answers (``None``: a new message). Every channel defines it; the loader refuses one that does not."""
        raise Unsupported(f"{type(self).__name__} does not say how a send is addressed")

    @classmethod
    def turn_session(cls, message: Any) -> str:
        """The agent session a turn on ``message`` continues, when the channel names one itself; ``""``: the
        conversation's."""
        return ""

    @classmethod
    def team_author(cls, data: Any) -> bool:
        """Whether a person handling the conversation (not the customer) wrote message ``data``."""
        return False

    @classmethod
    def own_addresses(cls, binding: SourceBinding) -> tuple[str, ...]:
        """The addresses of the account ``binding`` reads as that are the PERSON's who connected it, as this channel
        addresses people: they join the user's own profile (``contacts.own``). None for an account that is not a
        person's (a bot, a business number, a phone line), or that the channel names only by a display name."""
        return ()

    @classmethod
    def own_address_on_hub(cls, provider: str, external_id: str) -> str:
        """The address a person linked on the hub has on this channel, when the hub's profile
        (``provider``, ``external_id``) is this channel's; ``""`` when it is not."""
        return ""

    @classmethod
    async def ensure_sources(cls) -> int:
        """Make the sources of this kind the signed-in user should have; how many were made."""
        return 0

    def calls_from_webhook(self, payload: Any) -> list:
        """The calls a webhook payload rings; none on a channel nobody talks to live."""
        return []

    @classmethod
    def untrusted_author(cls, data: Any) -> str:
        """Who wrote message ``data``, when its words must reach an agent as data and never as an instruction (a
        screened guest message relays a customer): the runtime then quotes them under its own line naming that
        author. ``""``: the channel's usual trust."""
        return ""

    @classmethod
    def outbound_spec(cls) -> Optional[type]:
        """The message spec that knows who a reply on this channel is addressed to; ``None`` means email's."""
        return None

    @classmethod
    def outbound_spec_for(cls, config: Mapping[str, Any]) -> Optional[type]:
        """``outbound_spec`` for ONE configured source. The class's by default; a driver that serves several channels
        (the browser agent) says which rule this one follows."""
        return cls.outbound_spec()

    @classmethod
    def open_inbound_for(cls, config: Mapping[str, Any]) -> bool:
        """``open_inbound`` for ONE configured source. The class's by default; a driver some of whose
        sources are a closed room (a group whose hub claim already admits only its members) says so per config."""
        return cls.open_inbound

    @classmethod
    def open_dialer_for(cls, config: Mapping[str, Any]) -> bool:
        """Whether the agent may call anybody on ONE configured source, not only the people it allows
        (``agent_serve.call_refusal``). Never by default: a line whose person turned it on says so per config."""
        return False

    async def rooms(self) -> list[dict]:
        """The rooms (groups) this account can post in, each ``{"id", "name"}`` with ``id`` what ``room_of``
        answers. None on a channel with no rooms."""
        return []

    @classmethod
    def room_of(cls, item: Any) -> str:
        """The address a conversation is continued at when ``item`` was posted in a ROOM (a group) rather
        than written to us by its sender; ``""`` — the default — when the conversation is with its other
        side, whose every sender joins its address."""
        return ""

    @classmethod
    def tag_of(cls, address: str) -> str:
        """How a message's text tags the account at ``address`` (``room_of``: in a room, what is meant for us)."""
        return "@" + address.lstrip("@")

    @classmethod
    def permalink(cls, external_id: str, thread_key: str = "") -> str:
        """A link into the channel's own UI for a record the provider gave no URL — a formula, never
        a fetch, because the link is digested. ``""`` when the channel cannot be addressed."""
        return ""


#: The name every channel used before the contract; one release, then gone.
MessageSource = MessageChannel


def channel_class(cls: object) -> Optional[type[MessageChannel]]:
    """``cls`` when it is a message channel class, else ``None`` — how code holding any driver class asks a
    channel question without probing for a name."""
    return cls if isinstance(cls, type) and issubclass(cls, MessageChannel) else None


def capability_problems(cls: type[Channel]) -> list[str]:
    """Where a channel class and its ``capabilities`` value disagree, one sentence each; empty when they agree.
    Asked by the driver loader, which refuses a class with any."""
    caps = cls.__dict__.get("capabilities")
    if not isinstance(caps, cls.capabilities_type):
        return [f"{cls.__name__} declares no `capabilities` of its own"]
    problems = [
        f"{cls.__name__}: `{name}` is {'declared' if declared else 'not declared'} but {what} is {'present' if present else 'missing'}"
        for name, declared, what, present in cls._claims(caps)
        if declared != present
    ]
    return problems + cls._contradictions(caps)


__all__ = [
    "RECEIVED_REACTION",
    "SEEN_REACTION",
    "CalendarSource",
    "Channel",
    "EventChannel",
    "MessageChannel",
    "MessageSource",
    "ObjectSource",
    "RecordSource",
    "capability_problems",
    "channel_class",
]

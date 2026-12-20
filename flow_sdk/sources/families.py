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
* ``CalendarSource`` — a record source whose records are ``CalendarEntryData`` (one calendar). The
  application lists them by day on the Calendar page, never in the stream inbox.
* ``MessageSource`` — a record source whose records are ``MessageData`` in conversations (mail, chat,
  a phone line). The application threads them into the stream inbox and answers through the source;
  the traits here are the ones only a channel has.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, ClassVar, Mapping, Optional

from flow_sdk.schema.data_spec.agent_spec import AgentReplyMode
from flow_sdk.schema.data_spec.helpdesk_agent_spec import HelpdeskAgentSide
from flow_sdk.sources.base import Family, Source
from flow_sdk.sources.errors import Unsupported
from flow_sdk.sources.files import FileSupport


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


class CalendarSource(RecordSource):
    """One calendar, read as a window around now: every pass lists the window WHOLE, so an entry deleted at
    the provider, or past the window, leaves the application too. A driver must therefore raise on any
    failure — an empty listing means an empty calendar."""

    family: ClassVar[Family] = Family.CALENDAR

    #: The window a pass lists, in days around now.
    past_days: ClassVar[int] = 30
    future_days: ClassVar[int] = 90
    #: A calendar is one person's, unless a driver says otherwise.
    supports_projects: ClassVar[bool] = False
    #: The calendar Flowpad's own events live on, one per person and made by itself: how machinery finds "the
    #: person's own calendar" without a driver name.
    own_events: ClassVar[bool] = False
    lists_everything: ClassVar[bool] = True
    #: The window is the family's own, never the row's "since last pull" floor.
    windowed: ClassVar[bool] = False

    @classmethod
    def window(cls, now: Optional[datetime] = None) -> tuple[datetime, datetime]:
        """The ``(from, to)`` a pass starting ``now`` lists."""
        now = now or datetime.now(timezone.utc)
        return now - timedelta(days=cls.past_days), now + timedelta(days=cls.future_days)


#: What a person sees on their message: once it was received and answered, and while an agent works on it.
RECEIVED_REACTION = "👍"
SEEN_REACTION = "👀"


class MessageSource(RecordSource):
    family: ClassVar[Family] = Family.MESSAGE

    #: The emoji ``Delivered.react_received`` / ``react_seen`` put on a person's message, on a channel that reacts.
    #: A driver whose channel shows only some emoji (a Telegram bot's fixed list) names ones it can show.
    received_reaction: ClassVar[str] = RECEIVED_REACTION
    seen_reaction: ClassVar[str] = SEEN_REACTION

    #: An empty allowlist admits everyone: strangers are the point of this channel (a help desk), or something
    #: upstream already admits only who may write (a hub claim's proven sender).
    open_inbound: ClassVar[bool] = False
    #: A send comes back as a record of its own (the provider echoes it); ``False`` when what ``send``
    #: returns is the only copy (speech, a local reply).
    echoes_sends: ClassVar[bool] = True
    #: A send may land as a draft instead (nobody on the line, a worker that only drafts).
    sends_may_draft: ClassVar[bool] = False
    #: The ``Conversation.kind`` this source's threads are (``None``: leave it as the conversation has it).
    conversation_kind: ClassVar[Optional[str]] = None
    #: The files ``send`` accepts — kinds, sizes, how many per provider message. Takes none by default.
    files: ClassVar[FileSupport] = FileSupport()
    #: A person can answer one message of this channel (``reply(origin)`` reaches them). ``False`` for a
    #: channel that only speaks or only records — the surface then offers no Reply.
    replies: ClassVar[bool] = True
    #: ``reply(origin)`` quotes THAT message where the recipient reads (WhatsApp, Telegram); ``False``
    #: means a reply only lands in the message's thread (email, Slack).
    quotes: ClassVar[bool] = False
    #: How many reactions one person keeps on a message: 1 = a new one replaces (WhatsApp, a Telegram
    #: bot); 0 = any number (Slack).
    reactions_per_actor: ClassVar[int] = 0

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
    def open_inbound_for(cls, config: Mapping[str, Any]) -> bool:
        """``open_inbound`` for ONE configured source. The class's by default; a driver some of whose
        sources are a closed room (a group whose hub claim already admits only its members) says so per config."""
        return cls.open_inbound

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
    def permalink(cls, external_id: str, thread_key: str = "") -> str:
        """A link into the channel's own UI for a record the provider gave no URL — a formula, never
        a fetch, because the link is digested. ``""`` when the channel cannot be addressed."""
        return ""


__all__ = ["RECEIVED_REACTION", "SEEN_REACTION", "CalendarSource", "MessageSource", "ObjectSource", "RecordSource"]

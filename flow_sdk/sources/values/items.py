"""What a source hands back: a ``SourceItemSpec`` is an origin plus a typed payload.

A payload is a ``Payload`` subclass — ``FileData`` describes bytes without holding them,
``MessageData`` describes a message, ``RecordData`` a record, ``CalendarEntryData`` a calendar entry; a provider adds its own
(``SlackMessageData`` with a ``raw`` field, a record source's ``IssueData``). A concrete item narrows
``data`` to its schema, so ``FileItem.data`` is always a ``FileData``.

``data`` travels tagged with its ``spec_kind``, which is how a page, an event or an RPC
frame restores the right class without a hand-written switch. Items carry no version:
change detection is the application's, over what it observes.
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Literal, Optional

from pydantic import AwareDatetime, ConfigDict, Field

from flow_sdk._compat import StrEnum
from flow_sdk.schema.data_spec._types import NonBlank
from flow_sdk.schema.data_spec.spec import DataSpec, Tagged
from flow_sdk.sources.values.origin import CloudOrigin
from flow_sdk.sources.values.subject import normalize_subject


class Payload(DataSpec):
    """The base of every ``data`` a source emits.

    ``digest_exclude`` names fields that describe the observation rather than the resource — a
    provider's ``raw`` echo, a score, a fetch-time stamp — so the stored item's change digest
    (computed over the payload) leaves them out. ``raw`` is excluded by default; a class that
    declares its own set names every field it wants left out.
    """

    digest_exclude: ClassVar[frozenset[str]] = frozenset({"raw"})

    def stable_dump(self) -> dict:
        """The fields a change digest may look at."""
        return self.model_dump(mode="json", exclude=set(self.digest_exclude))

    # ── accessors ───────────────────────────────────────────────────────────
    # One way to read what an item says, whatever its payload class: a subclass overrides the
    # ones its fields answer. Plain properties, so they never serialize. ``item_`` because the
    # bare words are real fields on some payloads (``RecordData.title``, ``MessageData.text``,
    # ``FeedItemData.author``), and a property may not shadow a field.

    @property
    def item_title(self) -> str:
        return ""

    @property
    def item_text(self) -> str:
        return ""

    @property
    def item_author(self) -> Optional["UserProfile"]:
        return None

    @property
    def item_author_id(self) -> Optional[str]:
        author = self.item_author
        return author.origin.key if author is not None else None

    @property
    def item_author_name(self) -> Optional[str]:
        author = self.item_author
        return author.name if author is not None else None

    @property
    def item_time(self) -> Optional[datetime]:
        return None

    @property
    def item_at(self) -> Optional[str]:
        """``item_time`` as ISO text."""
        when = self.item_time
        return when.isoformat() if when else None

    @property
    def item_thread(self) -> Optional[str]:
        """The key of the thread the item belongs to, ``None`` when it names none."""
        return None

    @property
    def item_reply_to(self) -> Optional[str]:
        """The key of the item this one answers, ``None`` when it answers none."""
        return None

    @property
    def item_permalink(self) -> Optional[str]:
        """A link the payload carries; the origin's own ``url`` wins over it."""
        return None


class FileData(Payload):
    """File metadata. No bytes, handles or download URLs: bytes flow through ``open``/``write``."""

    spec_kind: ClassVar[str] = "ingest.file"

    #: Display filename — not a path, not a key.
    name: Optional[str] = None
    #: Placement relative to the source's declared root, with ``/`` separators.
    path: Optional[str] = None
    #: Source-reported media type; never sniffed.
    media_type: Optional[str] = None
    #: Source-reported byte length; zero is empty, ``None`` is unknown.
    size: Optional[int] = Field(default=None, ge=0)


class FileKind(StrEnum):
    """How a file rides a message — what the recipient's app shows. A voice note is not an audio file,
    and an image sent as a ``DOCUMENT`` arrives uncompressed."""

    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    VOICE = "voice"
    DOCUMENT = "document"
    STICKER = "sticker"


class MessageFileData(FileData):
    """A file that rides a message. Inbound, ``origin.key`` is the provider's media handle and ``path``
    is the local copy the runtime staged while the session was open (``None`` until then, or when
    ``fetch_error`` says why it never came). Outbound, the origin is ``local`` and ``path`` is the
    readable file to send."""

    spec_kind: ClassVar[str] = "ingest.file.message"

    as_: FileKind = FileKind.DOCUMENT
    caption: Optional[str] = None
    #: Reported by the provider (WhatsApp); never computed here.
    sha256: Optional[str] = None
    #: Why the bytes could not be copied — the link expired, the file is over the provider's cap.
    fetch_error: Optional[str] = None


class UserProfile(Payload):
    """Who sent or received a message: an identity plus whatever the provider reported.

    ``origin`` is the identity (a Slack user id, an address); the display fields are
    observed, optional, and never guessed.
    """

    spec_kind: ClassVar[str] = "ingest.profile"

    origin: CloudOrigin
    name: Optional[str] = None
    address: Optional[str] = None
    avatar_url: Optional[str] = None


class SourceItemSpec(DataSpec):
    """One resource as observed: its identity and its payload.

    ``warnings`` is for the record a WRITE answers (``Mutable.create`` / ``update``) when the write
    took several calls and a later one failed: the record exists, in the shape given, and a person
    should know what was not set ("2 of 3 links were not made: …"). Never on a record read."""

    origin: CloudOrigin
    data: Tagged[DataSpec]
    warnings: tuple[str, ...] = ()


class FileItem(SourceItemSpec):
    data: Tagged[FileData]


class MessageMarkSpec(DataSpec):
    """What a message DID, beyond its words (a review that approved, a pull request merged) — drawn
    as a chip before the text, tinted by ``tone``. ``key`` is what an action's ``done_mark`` matches."""

    spec_kind: ClassVar[str] = "ingest.message_mark"

    key: NonBlank
    label: str
    tone: Literal["positive", "negative", "neutral"] = "neutral"


class MessageData(Payload):
    """A message in any channel. ``conversation`` is the containing thread or chat;
    ``in_reply_to`` is the directly answered message when the provider says so — neither is
    ever inferred. ``attachments`` are metadata-only files. An empty ``recipients`` means
    none were reported, not that nobody received it."""

    spec_kind: ClassVar[str] = "ingest.message"

    text: Optional[str] = None
    conversation: Optional[CloudOrigin] = None
    sender: Optional[UserProfile] = None
    sent_at: Optional[AwareDatetime] = None
    attachments: tuple[FileItem, ...] = ()
    in_reply_to: Optional[CloudOrigin] = None
    recipients: tuple[UserProfile, ...] = ()
    #: Entities this message is about, as TypeId strings (``"task-<id>"``) — the projection puts them
    #: on the message as its shared context, so the conversation can show (and act on) them.
    refs: tuple[str, ...] = ()
    #: This message ends its conversation (a pull request merged or closed, a ticket resolved): the
    #: projection stamps ``Conversation.ended_at``; a later message that does not end it reopens it.
    ends_conversation: bool = False
    #: What the message did (approved, merged); None for a message that only says something.
    mark: Optional[MessageMarkSpec] = None
    #: Chips for the whole conversation (its repository, the bot that opened it), as of this
    #: message; the projection puts them on ``Conversation.marks``. ``None`` keeps them, ``()`` clears them.
    conversation_marks: Optional[tuple[MessageMarkSpec, ...]] = None
    #: Whether the account's owner has read it at the provider, as of this fetch. ``None``: the
    #: provider does not say. A later change is a ``ReadData`` report, never a second message.
    read: Optional[bool] = None

    def stable_dump(self) -> dict:
        """Without ``read``: who has read a message is state on it, never a change of the message."""
        return {k: v for k, v in super().stable_dump().items() if k != "read"}

    @property
    def item_text(self) -> str:
        return self.text or ""

    @property
    def item_author(self) -> Optional[UserProfile]:
        return self.sender

    @property
    def item_time(self) -> Optional[datetime]:
        return self.sent_at

    @property
    def item_thread(self) -> Optional[str]:
        return self.conversation.key if self.conversation is not None else None

    @property
    def item_reply_to(self) -> Optional[str]:
        return self.in_reply_to.key if self.in_reply_to is not None else None


class EmailMessageData(MessageData):
    spec_kind: ClassVar[str] = "ingest.message.email"

    subject: Optional[str] = None
    #: Who else it goes to, openly. ``recipients`` stay the To line.
    cc: tuple[UserProfile, ...] = ()
    #: The HTML body, beside ``text`` (the plain one, for clients that show no HTML).
    html: Optional[str] = None

    @property
    def item_title(self) -> str:
        return self.subject or ""

    @property
    def subject_thread(self) -> str:
        """The thread an email falls back to when its provider names none: the subject, normalized."""
        return normalize_subject(self.subject or "")


class MessageItem(SourceItemSpec):
    data: Tagged[MessageData]


class ReactionMode(StrEnum):
    """What a reaction report says. ``SET``: ``emojis`` is this person's whole set on the target now
    (``()`` = they took it back) — WhatsApp and Telegram report state, and a WhatsApp removal
    carries no emoji at all, so only the holder of the previous state can tell what went. ``ADD`` /
    ``REMOVE``: a delta (Slack's ``reaction_added``)."""

    SET = "set"
    ADD = "add"
    REMOVE = "remove"


class ReactionData(Payload):
    """An emoji on a message: a change of state on ``target``, never a message of its own — it is
    not threaded and never wakes a turn. ``emojis`` are unicode; a custom emoji with no unicode
    form travels as ``:name:``."""

    spec_kind: ClassVar[str] = "ingest.message.reaction"

    target: CloudOrigin
    sender: UserProfile
    emojis: tuple[str, ...] = ()
    mode: ReactionMode = ReactionMode.SET
    sent_at: Optional[AwareDatetime] = None

    @property
    def item_author(self) -> Optional[UserProfile]:
        return self.sender

    @property
    def item_time(self) -> Optional[datetime]:
        return self.sent_at


class ReactionItem(SourceItemSpec):
    data: Tagged[ReactionData]


class ReadData(Payload):
    """The account owner's read state of ``target`` changed at the provider: a change of state on a
    message they RECEIVED, never a message of its own — not threaded, never wakes a turn. Not a
    delivery receipt: that the other side read ours is a different fact and has no report."""

    spec_kind: ClassVar[str] = "ingest.message.read"

    target: CloudOrigin
    read: bool


class ReadItem(SourceItemSpec):
    data: Tagged[ReadData]


class ArchiveData(Payload):
    """The account owner put ``target`` away at the provider without deleting it (archived there), or
    brought it back to incoming mail. A change of state on a message, like ``ReadData`` — never a message
    of its own. A message DELETED there is not this: it is named in ``ChangePage.removed``."""

    spec_kind: ClassVar[str] = "ingest.message.archive"

    target: CloudOrigin
    archived: bool


class ArchiveItem(SourceItemSpec):
    data: Tagged[ArchiveData]


class RecordData(Payload):
    """A record: a row a record source keeps, updated in place (an issue, a ticket, a table row, a
    feed entry). What every record has — a title, a text, a link; a provider narrows it with its own
    fields (``IssueData``). Stored as a ``SourceItem`` and never threaded, unlike ``MessageData``."""

    spec_kind: ClassVar[str] = "ingest.record"

    title: Optional[str] = None
    text: Optional[str] = None
    url: Optional[str] = None

    @property
    def item_title(self) -> str:
        return self.title or ""

    @property
    def item_text(self) -> str:
        return self.text or ""

    @property
    def item_permalink(self) -> Optional[str]:
        return self.url


class RecordItem(SourceItemSpec):
    data: Tagged[RecordData]


class FeedItemData(RecordData):
    """One entry of a feed or listing (an RSS item, a Hacker News story). ``author`` is an
    identity when the provider names one; ``byline`` is the display text it printed, which
    may exist without any identity behind it."""

    spec_kind: ClassVar[str] = "ingest.feed.item"

    published_at: Optional[AwareDatetime] = None
    author: Optional[UserProfile] = None
    byline: Optional[str] = None

    @property
    def item_author(self) -> Optional[UserProfile]:
        return self.author

    @property
    def item_author_name(self) -> Optional[str]:
        """The author's name, else the byline the provider printed."""
        return super().item_author_name or self.byline

    @property
    def item_time(self) -> Optional[datetime]:
        return self.published_at


class CalendarAnswer(StrEnum):
    """What someone said to an invitation."""

    NONE = "none"
    ACCEPTED = "accepted"
    MAYBE = "maybe"
    DECLINED = "declined"


class CalendarStatus(StrEnum):
    CONFIRMED = "confirmed"
    TENTATIVE = "tentative"
    CANCELLED = "cancelled"


class CalendarAttendeeSpec(DataSpec):
    """One person on a calendar entry, and what they answered."""

    spec_kind: ClassVar[str] = "ingest.calendar.attendee"
    model_config = ConfigDict(frozen=True)

    name: str = ""
    address: str = ""
    answer: CalendarAnswer = CalendarAnswer.NONE
    #: The account the calendar is read as.
    me: bool = False


class CalendarEntryData(RecordData):
    """One entry of a calendar: a meeting, a reminder, a day off. A repeating entry is one value per
    occurrence (``series`` names what repeats). ``title`` is empty when the calendar shows only that the time
    is taken.

    An all-day entry has dates, not moments: ``start`` / ``end`` are then those dates at UTC midnight, to be read
    in UTC and never moved to a reader's zone. ``end`` is exclusive, as every provider gives it."""

    spec_kind: ClassVar[str] = "ingest.calendar.entry"

    #: The entry's iCalendar UID: the same meeting in two calendars, or in an invite mail, carries the same one.
    uid: str = ""
    start: AwareDatetime
    end: AwareDatetime
    all_day: bool = False
    #: The IANA zone the entry was written in, when the provider says.
    timezone: str = ""
    organizer: Optional[CalendarAttendeeSpec] = None
    attendees: tuple[CalendarAttendeeSpec, ...] = ()
    #: What the calendar's owner answered; None when nobody invited them (their own entry).
    my_answer: Optional[CalendarAnswer] = None
    location: str = ""
    #: Where the meeting is joined (a video call).
    join_url: str = ""
    status: CalendarStatus = CalendarStatus.CONFIRMED
    #: The calendar's own name at the provider.
    calendar: str = ""
    #: The repeating entry this occurrence belongs to; empty for a single one.
    series: str = ""

    @property
    def item_time(self) -> Optional[datetime]:
        return self.start


__all__ = [
    "CalendarAnswer",
    "CalendarAttendeeSpec",
    "CalendarEntryData",
    "CalendarStatus",
    "EmailMessageData",
    "FeedItemData",
    "FileData",
    "FileItem",
    "FileKind",
    "MessageFileData",
    "ReactionData",
    "ReactionItem",
    "ReactionMode",
    "MessageData",
    "MessageItem",
    "Payload",
    "RecordData",
    "RecordItem",
    "SourceItemSpec",
    "UserProfile",
]

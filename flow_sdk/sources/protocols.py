"""Capabilities, discovered — never declared. A source has a capability exactly when
``isinstance(source, Protocol)`` says so, on every altitude: the class in-process, a
proxy over a host, a client over REST. The five contract protocols come first; the rest are
what the Flowpad runtime asks a source beyond the contract."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import Any, AsyncIterator, ClassVar, Mapping, Optional, Protocol, runtime_checkable

from flow_sdk.schema.data_spec.channel_spec import ActionSpec
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.sources.values.call import CallEvent, IncomingCall
from flow_sdk.sources.values.items import (
    CalendarAnswer,
    FileItem,
    MessageData,
    MessageItem,
    SourceItemSpec,
    UserProfile,
)
from flow_sdk.sources.values.origin import CloudOrigin
from flow_sdk.sources.values.page import DataPage


@runtime_checkable
class Readable(Protocol):
    async def get(self, origin: CloudOrigin) -> Optional[SourceItemSpec]: ...


@runtime_checkable
class Listable(Protocol):
    """One stream: the source's own ``query()``, paged by an opaque cursor. ``narrow`` updates fields of
    that query for one read (``since``, ``prefix``) and never replaces it."""

    async def fetch(
        self, cursor: Optional[str] = None, *, page_size: Optional[int] = None, narrow: Optional[Mapping[str, Any]] = None
    ) -> DataPage: ...

    def iterate(
        self, *, page_size: Optional[int] = None, narrow: Optional[Mapping[str, Any]] = None
    ) -> AsyncIterator[SourceItemSpec]: ...


@runtime_checkable
class Mutable(Protocol):
    async def create(self, data: DataSpec) -> SourceItemSpec: ...
    async def update(self, origin: CloudOrigin, changes: dict[str, Any]) -> SourceItemSpec: ...
    async def delete(self, origin: CloudOrigin) -> None: ...


@runtime_checkable
class RowFiles(Protocol):
    """A flat store of small files addressed by a relative path (``rows/acme/row.json``), each with a
    version that moves on every write -- what a dataset's rows can live in (an object-store data source,
    ``datasets/stores.py``). ``expected`` makes a write or delete conditional: the version the caller read, or
    ``""`` for "must not exist"; a mismatch is ``Conflict`` and nothing changes. A store that cannot
    condition a write atomically checks right before it and says so in its docs."""

    async def list_files(self) -> dict[str, str]: ...
    async def read_file(self, path: str) -> bytes: ...
    async def write_file(self, path: str, data: bytes, *, expected: Optional[str] = None) -> str: ...
    async def delete_file(self, path: str, *, expected: Optional[str] = None) -> None: ...


@runtime_checkable
class Openable(Protocol):
    """Read the bytes of a file the source handed out — an inbound message's attachment. The runtime
    copies them while the session is open, because a provider's link rarely outlives it."""

    def open(self, file: FileItem, *, chunk_size: int = ...) -> AbstractAsyncContextManager[AsyncIterator[bytes]]: ...


@runtime_checkable
class ByteStore(Openable, Protocol):
    async def write(self, path: str, content: AsyncIterator[bytes]) -> FileItem: ...
    async def delete(self, origin: CloudOrigin) -> None: ...


@runtime_checkable
class Messaging(Protocol):
    async def send(self, data: MessageData) -> MessageItem: ...
    async def reply(self, origin: CloudOrigin, data: MessageData) -> MessageItem: ...


@runtime_checkable
class Reacting(Protocol):
    """Put or take back our emoji on a message. ``emoji`` is unicode; the driver translates it to its
    provider's form and refuses one the channel cannot show (``Rejected``) — it never substitutes
    another. ``unreact`` with ``""`` takes back all of ours."""

    async def react(self, target: CloudOrigin, emoji: str) -> None: ...
    async def unreact(self, target: CloudOrigin, emoji: str = "") -> None: ...


@runtime_checkable
class ReadMarking(Protocol):
    """Set the account owner's read state of a message at the provider — what makes a read in
    Flowpad show there. ``target`` is the message. A provider that keeps a cursor instead of a
    per-message flag moves it to ``target``; one that cannot mark unread refuses (``Rejected``) —
    it never pretends. Marking what is already so is not an error.

    ``writes_read_state`` answers the source's own setting: writing changes the person's real
    mailbox, so the runtime calls ``mark_read`` only while it is true. (A method, not a property: a
    protocol with a data member refuses ``issubclass``.) READING the state needs no protocol: a
    driver reports it on ``MessageData.read`` and as ``ReadData`` items."""

    def writes_read_state(self) -> bool: ...

    async def mark_read(self, target: CloudOrigin, read: bool = True) -> None: ...


@runtime_checkable
class InviteAnswering(Protocol):
    """Answer a calendar invite (``flow_sdk.sources.calendar``) that arrived as ``target``: send its
    ``organizer`` the ``METHOD:REPLY`` body ``ics`` with ``subject``, as the account owner, and answer the
    message sent. Only the transport is the driver's; the reply's content is the generic iTIP one."""

    async def answer_invite(self, target: CloudOrigin, ics: str, subject: str, organizer: str) -> MessageItem: ...


@runtime_checkable
class EntryAnswering(Protocol):
    """Answer a calendar entry the account owner is invited to, at the provider itself (no reply mail, unlike
    ``InviteAnswering``). ``target`` is the entry; only the owner's own answer changes. Answers the entry as it
    now is. One the owner is not invited to is refused (``Rejected``).

    ``whole_series``: the answer is for the repeating event ``target`` is an occurrence of (its ``series``), so
    for every occurrence. On an entry that does not repeat it changes nothing."""

    async def answer_entry(
        self, target: CloudOrigin, answer: CalendarAnswer, *, whole_series: bool = False
    ) -> SourceItemSpec: ...


@runtime_checkable
class Acting(Protocol):
    """Act on a whole conversation (approve, close, merge) — the channel's ``actions`` say which.
    ``conversation`` is the conversation's origin on this source (``kind``/``namespace`` of its
    messages, ``key`` its thread handle). An action that writes a message into the conversation
    answers it, and it is recorded as ours; one that does not answers ``None``. An unknown or
    refused action raises (``Rejected``)."""

    actions: ClassVar[tuple[ActionSpec, ...]]

    async def act(self, conversation: CloudOrigin, action: str, text: str = "") -> Optional[MessageItem]: ...


def actions_of(cls: object) -> tuple[ActionSpec, ...]:
    """The actions a driver class (or source) declares, ``()`` when it is not ``Acting``. A protocol
    with a data member refuses ``issubclass``, so this reads the two members directly."""
    actions = getattr(cls, "actions", None)
    return tuple(actions) if callable(getattr(cls, "act", None)) and isinstance(actions, (tuple, list)) else ()


@runtime_checkable
class Drafting(Protocol):
    """Compose without sending: a draft is a resource with its own origin, never a send state."""

    async def draft(self, data: MessageData) -> MessageItem: ...


@runtime_checkable
class Pushed(Protocol):
    """A source the provider delivers to: one webhook payload becomes its events."""

    def events_from_webhook(self, payload: Any) -> list: ...


@runtime_checkable
class RequestAnswering(Protocol):
    """A channel an HTTP request is a message on, answered in the response."""

    def events_from_request(self, payload: Any) -> list: ...


@runtime_checkable
class ReplyFinding(Protocol):
    """A transport that can look one response up by what it answers (mail's In-Reply-To)."""

    async def find_reply(self, message_id: str) -> Optional[MessageItem]: ...


# ── beyond the contract: what the sync runtime asks ────────────────────────────


@runtime_checkable
class Verifiable(Protocol):
    """A source with a setup step a person completes (invite the bot, grant a scope)."""

    async def verify(self) -> "Verdict": ...


@runtime_checkable
class Choosing(Protocol):
    """A source that can list the remote containers a credential can see, for one config field."""

    async def choices(self, field: str) -> list[dict]: ...


@runtime_checkable
class Identified(Protocol):
    """A source that can say who it reads and posts as — every identity, primary first (a Slack
    bot answers to its user id and its bot id)."""

    async def whoami(self) -> tuple[UserProfile, ...]: ...


@runtime_checkable
class StableHandle(Protocol):
    """A source whose resources have an identity that survives a rename (an inode, a file id)."""

    def handle_of(self, item: SourceItemSpec) -> str: ...


@runtime_checkable
class CallSession(Protocol):
    """One call on the line. The provider carries the audio; this is the call's control channel —
    what was said, what the voice asks the agent, and the few things we can tell the call to do. What
    ``say`` had it say does not come back as an event: whoever said it keeps it. A live call also has
    ``finish()``: hang up, once what it was given is said and nobody is talking."""

    def events(self) -> AsyncIterator[CallEvent]: ...
    async def resolve(self, ask_id: str, answer: str) -> None: ...
    async def say(self, text: str) -> None: ...
    async def hangup(self) -> None: ...


@runtime_checkable
class Calling(Protocol):
    """A source people talk to live. A call reaches it by the provider's webhook
    (``calls_from_webhook``) or is started from our side (``start_call``: a browser's offer, a sound
    file, a number to dial); either way the runtime ``accept``s it and holds the ``CallSession``.

    ``start_call`` answers the starter (an SDP answer, a dial) and the call when it is on the line
    now — or ``None`` when the provider will ring back through the webhook (a dialled phone).

    ``instructions`` are what the voice is told. Both take them: a provider may fix them when the call is
    created (``start_call``) or when it is taken (``accept``), and a source uses the one that is its own."""

    async def start_call(self, offer: Mapping[str, Any], *, instructions: str) -> "tuple[dict, Optional[IncomingCall]]": ...
    async def accept(self, call: IncomingCall, *, instructions: str) -> CallSession: ...
    async def reject(self, call: IncomingCall) -> None: ...


class Verdict(DataSpec):
    """Whether setup is complete, and what is missing if not. ``pending`` names the units
    still waiting on a person — the granularity a person acts at."""

    spec_kind = "source.verdict"

    ready: bool
    detail: str = ""
    pending: tuple[str, ...] = ()
    #: Not ready because the provider turned the credential itself down (a dead token, a missing scope):
    #: its values are asked again, where any other reason leaves them alone.
    refused: bool = False


#: The contract capabilities, by the name a boundary reports them under.
CAPABILITIES: dict[str, type] = {
    "readable": Readable,
    "listable": Listable,
    "mutable": Mutable,
    "openable": Openable,
    "byte_store": ByteStore,
    "messaging": Messaging,
    "drafting": Drafting,
    "reacting": Reacting,
    "read_marking": ReadMarking,
    "invite_answering": InviteAnswering,
    "entry_answering": EntryAnswering,
    "acting": Acting,
    "verifiable": Verifiable,
    "choosing": Choosing,
    "identified": Identified,
    "stable_handle": StableHandle,
    "calling": Calling,
}


def capabilities_of(source: object) -> tuple[str, ...]:
    """The capability names ``source`` satisfies, in table order."""
    return tuple(name for name, proto in CAPABILITIES.items() if isinstance(source, proto))


__all__ = [
    "Acting",
    "CAPABILITIES",
    "CallSession",
    "Calling",
    "ByteStore",
    "Choosing",
    "Drafting",
    "EntryAnswering",
    "Identified",
    "InviteAnswering",
    "Listable",
    "Messaging",
    "Mutable",
    "Openable",
    "Reacting",
    "ReadMarking",
    "Readable",
    "StableHandle",
    "Verdict",
    "Verifiable",
    "actions_of",
    "capabilities_of",
]

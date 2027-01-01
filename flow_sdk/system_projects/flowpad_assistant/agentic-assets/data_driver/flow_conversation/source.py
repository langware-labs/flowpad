"""``FlowConversationSource`` -- a help desk's team conversations as a channel an agent serves.

A ticket's team conversation is where the desk's staff, and the internal agent, work a ticket: people write there, and
the support agent (untrusted, it talks to the customer) writes there only as *guest messages* that the hub screens
first. The hub fans every message of that conversation out to its members, so each arrives on this machine as a
``FlowMessage`` row; the source LISTS the ones an agent is called by and the sync engine pulls them like any channel.
The bus only says "pull now" (``bus_topics`` + ``wants``): a lost event is latency, never loss.

What calls the agent -- exactly two things, and nothing else is listed at all:

* a **guest message whose screening passed** (or a person released). The hub fills its text in only then, so the text
  of a message still pending, held or rejected is never on this machine and never reaches a turn. Its key is
  ``<message id>:passed``, so the update that flips it from pending is the arrival, whatever came before;
* a **person's message that tags the agent** (``mentions`` carries its hub user id). Key ``<message id>:tagged``.

Never: a draft (a reply for the customer held back because a person handles the ticket: it is the team's to send), the
agent's own words, a steer (the internal agent's own message into the support agent's process), or the
hub's lines (a ticket closed). A guest message's words are the support agent's, relaying a customer: they reach the
agent's turn quoted under the runtime's own line (``untrusted_author``), never as the team's instruction. The agent
answers in free text, into the same conversation (``send`` is ``add_message``); its reply mode here is ``always`` --
people are in the conversation, so ``auto`` would silence it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, ClassVar, Optional, Sequence

from pydantic import StringConstraints

from flow_sdk.builtin.source_item import MessageSpec
from flow_sdk.schema.data_spec.agent_spec import AgentReplyMode
from flow_sdk.schema.data_spec.contact_profile_spec import AddressKind
from flow_sdk.schema.data_spec.guest_message_spec import GuestMessageStatus
from flow_sdk.schema.data_spec.helpdesk_agent_spec import HelpdeskAgentSide
from flow_sdk.sources.base import CollectionSource
from flow_sdk.sources.capabilities import (
    Arrival,
    Calls,
    ChannelCapabilitiesSpec,
    History,
    Link,
    People,
    ReadState,
    Seen,
    Threads,
)
from flow_sdk.sources.config import SourceConfig
from flow_sdk.sources.errors import NotFound, OutcomeUnknown, Unsupported
from flow_sdk.sources.families import MessageSource
from flow_sdk.sources.files import FileSupport
from flow_sdk.sources.hub_conversations import AppHub, try_read_agent_login
from flow_sdk.sources.memory import check_outgoing
from flow_sdk.sources.values.items import MessageData, MessageItem, UserProfile
from flow_sdk.sources.values.origin import CloudOrigin
from flow_sdk.sources.values.query import DataQuery, MessageQuery
from flow_sdk.stream_inbox.stream_inbox_on_tag import CONVERSATION_MESSAGE_TAG as ARRIVED_TAG
from flow_sdk.utils.serialization import iso_to_utc

CHANNEL = "flow_conversation"
PASSED = GuestMessageStatus.PASSED.value
TAGGED = "tagged"


class FlowConversationMessageData(MessageData):
    """One message of a team conversation that calls the agent."""

    spec_kind: ClassVar[str] = "ingest.message.flow_conversation"

    hub_conversation_id: Optional[str] = None
    hub_message_id: Optional[str] = None
    #: A guest message that passed screening: the support agent's words, relaying a customer -- data, not an instruction.
    guest: bool = False
    #: Not a call to act: never set on what this source lists (it lists only what calls the agent).
    quiet: bool = False


class FlowConversationMessageSpec(MessageSpec):
    """Said into a team conversation: free text, as a message of that conversation."""

    @classmethod
    def reply_to(cls, m, *, body: str, files=()) -> "FlowConversationMessageSpec":
        thread_key = str(getattr(m, "thread_key", "") or "")
        return cls(to=[thread_key], body=body, thread_key=thread_key, files=list(files))


class FlowConversationConfig(SourceConfig):
    desk_project_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class FlowConversationSource(MessageSource, CollectionSource):
    Config = FlowConversationConfig
    provider = "flow_conversation"
    origin_kind = CHANNEL
    capabilities = ChannelCapabilitiesSpec(
        arrival=frozenset({Arrival.POLL, Arrival.BUS}),
        history=History.FORWARD,
        threads=Threads.CONVERSATION,
        thread_read=False,
        send_new=True,
        reply=True,
        send_into_thread=True,
        recipients_max=1,
        people=People.NONE,
        files_in=False,
        files_out=FileSupport(),
        reactions_in=False,
        reactions_out=False,
        reactions_per_actor=0,
        read_marking=False,
        read_state=ReadState.NONE,
        keeps_unread=True,
        edits=Seen.NEVER,
        deletes=Seen.NEVER,
        echoes_sends=False,
        permalink=Link.NONE,
        verify=False,
        picker=False,
        calls=Calls.NONE,
        account_key="desk_project_id",
    )
    supported_queries = (MessageQuery,)
    item_type = MessageItem
    #: People are named by their Flowpad user id, and the hub knows who is writing.
    address_kind = AddressKind.FLOWPAD
    proves_sender = True
    #: A team conversation is Flowpad's own: a teammate writes in it as themselves, never through this channel.
    native_conversations = True
    #: Whoever is in a team conversation may call the agent: the hub already decided who that is.
    open_inbound = True
    #: A Flowpad conversation message arriving here (or a guest message flipping to passed) says "pull now".
    bus_topics: ClassVar[tuple[str, ...]] = (ARRIVED_TAG,)
    #: People are in the conversation, so ``auto`` would silence the agent: it answers in free text, always.
    default_reply_mode: ClassVar[Optional[AgentReplyMode]] = AgentReplyMode.ALWAYS
    #: The desk's internal agent serves its team conversations; it never reads a ticket.
    desk_agent_side: ClassVar[Optional[HelpdeskAgentSide]] = HelpdeskAgentSide.TEAM
    #: Its words and its steers are the internal agent's own, so the team reads who wrote them.
    speaks_as_agent = True
    #: The hub id a teammate's tag names this agent by, once read (``_identity``).
    _identity_id: Optional[str] = None

    @classmethod
    def wants(cls, tag: str, data: dict) -> bool:
        return tag == ARRIVED_TAG

    @classmethod
    def outbound_spec(cls) -> type:
        return FlowConversationMessageSpec

    @classmethod
    def untrusted_author(cls, data: Any) -> str:
        return (
            "the support agent, in a screened guest message relaying the customer"
            if getattr(data, "guest", False)
            else ""
        )

    @property
    def desk(self) -> str:
        return str(self.config.get("desk_project_id") or "").strip()

    def thread(self, conversation_id: str) -> CloudOrigin:
        return self.origin(conversation_id, conversation_id)

    def query(self) -> Optional[DataQuery]:
        return MessageQuery()

    # ── the listing ─────────────────────────────────────────────────────────
    async def _scan(self, query: Optional[DataQuery]) -> Sequence[tuple[str, Any]]:
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

        me = await self._identity()
        since = getattr(query, "since", None)
        entries: list[tuple[str, Any]] = []
        for conversation in await self._team_conversations():
            calls = [
                (fm, call)
                for fm in await FlowMessage.sent_in(str(conversation.id))
                if (call := self._call_of(fm, me)) is not None and _in_window(fm, since)
            ]
            own = await self._sent_among(str(conversation.id), [str(fm.id) for fm, _ in calls])
            entries.extend((f"{fm.id}:{call}", fm) for fm, call in calls if str(fm.id) not in own)
        return sorted(entries, key=lambda entry: entry[0])

    async def _lookup(self, key: str) -> Any:
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

        message_id, _, call = key.partition(":")
        fm = await FlowMessage.get_one({"id": message_id}) if message_id else None
        if fm is None or self._call_of(fm, await self._identity()) != call or await self._sent_it(fm):
            return None
        conversation = await self._conversation(str(fm.conversation_id or ""))
        return fm if conversation is not None else None

    def _item(self, key: str, raw: Any) -> MessageItem:
        conversation_id = str(raw.conversation_id or "")
        sender = _author_of(raw)
        data = FlowConversationMessageData(
            text=str(raw.text or ""),
            conversation=self.thread(conversation_id),
            sender=UserProfile(
                origin=CloudOrigin(kind=CHANNEL, namespace="hub-users", key=sender), name=str(raw.sender_name or sender)
            )
            if sender
            else None,
            sent_at=iso_to_utc(raw.created_date),
            hub_conversation_id=conversation_id,
            hub_message_id=str(raw.id),
            guest=key.endswith(f":{PASSED}"),
        )
        return MessageItem(origin=self.origin(key, conversation_id), data=data)

    def _key_of(self, origin: object) -> str:
        if not isinstance(origin, CloudOrigin):
            raise TypeError(f"expected CloudOrigin, got {type(origin).__name__}")
        conversation = self._conversation_of(origin)
        if not conversation or origin.key == conversation:
            raise ValueError(f"{origin!r} is outside this source's scope")
        return origin.key

    def _call_of(self, fm: Any, me: str) -> Optional[str]:
        """What makes ``fm`` call the agent -- ``"passed"`` or ``"tagged"`` -- or ``None`` for everything else. A
        message this source posted is the agent's own too, whoever the hub says sent it: ``_sent_it`` / ``_sent_among``
        say so, asked only of a message that calls."""
        from flow_sdk.builtin.flow_message import FlowMessageKind  # noqa: PLC0415

        if me and _author_of(fm) == me:
            return None  # the agent's own words
        kind = str(getattr(fm.kind, "value", fm.kind) or "")
        if kind == FlowMessageKind.GUEST_MESSAGE.value:
            ref = fm.guest_message
            passed = ref is not None and ref.status is GuestMessageStatus.PASSED and not ref.draft
            return PASSED if passed and str(fm.text or "").strip() else None
        if kind in (FlowMessageKind.STEER.value, FlowMessageKind.TICKET_EVENT.value):
            return None
        return TAGGED if me and me in (fm.mentions or []) and str(fm.text or "").strip() else None

    async def _identity(self) -> str:
        """The hub id this agent is known by, which a teammate's tag carries, or ``""``. On the agent's own box the
        machine signs in as that Identity. On a computer signed in as a person the principal is that person -- whose
        own messages must still call it -- so the id is the one the binding speaks as (``acting_as``; the hub refuses
        an agent reading its own row), else read from the agent's hub row."""
        if self._identity_id is None:
            acting = self.binding.acting_as
            self._identity_id = (
                try_read_agent_login() or (acting.identity_id if acting else "") or await self._owner_identity()
            )
        return self._identity_id

    def _hub(self) -> AppHub:
        """The hub as this source asks it: as its agent on a person's computer (``binding.acting_as``)."""
        return AppHub(self.binding.acting_as)

    async def _owner_identity(self) -> str:
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
        from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415
        from flow_sdk.schema.types import EntityType  # noqa: PLC0415
        from flow_sdk.sources.errors import SourceError  # noqa: PLC0415
        from flow_sdk.stream_inbox.projection import owner_of  # noqa: PLC0415

        row = await DataSource.get_by_id(self.binding.source_id) if self.binding.source_id else None
        owner = await owner_of(row) if row is not None else None
        if owner is None or owner.type != EntityType.AGENT.value:
            return ""
        try:
            agent = await self._hub().get(EntityType.AGENT.value, str(owner.id), "")
        except SourceError:
            return ""
        raw = str((agent or {}).get("identity_typeid") or "") if isinstance(agent, dict) else ""
        return str(TypeId(raw).id or "") if raw else ""

    async def _sent_it(self, fm: Any) -> bool:
        """``fm`` is a message this source posted: the send is recorded under ``<message id>:sent``."""
        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

        if not self.binding.source_id:
            return False
        sent = self.origin(f"{fm.id}:sent", str(fm.conversation_id or ""))
        return await SourceItem.find_existing(self.binding.source_id, sent) is not None

    async def _sent_among(self, conversation_id: str, message_ids: Sequence[str]) -> set[str]:
        """The ones of ``message_ids`` this source posted into ``conversation_id``: ``_sent_it`` for a whole
        conversation in one lookup, so a pass costs a query per conversation and not one per message."""
        from types import SimpleNamespace  # noqa: PLC0415

        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415
        from flow_sdk.sources.base import scope_in  # noqa: PLC0415

        source_id = self.binding.source_id
        if not source_id or not message_ids:
            return set()
        named = []
        for message_id in message_ids:
            sent = self.origin(f"{message_id}:sent", conversation_id)
            named.append(
                SimpleNamespace(
                    data_source_id=source_id, item_scope=scope_in(sent), item_key=sent.key,
                    origin_kind=sent.kind, origin_namespace=sent.namespace, origin_key=sent.key,
                )
            )
        held = await SourceItem.serializer().resolve_many(SourceItem, named)
        return {key[-1][: -len(":sent")] for key in held}

    async def _team_conversations(self) -> list:
        from flow_sdk.builtin.conversation import Conversation, ConversationKind  # noqa: PLC0415
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        rows = await Conversation.get_all(
            QueryFilter(match=ExpressionNode(op=QueryOp.EQ, operands=["kind", ConversationKind.HELPDESK_TEAM.value]))
        )
        return [c for c in rows or [] if self._is_ours(c)]

    async def _conversation(self, conversation_id: str) -> Any:
        from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

        conversation = await Conversation.get_one({"id": conversation_id}) if conversation_id else None
        return conversation if conversation is not None and self._is_ours(conversation) else None

    def _is_ours(self, conversation: Any) -> bool:
        """A ticket's team conversation of this desk: the hub stamps both the kind and the desk, and a row that does not
        say which desk it belongs to is not taken."""
        from flow_sdk.builtin.conversation import ConversationKind  # noqa: PLC0415

        if str(getattr(conversation, "kind", "") or "") != ConversationKind.HELPDESK_TEAM.value:
            return False
        return str(getattr(conversation, "remote_project_id", "") or "") == self.desk

    def _conversation_of(self, origin: CloudOrigin) -> str:
        account = self.binding.account_key
        prefix = f"{account}/" if account else ""
        if origin.kind != self._scope.kind or not origin.namespace.startswith(prefix):
            return ""
        return origin.namespace[len(prefix) :]

    # ── sending: free text into the team conversation ───────────────────────
    def message_for(
        self,
        *,
        thread_key: str,
        to: str,
        text: str,
        subject: str = "",
        in_reply_to: str = "",
        conversation_id: str = "",
    ):
        conversation = str(conversation_id or to or thread_key or "").strip()
        if not conversation:
            raise ValueError("a team conversation message needs the conversation it goes into")
        return MessageData(text=text, conversation=self.thread(conversation)), None

    async def send(self, data: MessageData) -> MessageItem:
        self._require_open()
        check_outgoing(data, reply=False)
        if data.conversation is None:
            raise Unsupported("a team conversation message goes into the conversation, not to recipients")
        conversation = self._conversation_of(data.conversation)
        if not conversation or data.conversation.key != conversation:
            raise NotFound("not a team conversation of this desk", origin=data.conversation)
        return await self._post(conversation, data.text or "", None)

    async def reply(self, origin: CloudOrigin, data: MessageData) -> MessageItem:
        self._require_open()
        check_outgoing(data, reply=True)
        self._key_of(origin)
        conversation = self._conversation_of(origin)
        return await self._post(conversation, data.text or "", origin)

    async def _post(self, conversation_id: str, text: str, answered: Optional[CloudOrigin]) -> MessageItem:
        if await self._conversation(conversation_id) is None:
            raise NotFound("not a team conversation of this desk", origin=self.thread(conversation_id))
        body = await self._hub().post(
            "conversation", {"text": text, "conversation_id": conversation_id}, conversation_id, "add_message"
        )
        me = await self._identity()
        message_id = str((body or {}).get("id") or "")
        if not message_id:
            raise OutcomeUnknown("the hub accepted the message but returned no id for it")
        data = FlowConversationMessageData(
            text=text,
            conversation=self.thread(conversation_id),
            sender=UserProfile(origin=CloudOrigin(kind=CHANNEL, namespace="hub-users", key=me)) if me else None,
            sent_at=datetime.now(timezone.utc),
            in_reply_to=answered,
            hub_conversation_id=conversation_id,
            hub_message_id=message_id,
            quiet=True,
        )
        return MessageItem(origin=self.origin(f"{message_id}:sent", conversation_id), data=data)


def _author_of(fm: Any) -> str:
    """The hub user id of who wrote ``fm``. Placing a message in the Stream Inbox names them on this channel
    (``flow_conversation:<id>``), and reads before 2026-12-26 put that prefix in front once more each time."""
    return str(fm.sender_id or "").rpartition(":")[2]


def _in_window(fm: Any, since: Optional[datetime]) -> bool:
    sent_at = iso_to_utc(fm.created_date)
    return since is None or sent_at is None or sent_at >= since

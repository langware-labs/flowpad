from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, FrozenSet, List, NamedTuple, Optional

from pydantic import PrivateAttr, computed_field, field_validator, model_validator

from flow_sdk._compat import UTC, StrEnum  # 3.10-safe StrEnum (project pins py3.10)
from flow_sdk.api.api_types.api_field import APIField, Persist, Sharing
from flow_sdk.api.api_types.identifier import is_valid_entity_id
from flow_sdk.builtin.conversation_channel import HOME_CHANNEL, channel_spec
from flow_sdk.builtin.required_app import RequiredApp
from flow_sdk.builtin.user import normalize_email, recipient_user_id
from flow_sdk.core import Entity
from flow_sdk.core.entity.projected_fields import PROJECTION_SENTINEL, ProjectedFields
from flow_sdk.core.urls.service_urls import build_hub_url
from flow_sdk.db.drivers.db_base_record import BuiltinEntityType, TypeId
from flow_sdk.schema.data_spec.channel_spec import ChannelSpec
from flow_sdk.schema.data_spec.chat_room_spec import ChatRoom
from flow_sdk.schema.data_spec.contact_match_spec import SenderContactSpec
from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile
from flow_sdk.schema.data_spec.message_filing_spec import MessageFilingSpec
from flow_sdk.schema.types import MEMBERSHIP_CONTAINER_TYPES, EntityType
from flow_sdk.sources.values.items import MessageMarkSpec
from flow_sdk.stream_inbox._locks import keyed_loop_lock, new_registry
from flow_sdk.tags.envelope import parse_target


class MessageRef(NamedTuple):
    """A reference to one message in a conversation's ordered log: which message
    (``id`` — the FlowMessage id, local ``@`` marker stripped so it matches
    hub-side ids) and when it landed (``landed_at`` — None when the projected
    timestamp is missing/unparseable). Parsed from ``Conversation.message_ids``."""

    id: str
    landed_at: Optional[datetime]


#: The sidecar on a conversation's private context entry that marks the web app it is shown through on this
#: computer (``Conversation.set_app``). Mirrors the frontend's ``Conversation.appTypeId``.
APP_ROLE = {"role": "app"}


def _ref_sort_key(ref: "MessageRef") -> tuple:
    """Total order over message refs, oldest-first, that cannot raise.

    Two hazards a bare ``landed_at`` key would hit: ``None`` (a missing or
    unparseable projected timestamp) is not comparable, and a naive datetime
    is not comparable to an aware one — both appear in real projections, and
    either one raises TypeError inside ``max``. Timestamped refs always beat
    untimestamped ones; everything is compared in UTC.
    """
    from datetime import timezone  # noqa: PLC0415

    landed = ref.landed_at
    if landed is None:
        return (0, 0.0)
    if landed.tzinfo is None:
        landed = landed.replace(tzinfo=timezone.utc)
    return (1, landed.timestamp())


def member_label(member: dict) -> str:
    """How a conversation member is named in plain text: ``name (role)``,
    falling back to email then user id."""
    label = member.get("name") or member.get("email") or member.get("user_id") or "?"
    role = ", ".join(member.get("roles") or [])
    return f"{label} ({role})" if role else str(label)


class ConversationKind(StrEnum):
    """How a conversation should be interpreted across the UI/hub.

    ``DIRECT`` is the default 1:1 / group conversation. ``HELPDESK`` marks a
    support "ticket": a guest opens it against a helpdesk project, staff pick
    it up from a shared pool, and replies are displayed under the project's
    single ``helpdesk.display_name`` identity rather than the individual
    responder (see ``Project.helpdesk``). This field is **hub-authoritative**
    — it is stamped by ``Project.start_guest_conversation`` and must never be
    honored from a client-supplied payload (anti-spoof).
    """

    DIRECT = "direct"
    HELPDESK = "helpdesk"
    #: An agent owner's IT message to its deployments: one reply per machine, written by the hub.
    IT = "it"
    #: A project's Monitoring channel: the hub posts one message per Issue and keeps it current.
    MONITORING = "monitoring"
    #: A help-desk ticket's private team conversation: the desk's staff and its agents. Stamped by the hub.
    HELPDESK_TEAM = "helpdesk_team"
    #: The owner of a connected machine talking to the assistant on it. Stamped by the hub.
    REMOTE_CONTROL = "remote_control"


class CreateInviteStatus(StrEnum):
    """What the hub says about each invitation of a create that carried ``members``."""

    OK = "ok"
    SKIPPED = "skipped"
    FAILED = "failed"


class ConversationStatus(StrEnum):
    """Whether a ticket is still awaiting an answer. Mirrors the hub's field of
    the same name, which is authoritative and enforces the same two values."""

    OPEN = "open"
    CLOSED = "closed"


if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.asset_exchange import AssetExchange
    from flow_sdk.builtin.flow_message import FlowMessage
    from flow_sdk.builtin.message_thread import MessageThread


class SendRefused(ValueError):
    """The send did not happen. ``data``: what the refusal carries for the caller (the files git excludes)."""

    def __init__(self, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.data = data


# Kept as module-level aliases: `fs_store/operations/conversation.py` imports
# `_PROJECTION_SENTINEL` from here, and the guard itself now lives in the
# shared `ProjectedFields` mixin (one sentinel for every projected entity).
_PROJECTION_SENTINEL = PROJECTION_SENTINEL

_PROJECTED_FIELDS = frozenset(
    {"message_ids", "message_count", "attachment_count", "is_unread", "unread_count", "archived", "needs_you_message", "untrusted_count", "blocked", "sender_contact",
     "required_app",
     # Not derived, guarded for the same reason: a save of a copy read before the archive would undo it.
     "archived_at"}
)


# Shared-context asset types the hub hosts as first-class nodes, so a share can
# grant a DURABLE ``reader`` role edge on the asset ITSELF (minted on accept
# alongside the conversation ``member`` grant) instead of access living only in
# the thread. Extend as more asset types gain a hub model (see the hub's
# ``BuiltinEntityType`` / ``builtin/`` registrations). Doc types (``markdown`` …)
# are intentionally absent: the hub doesn't host them; they keep riding the
# message bundle and stay local. (Ideally this becomes a ``hub_hostable`` flag on
# the type's ``TypeInfo`` so a new type lights up without editing this tuple.)
_HUB_SHAREABLE_ASSET_TYPES = (EntityType.SKILL.value, EntityType.SUBAGENT.value)


def _coerce_context_typeid(ref) -> Optional[TypeId]:
    """Best-effort ``TypeId`` from a ``shared_context_entities`` entry.

    Entries arrive as a ``TypeId``, a ``"<type>-<id>"`` string, or a
    ``{"type", "id"}`` dict. Returns ``None`` for anything unparseable."""
    try:
        if isinstance(ref, TypeId):
            return ref
        if isinstance(ref, str):
            return TypeId(ref)
        if isinstance(ref, dict) and ref.get("type") and ref.get("id"):
            return TypeId(f"{ref['type']}-{ref['id']}")
    except Exception:  # noqa: BLE001
        return None
    return None


_ROW_LOCKS = new_registry()
_DELIVERY_LOCKS = new_registry()


def conversation_row_lock(conversation_id: str) -> asyncio.Lock:
    """The lock every create-or-merge of one conversation's local row holds.

    Two writers materialize the same row: a ticket opened HERE (``ensure_conversation_entity``)
    and the hub's push of it back (``hub_bridge._handle_conversation_op``). Each read "no row"
    and saved a whole new one, the later save winning — the hub's untitled row over the local
    title. Held across the read and the save, the second writer sees the first's row and merges.
    """
    return keyed_loop_lock(_ROW_LOCKS, conversation_id)


class Conversation(ProjectedFields, Entity):
    """A conversation composed into a Task (or other parent entity).

    message_ids is a JSON-encoded list of typed Pointers projected from the
    on-disk ``conversation.jsonl``:
      [{"typeid": "flow_message-@<id>", "ts": "<ISO>"}, ...]

    Message content lives in individual FlowMessage records (fetched by id).
    The source of truth is ``conversation.jsonl``; ``message_ids`` and
    ``message_count`` are projections written only by
    ``ConversationRecord.sync_to_db``. Direct mutation raises.
    """

    type: str = APIField(default="conversation")
    # Persisted to the record: it is what the conversation is found by (the record's own ``name``
    # is a generated ``conversation-<id>``, and search reads the record's title).
    title: Optional[str] = APIField(default=None, persist=Persist.TRUE)
    # Conversation interpretation. ``direct`` (default) is a normal 1:1/group
    # conversation; ``helpdesk`` marks a support ticket whose responder
    # identity is masked behind ``Project.helpdesk.display_name``. Stamped by
    # the hub's ``Project.start_guest_conversation`` — never trusted from a
    # client payload. See ``ConversationKind``.
    kind: ConversationKind = APIField(default=ConversationKind.DIRECT)
    # The hub stamps it on the 1:1 conversation that holds invite messages (every share from one person
    # to another lands in their conversation). The stream inbox's Invites view is a query on it.
    carries_invite: bool = APIField(default=False)
    # Settlement state, mirrored from the hub's close/reopen answers (``_hub_reflect.mirror_answer``) and by
    # ``_upsert_hub_conversation_metadata``. The requester's portal reads this
    # LOCAL row, so without the mirror a ticket they just closed keeps
    # presenting as open on the surface they closed it from.
    status: ConversationStatus = APIField(default=ConversationStatus.OPEN)
    # The hub's owner of the conversation, under the hub's own name and copied as is. ``None`` for a
    # conversation that never left this machine (its owner is this machine's user: ``remote`` is false)
    # and for hub rows without one (share/diagnostics). ``created_by`` stays the row's own attribution.
    initiated_by: Optional[str] = APIField(default=None, sharing=Sharing.HUB_READ)
    # Whose stream inbox lists this conversation — the local user's or an Agent's. Not
    # ``initiated_by`` (the hub's owner, a bare user uuid) and not the
    # roster's ``owner`` role (hub-side authz): this is the LOCAL partition key
    # the stream inbox filters by, set from the thread that minted the conversation.
    # `None` on rows written before the field existed; `stream_inbox.projection.owner_of`
    # resolves those to the local user. PRIVATE — never travels.
    owner: Optional[TypeId] = APIField(default=None, sharing=Sharing.PRIVATE)
    # Local Stream Inbox grouping only. This never changes containment, membership or sharing.
    parent_conversation_id: Optional[str] = APIField(default=None, sharing=Sharing.PRIVATE, persist=Persist.TRUE)
    # How it was placed: the ``message-filing`` agent's answer, a person grouping it by hand, or the session
    # that sent it with others (``stream_inbox.filing``). Set once; a filed conversation is never filed again by the agent.
    filing: Optional[MessageFilingSpec] = APIField(default=None, sharing=Sharing.PRIVATE, persist=Persist.TRUE)
    # The channel this conversation replies through. Every conversation has one: born
    # ``flowpad`` (Flowpad's own chat, `conversation_channel.HOME_CHANNEL`), and adopted by
    # a data source's channel (``gmail``, ``slack``, ``helpdesk``) when the stream inbox
    # projection places its first message there (`adopt_channel`). What the channel IS —
    # chip, transport, attachments — is `channel_spec`, never a test of this string.
    # ``channel`` is shared with the hub (its ``Conversation.channel``) so every member and the hub
    # page render the same badge; a hub row that never had one answers ``null``, which the mirror
    # skips, so it never blanks this. A conversation that stays on this machine keeps its own.
    # ``channel_source_id`` is a row in OUR database the conversation belongs to -- its data source, or (on the
    # Automations channel) its automation's ``trigger-<id>`` -- so it is PRIVATE.
    channel: str = APIField(default=HOME_CHANNEL)
    channel_source_id: Optional[str] = APIField(default=None, sharing=Sharing.PRIVATE)
    # The driver behind the channel — two drivers can speak one channel (WhatsApp's Cloud API and an
    # external WhatsApp connector are both ``whatsapp``), and what the channel can do (files, quotes, reactions) is the
    # driver's. Stamped with ``channel_source_id``.
    channel_provider: Optional[str] = APIField(default=None, sharing=Sharing.PRIVATE)
    # Whether someone other than the person answers this channel's messages — an Agent or a deployment
    # (``message_channel_routes.answered_by``). ``False`` for a person's own channel (their Tasks channel): an inbound
    # message there waits for no one, so the surface shows no "picked up / handling / replied" line.
    # ``None`` = not yet known (stamped by the projection with ``channel_source_id``).
    channel_answered: Optional[bool] = APIField(default=None, sharing=Sharing.PRIVATE)
    # ── the conversation on its channel: an email topic, a chat, a phone call, a Slack thread ──
    # Who it is with, as the channel addresses them (an email address, a phone number, a Slack channel):
    # stamped from its first message and extended as others join, so a reply — or the first message of
    # one WE started — goes to them rather than to whoever wrote last. When it began and ended, in
    # message time: a call ends on hang-up, a chat when its source's thread timeout retires it; an
    # email topic or a Slack thread stays open. PRIVATE: third parties' addresses, facts of this machine.
    address: List[str] = APIField(default_factory=list, sharing=Sharing.PRIVATE)
    #: The same people as ``address``, each with the name the channel gave: what the participants line draws.
    participants: List[ContactProfile] = APIField(default_factory=list, sharing=Sharing.PRIVATE)
    #: The room it is held in (a Slack channel, a WhatsApp group), named; ``None`` for email and a one-to-one chat.
    room: Optional[ChatRoom] = APIField(default=None, sharing=Sharing.PRIVATE)
    started_at: Optional[datetime] = APIField(default=None, sharing=Sharing.PRIVATE)
    ended_at: Optional[datetime] = APIField(default=None, sharing=Sharing.PRIVATE)
    #: Chips the source puts on the whole conversation (``MessageData.conversation_marks``).
    marks: List[MessageMarkSpec] = APIField(default_factory=list, sharing=Sharing.PRIVATE)
    #: The app it needs, by the people in it, and which one that is here. Projected by ``required_app.refresh``.
    #: PRIVATE: what is installed here is this machine's.
    required_app: Optional[RequiredApp] = APIField(None, sharing=Sharing.PRIVATE)
    remote_project_id: Optional[str] = APIField(None)
    remote_project_name: Optional[str] = APIField(None)
    # A conversation written here FOR the hub, not there yet — an ask for help captured before
    # delivery (``ask-for-help``). ``Conversation.deliver`` creates it there first, then clears this.
    # And the project the person was in when they asked, so the ask lists with it (a ticket lives
    # under the desk's project, not theirs). Both PRIVATE: this machine's bookkeeping.
    awaits_hub: bool = APIField(default=False, sharing=Sharing.PRIVATE)
    origin_project_id: Optional[str] = APIField(None, sharing=Sharing.PRIVATE)
    message_count: int = APIField(0, sharing=Sharing.PRIVATE)
    # Files attached across the conversation's messages — the StreamInbox row's paperclip. Projected
    # with ``message_count``, so the row shows it without loading a single message.
    attachment_count: int = APIField(0, sharing=Sharing.PRIVATE)
    # Senders with a message held for the user's approval (``stream_inbox.trust``) — the row's "N untrusted".
    untrusted_count: int = APIField(0, sharing=Sharing.PRIVATE)
    # Everything it received came from contacts the user blocked (``stream_inbox.trust``): not listed.
    blocked: bool = APIField(default=False, sharing=Sharing.PRIVATE)
    # The contact who wrote it from another channel, with the matcher's state on them (``stream_inbox.trust``).
    sender_contact: Optional[SenderContactSpec] = APIField(None, sharing=Sharing.PRIVATE)
    # Who is in the conversation: the hub's ``members``, copied as is.
    members: List[dict] = APIField(default_factory=list, sharing=Sharing.HUB_READ)
    # JSON-encoded [{"typeid": ..., "ts": ...}] — a projection of the pointer
    # log, like ``message_count``: rebuilt locally, never accepted from the hub.
    message_ids: Optional[str] = APIField(None, sharing=Sharing.PRIVATE)
    #: The hub's answer to this conversation's create (``Entity.share``), read by ``share``.
    _create_answer: dict = PrivateAttr(default_factory=dict)
    # Conversation-scoped default transfer mode for asset shares. When True,
    # asset shares into this conversation ride as Git-origin metadata (the
    # receiver clones/pulls on an explicit Download) instead of copied bytes.
    # Hub-synced and fanned to all participants (rides ``_fanout_self_update``),
    # so the choice is remembered and inherited by later replies from either
    # side. Defaults False (copy) — the sender opts in per conversation via the
    # Share dialog's Git toggle. Plain-text replies never change it.
    git_sharing_enabled: bool = APIField(default=False)
    # The hub parent ``updated_date`` this device has RECONCILED THROUGH — the
    # catch-up watermark, in the hub's clock, never the local one. Advanced only
    # after a message reconcile actually succeeds (see the conversation-list
    # drain), so it certifies work that happened rather than a row we merely saw.
    #
    # Why not reuse ``updated_date``: on Conversation that field is LOCAL recency,
    # rewritten by ``ConversationRecord`` from the messages' own clocks (so a bare
    # hub touch can't surface a days-old thread as "just now"). Those clocks are
    # by construction EARLIER than the hub's parent stamp, so a synced row settles
    # permanently BEHIND the hub: a ``hub.updated_date > local.updated_date`` gate
    # never closes, and every catch-up re-ran the full per-conversation +
    # per-message hub fan-out for conversations with nothing to fetch.
    #
    # Why not ``fetched_at``: that is a local wall clock, so it is skew-prone —
    # and its own contract forbids using it as a correctness gate. Hub-clock to
    # hub-clock has neither problem. LOCAL_ONLY: never sent to the hub.
    hub_updated_date: Optional[datetime] = APIField(default=None, sharing=Sharing.PRIVATE)
    # Whether this conversation is unread for the local viewer — the ONE answer every
    # row and the badge render, computed by `stream_inbox.recompute_unread` from
    # `conversation_unread_count` > 0 (latest received message unread, or a pending
    # invitation). The frontend reads it; it does not recompute it. LOCAL_ONLY.
    is_unread: bool = APIField(default=False, sharing=Sharing.PRIVATE)
    #: How many messages are waiting for this user, newest first up to the first one read or sent
    #: by them (``stream_inbox.conversation_unread_count``); a pending invitation is at least 1.
    #: Projected beside ``is_unread`` by the same recompute, so the two never disagree.
    unread_count: int = APIField(default=0, sharing=Sharing.PRIVATE)
    #: ``is_archived()`` stored, so a paged stream inbox filters its views in the query. Projected beside
    #: ``is_unread`` by the same recompute (which every archive, unarchive and landing message triggers).
    archived: bool = APIField(default=False, sharing=Sharing.PRIVATE)
    #: The message this conversation waits for the local user with, "" when it does not
    #: (``stream_inbox.message_needing_you``): what the Messages "needs you" list holds and its counter counts.
    #: Projected beside ``is_unread`` by the same recompute.
    needs_you_message: str = APIField(default="", sharing=Sharing.PRIVATE)
    projected_fields: ClassVar[FrozenSet[str]] = _PROJECTED_FIELDS
    projection_writer: ClassVar[str] = (
        "ConversationRecord.sync_to_db (message_ids/message_count/attachment_count) or stream_inbox.recompute_unread (is_unread/unread_count/archived/needs_you_message) or set_archived (archived_at) or required_app.refresh (required_app)"
    )

    @classmethod
    def hub_clock_moved(cls, local: "Conversation", hub_updated: Optional[datetime]) -> bool:
        """Has the hub row changed since we last reconciled it?

        Hub clock vs hub clock — ``hub_updated`` against ``local.hub_updated_date``.
        Lives here, beside the field it reads, because ``Entity.is_stale`` gives the
        WRONG answer for a Conversation: it compares against ``updated_date``, which
        on this type is a local projection rather than the hub's clock, so it never
        converges (see the ``hub_updated_date`` comment above). Callers deciding
        whether to re-pull a conversation from the hub must use this, not ``is_stale``.

        A hub payload with no ``updated_date`` (old hub) cannot prove movement — the
        caller's message-count check is then the only signal. A local row that has
        never recorded a watermark IS drifted: that is the one-time pass for rows
        written before this field existed, and it self-heals on first reconcile.
        """
        if hub_updated is None:
            return False
        return cls._as_datetime(local.hub_updated_date) != hub_updated

    # Strip-only dismissal. When set, the Recent Conversations strip hides
    # this row UNTIL a FlowMessage newer than ``dismissed_at`` is appended
    # (auto-revive on new activity). The stream inbox ignores this field entirely.
    dismissed_at: Optional[datetime] = APIField(default=None, sharing=Sharing.PRIVATE)
    # Conversation-level archive. Honored by **both** stream inbox and Recent strip
    # — the conversation is hidden everywhere UNTIL a FlowMessage newer than
    # ``archived_at`` lands (auto-revive on new activity, same comparison
    # pattern as ``dismissed_at``). Per-message ``FlowMessage.is_read``
    # remains independent and is not affected by archive.
    archived_at: Optional[datetime] = APIField(default=None, sharing=Sharing.PRIVATE)
    # When this conversation's plan sessions were last linked into its context (``index-plan-sessions``):
    # sessions started before the link existed are found once, then never searched for again.
    plan_sessions_indexed_at: Optional[datetime] = APIField(default=None, sharing=Sharing.PRIVATE)
    # Local recency (``project_pointers_to_entity``, from the messages' own clocks): the hub
    # re-stamps its ``updated_date`` on bare touches, so it is never adopted as this — the hub
    # clock is ``hub_updated_date``. Derived: renaming the conversation or attaching a session to it is
    # not a message, so an ordinary update keeps it (``updated_date_is_derived``).
    updated_date: Optional[datetime] = APIField(None, sharing=Sharing.PRIVATE)
    updated_date_is_derived: ClassVar[bool] = True
    # The staffers who picked a helpdesk ticket up (user ids); the hub computes it.
    picked_up_by: List[str] = APIField(default_factory=list, sharing=Sharing.HUB_READ)
    # Whether anyone picked it up -- all a requester learns: their ``picked_up_by`` stays empty.
    staffed: bool = APIField(default=False, sharing=Sharing.HUB_READ)
    # Whether the desk's assistant answers on this ticket: a pickup disables it, staff switch it (``assistant``).
    # ``None``: not a ticket, the reader is its requester, or a hub without the switch.
    assistant_enabled: Optional[bool] = APIField(default=None, sharing=Sharing.HUB_READ)
    # Since when the requester waits for an answer (ISO time); empty when they do not.
    waiting_since: str = APIField(default="", sharing=Sharing.HUB_READ)

    def check_stream_inbox_parent_unchanged(self, parent_id: str | None) -> None:
        if parent_id != self.parent_conversation_id:
            raise ValueError("parent_conversation_id can only be set at creation")

    async def validate_stream_inbox_parent(self, someone_typeid: str) -> None:
        """A new child and its parent must both belong to the caller's personal Stream Inbox."""
        parent_id = self.parent_conversation_id
        if parent_id is None:
            return
        if not is_valid_entity_id(parent_id) or parent_id == self.id:
            raise ValueError("Invalid parent_conversation_id")

        from flow_sdk.stream_inbox.projection import default_owner, owner_of

        local = await default_owner()
        parent = await Conversation.get_by_id(parent_id)
        if (
            not local
            or str(local) != str(someone_typeid)
            or not parent
            or parent.system
            or await owner_of(parent, local_owner=local) != local
            or await owner_of(self, local_owner=local) != local
        ):
            raise ValueError("Parent conversation is unavailable in this Stream Inbox")
        if parent.parent_conversation_id:
            raise ValueError("A child conversation cannot have children")

    async def set_stream_inbox_parent(
        self, parent_id: str | None, someone_typeid: str, *, filing: Optional[MessageFilingSpec] = None
    ) -> None:
        """Group this conversation under ``parent_id``, move it there, or take it out (None): the one
        writer of ``parent_conversation_id`` after creation. One level: a conversation dropped on a
        child lands under that child's parent, and one that has children of its own cannot be grouped.
        ``filing`` says who placed it; without it a person did this, and the agent leaves it alone."""
        async with type(self).held(str(self.id)) as stored:
            if stored is None:
                raise ValueError("Conversation not found")
            if parent_id is not None:
                if parent_id == str(stored.id):
                    raise ValueError("Invalid parent_conversation_id")
                target = await Conversation.get_by_id(parent_id) if is_valid_entity_id(parent_id) else None
                if target is not None and target.parent_conversation_id:
                    parent_id = target.parent_conversation_id
                if await Conversation.get_one({"parent_conversation_id": str(stored.id)}) is not None:
                    raise ValueError("A conversation with children cannot be grouped")
            previous, stored.parent_conversation_id = stored.parent_conversation_id, parent_id
            await stored.validate_stream_inbox_parent(someone_typeid)
            stored.filing = filing or stored.filing or MessageFilingSpec(by="person")
            if previous != parent_id or filing is not None:
                await stored.save(someone_typeid)
        self.parent_conversation_id, self.filing = stored.parent_conversation_id, stored.filing

    def apply_field_updates(self, fields: dict):
        if "parent_conversation_id" in fields:
            self.check_stream_inbox_parent_unchanged(fields["parent_conversation_id"])
        return super().apply_field_updates(fields)

    @classmethod
    async def mirror_from_hub(
        cls, hub_row: dict, someone_typeid: Optional[str] = None, **kwargs: Any
    ) -> Optional["Entity"]:
        """As every type, except the hub's copy of a Remote control conversation on a machine that is
        remote-controlled: that machine writes its own (``core/compute/remote_control_mirror``)."""
        from flow_sdk.core.compute.remote_control_mirror import note_hub_row  # noqa: PLC0415

        if not (hub_row or {}).get("deleted_at") and await note_hub_row(hub_row or {}):
            return None
        return await super().mirror_from_hub(hub_row, someone_typeid, **kwargs)

    async def on_hub_mirror(self, hub_row: dict, *, created: bool, changed: set[str]) -> bool:
        """A conversation that lands here from the hub starts at the hub's clock and in the local
        project its shared entity lives in (the hub carries no local ``project_id``)."""
        if not created:
            return False
        # The hub's newest-message time, as is; its ``updated_date`` (any write) only on a hub without it.
        born_at = hub_row.get("latest_message_at") or hub_row.get("updated_date")
        if born_at is not None:
            self.updated_date = self._as_datetime(born_at)
        project_id = await Conversation.resolve_project_id(self.shared_context_entities)
        if project_id:
            self.project_id = project_id
        return True

    @classmethod
    async def drop_hub_deleted(cls, row_id: str) -> None:
        """The hub deleted the conversation: drop the local row with its messages."""
        from flow_sdk import stream_inbox  # noqa: PLC0415
        from flow_sdk.app.actions.flow_message_action import _hard_delete_local_conversation  # noqa: PLC0415

        existing = await cls.get_one({"id": row_id})
        if existing is not None:
            await _hard_delete_local_conversation(existing)
            stream_inbox.touch("conversation-delete")

    @field_validator("members", mode="before")
    @classmethod
    def _local_roster_shape(cls, value):
        """Every writer — hub list, WS frame, roster read — lands the same roster shape."""
        from flow_sdk.builtin.user import normalize_roster  # noqa: PLC0415

        return normalize_roster(value) if isinstance(value, list) else value

    # True once ``share()`` succeeded — the conversation has a hub-side mirror
    # with the same id, and future replies should route through the bridge.
    # NOTE: Entity base class already defines `remote`, this is a documentation
    # marker that the field is meaningful for Conversations specifically.
    # NOTE: task_id moved into ``shared_context_entities``. Use
    # ``conv.first_context_of_type('task', bucket='shared')`` to read it back.
    _api_visible: ClassVar[bool] = True
    #: The same envelope as its messages (``FlowMessage._icon``): a session is the round bubble.
    _icon: ClassVar[str | None] = "flowpad.message"

    @model_validator(mode="before")
    @classmethod
    def _lift_home_channel(cls, data):
        """A row written before every conversation had a channel carries none — it is
        Flowpad's own chat. Read-side only; the row heals on its next save."""
        if isinstance(data, dict) and not (data.get("channel") or "").strip():
            data = {**data, "channel": HOME_CHANNEL}
        return data

    @computed_field(json_schema_extra={"sharing": str(Sharing.PRIVATE)})
    @property
    def channel_spec(self) -> ChannelSpec:
        """What this conversation's channel is — the traits every surface reads."""
        return channel_spec(self.channel, self.channel_provider)

    async def send(
        self,
        body: str,
        *,
        reply_to=None,
        in_thread=None,
        files=(),
        by=None,
        on_reply=None,
        wait=None,
        follow=False,
        form=None,
        mentions=(),
    ):
        """Continue this conversation on its channel — Flowpad's own chat or a data source's.

        ``by`` (a session, or its id) says a session wrote it: the message is linked to that session, and
        with ``on_reply`` the session is called back with that prompt when someone answers — once, within
        ``wait`` (a ``timedelta``; three days when left out), or with ``follow`` on every answer until then.
        ``form`` (a ``MessageForm``) is answered with one Submit; ``mentions`` are the hub user ids the
        message tags, and the only people whose answer ends the wait. All of these: Flowpad's own chat only.

        ``reply_to`` (one of ``messages()``, or its id) answers that message: it quotes it where the
        channel quotes (WhatsApp, Telegram, Flowpad) and lands in its thread when it has one — on
        Flowpad's chat a reply never opens a thread. ``in_thread`` (a ``MessageThread`` of this
        conversation, its id, or — on Flowpad's chat — a message to root a new thread at) writes
        into that thread without quoting anyone. On a data source channel the send goes to whom the conversation is with —
        whether they wrote last or only we have — and answers the channel's ``SendOutcome``;
        ``files`` are paths or ``MessageFile``s, and one the channel cannot take is refused before
        anything is sent. On Flowpad's own chat it is the app's own send (``add_message``) and
        answers the new ``FlowMessage``."""
        from flow_sdk.schema.data_spec.channel_spec import ChannelTransport  # noqa: PLC0415

        reply_id = str(getattr(reply_to, "id", reply_to) or "") or None
        if self.channel_spec.transport == ChannelTransport.FLOWPAD:
            if files:
                raise ValueError("files on Flowpad's own chat ride add_message's attachments, not send()")
            # A message with no thread yet roots a new one: only writing into a thread threads.
            root = None
            if in_thread is not None and reply_id is None:
                thread = await self.resolve_thread(in_thread)
                root = thread.thread_key if thread else str(getattr(in_thread, "id", in_thread))
            return await self._send_native(
                body,
                reply_to_id=reply_id,
                thread_root_id=root,
                by=by,
                on_reply=on_reply,
                wait=wait,
                follow=follow,
                form=form,
                mentions=mentions,
            )
        if by is not None or on_reply or form is not None or mentions:
            raise ValueError("by / on_reply / form / mentions are for Flowpad's own chat, not a channel send")
        thread = await self._thread_of(in_thread) if in_thread is not None and reply_id is None else None

        from flow_sdk.stream_inbox.outbound import (  # noqa: PLC0415
            outgoing_files,
            quoting,
            resolve_reply_target,
            send_to,
        )

        target = await resolve_reply_target(str(self.id))
        if reply_id is not None:
            target = await quoting(target, reply_id)
        elif thread is not None:
            # Into the thread: address its newest message. A channel whose replies only thread
            # (email, Slack) files it there; a quoting channel's thread is the chat, and
            # quote=False keeps the message unquoted.
            newest = (await self.messages(thread=thread.id))[-1:]
            if newest:
                target = await quoting(target, newest[0])
        return await send_to(
            str(self.id), target, body, files=outgoing_files(target, files), quote=reply_id is not None
        )

    async def close(self, text: str = "") -> str:
        """End this conversation the way its channel does, saying ``text`` first when there is any: a call is hung up,
        a help-desk ticket closed, a chat marked ended until somebody writes again. Flowpad's own chats and a pull
        request refuse (``Unsupported``). Answers a ticket's own status, else ``ended``, or ``ending`` for a call,
        which closes once nobody is talking."""
        from flow_sdk.stream_inbox.conversation_actions import close  # noqa: PLC0415

        return await close(self, text)

    async def add_people(self, people) -> list:
        """Add ``people`` (addresses, or dicts with ``address`` and ``name``) where the channel can
        (``ChannelSpec.people``): email copies them on the next reply; any other refuses with where people
        are added. Answers the new ones."""
        from flow_sdk.stream_inbox.conversation_people import add_people  # noqa: PLC0415

        return await add_people(self, people)

    async def remove_people(self, addresses) -> None:
        """Take ``addresses`` off an email conversation: the next reply no longer copies them."""
        from flow_sdk.stream_inbox.conversation_people import remove_people  # noqa: PLC0415

        await remove_people(self, addresses)

    async def _thread_of(self, ref) -> "MessageThread":
        thread = await self.resolve_thread(ref)
        if thread is None:
            raise ValueError(f"no thread {ref!r} in this conversation")
        return thread

    async def _send_native(
        self,
        body: str,
        *,
        reply_to_id: Optional[str],
        thread_root_id: Optional[str],
        by=None,
        on_reply: Optional[str] = None,
        wait=None,
        follow=False,
        form=None,
        mentions=(),
    ):
        """Flowpad's own chat: the same handler and gate the composer's send reaches
        (``add_message``) — queued as ``pending_send`` without cloud login, refused in Local mode."""
        session_id = str(getattr(by, "id", by) or "") or None
        if on_reply and not session_id:
            raise ValueError("Only a session can wait for a reply: pass by=<the session>.")
        request: dict = {"text": body}
        if reply_to_id:
            request["reply_to_id"] = reply_to_id
        elif thread_root_id:
            request["thread_root_id"] = thread_root_id
        if form is not None:
            from flow_sdk.schema.data_spec.message_form_spec import form_attachment  # noqa: PLC0415

            request["attachment"] = [form_attachment(form)]
        if mentions:
            request["mentions"] = [str(who) for who in mentions]
        sent = await self.send_request(request, session_id=session_id)
        if on_reply:
            from flow_sdk.builtin import reply_callbacks  # noqa: PLC0415

            await reply_callbacks.create(session_id, str(self.id), str(sent.id), on_reply, wait, follow=follow)
        return sent

    async def send_request(self, request: dict, *, session_id: Optional[str] = None) -> "FlowMessage":
        """Send one ``add_message`` body in this Flowpad conversation, through the gate every send passes."""
        from flow_sdk.app.actions.notification_action import handle_add_message  # noqa: PLC0415
        from flow_sdk.app.actions.share_action import add_message_gate  # noqa: PLC0415
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
        from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

        request = {**request, "conversation_id": str(self.id)}
        blocked, pending_send = add_message_gate(request)
        if blocked:
            raise PermissionError(blocked)
        me = await get_or_create_local_user()
        response = await handle_add_message(
            request, str(me.typeid), pending_send=pending_send, origin_process=session_id
        )
        if getattr(response, "status", "") != "SUCCESS":
            raise SendRefused(getattr(response, "message", None) or "send refused", getattr(response, "data", None))
        return await FlowMessage.get_one({"id": response.data["flow_message_id"]})

    @property
    def assets(self) -> "AssetExchange":
        """The assets passing between the people of this conversation: what it needs, who asks, who gives."""
        from flow_sdk.asset_exchange import AssetExchange  # noqa: PLC0415

        return AssetExchange(self)

    async def messages_by_edge(self) -> list:
        """This conversation's messages by its ``is_child`` edges, in EVENT order — the membership and
        order its projection (``message_ids`` / ``message_count`` / ``attachment_count``) is built from."""
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
        from flow_sdk.db.drivers.query import QueryFilter  # noqa: PLC0415

        kids = await self.get_children(
            child_filter=QueryFilter(type=FlowMessage.get_type(), order_by={"created_date": "asc"})
        )
        out = [c.value for c in kids if getattr(c, "value", None) is not None]
        # Conversation order is EVENT time (the DB can only order by the bookkeeping clock): a
        # backfilled year-old message belongs before today's replies. Stable sort over the
        # created_date pre-order keeps ties deterministic; dateless rows sort last.
        _min = datetime.min.replace(tzinfo=UTC)

        def _event_key(m):
            ts = Conversation._as_datetime(m.occurred_at)
            return (ts is None, ts or _min)

        out.sort(key=_event_key)
        return out

    @classmethod
    def recency(cls, messages: list) -> Optional[datetime]:
        """When the newest of ``messages`` was sent (``occurred_at``) — the conversation's ``updated_date``,
        the hub's ``latest_message_at`` — or None. Never a message's ``updated_date``: a read receipt
        re-saves the message on the hub, and nobody sent anything."""
        return max(filter(None, (cls._as_datetime(m.occurred_at) for m in messages)), default=None)

    @staticmethod
    def count_listed_files(messages: list) -> int:
        """How many files these messages list (``Attachment.is_listed_file``) — ``attachment_count``."""
        return sum(1 for m in messages for a in (m.attachment or []) if a.is_listed_file)

    async def attachments(self) -> list:
        """The files across this conversation, newest first — what the StreamInbox paperclip lists: the
        same messages and the same rule ``attachment_count`` is counted from."""
        return [f for m in reversed(await self.messages_by_edge()) for f in m.listed_files()]

    async def messages(self, *, thread=None) -> list:
        """This conversation's messages, oldest first — only one thread's with ``thread`` (a
        ``MessageThread`` or its id, or a message in it)."""
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
        from flow_sdk.builtin.message_thread import MessageThread  # noqa: PLC0415

        match: dict = {}
        if thread is not None:
            resolved = thread if isinstance(thread, MessageThread) else await self.resolve_thread(thread)
            if resolved is None:
                return []
            match["thread_id"] = resolved.id
        rows = await FlowMessage.sent_in(self.id, **match)
        # Event time first (a backfill lands in message time), then arrival.
        return sorted(rows, key=lambda m: str(m.sent_at or m.created_date or ""))

    async def react(self, message, emoji: str) -> list:
        """Put our ``emoji`` on one of this conversation's messages; answers its reactions after. A
        channel that cannot show the emoji refuses (``Rejected``) — it is never swapped for another."""
        from flow_sdk.stream_inbox.reactions import react  # noqa: PLC0415

        return await react(message, emoji)

    async def unreact(self, message, emoji: str = "") -> list:
        """Take back our ``emoji`` from a message — all of ours with ``""``."""
        from flow_sdk.stream_inbox.reactions import unreact  # noqa: PLC0415

        return await unreact(message, emoji)

    @classmethod
    async def in_rooms(cls, naming: str = "address") -> "list[Conversation]":
        """Every conversation held in a room; ``naming`` narrows the scan to rooms whose stored value holds it
        (every room's does hold its ``address`` key)."""
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        rows = await cls.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.LIKE, operands=["room", f"%{naming}%"])))
        return [c for c in rows or [] if c.room is not None]

    @classmethod
    async def in_room(cls, room: ChatRoom) -> "list[Conversation]":
        """The conversations held in ``room`` — the lookup on a room's natural key."""
        return [c for c in await cls.in_rooms(room.address) if c.room.is_same(room.channel, room.address)]

    @classmethod
    async def start_in_room(cls, room: ChatRoom, text: str, *, project_id: Optional[str] = None) -> "Conversation":
        """Open the conversation of a room that has none: post ``text`` there through the room's channel and
        answer the conversation our own copy landed in (the channel's echo joins it), placed in ``project_id``."""
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

        if await cls.in_room(room):
            raise ValueError(f"{room.name or room.address} already has a conversation: write there")
        sources = await DataSource.posting_to_rooms(room.channel)
        if len(sources) > 1:
            listed = await asyncio.gather(*(s.rooms() for s in sources))
            sources = [
                s for s, rooms in zip(sources, listed) if any(r.is_same(room.channel, room.address) for r in rooms)
            ] or sources
        if len(sources) != 1:
            raise ValueError(f"no single {room.channel} source can post in {room.name or room.address}")
        conversation = await sources[0].start(to=room.address, body=text)
        if (
            conversation.room is None
            or not conversation.room.name
            or (project_id and conversation.project_id != project_id)
        ):
            conversation.room = room if room.name else (conversation.room or room)
            conversation.project_id = project_id or conversation.project_id
            await conversation.save()
        return conversation

    @classmethod
    async def start_with_person(
        cls, channel: str, address: str, text: str, *, project_id: Optional[str] = None, source_id: str = "", subject: str = ""
    ) -> "Conversation":
        """Open a conversation with somebody on ``channel``: write ``text`` to ``address`` through the channel's
        sending source (``DataSource.start``, the path a room's first message takes) and answer the conversation it
        landed in, placed in ``project_id``. ``source_id`` names the account to write from; without it a channel with
        several is refused, as ``flow channels send`` refuses it: a message must not go out from an account the
        person did not mean. ``subject`` is an email's."""
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

        rows = await DataSource.get_all({"channel": channel}) or []
        if source_id:
            rows = [s for s in rows if str(s.id) == source_id]
        if not rows:
            raise ValueError(f"no {channel} channel is set up here")
        if len(rows) > 1:
            raise ValueError(f"{channel} has several accounts: write from the one you mean, in its own conversation list")
        source = rows[0]
        if not source.usable:
            raise ValueError(f"the {channel} channel cannot send now: fix it first")
        conversation = await source.start(to=address, body=text, subject=subject)
        if project_id and conversation.project_id != project_id:
            conversation.project_id = project_id
            await conversation.save()
        return conversation

    def adopt_channel(self, channel: str, source_id: str, provider: str = "") -> bool:
        """Name the data source channel this conversation replies through. Returns whether
        anything changed (the caller saves).

        The channel is replaced only while the current one is the HOME channel: a help desk
        ticket is born ``flowpad`` and becomes ``helpdesk`` when its first message is
        projected, but a source channel is never overwritten — a twin source projecting
        into the same thread must not make it flap. The source id is set once, while empty.
        """
        changed = False
        if channel and channel != self.channel and self.channel_spec.home:
            self.channel = channel
            changed = True
        if source_id and not self.channel_source_id:
            self.channel_source_id = source_id
            changed = True
        if provider and not self.channel_provider and (not source_id or self.channel_source_id == source_id):
            self.channel_provider = provider
            changed = True
        return changed

    @classmethod
    async def resolve_project_id(
        cls,
        shared_context_entities: Optional[list] = None,
        *,
        fallback: Optional[str] = None,
    ) -> Optional[str]:
        """Deterministically derive a conversation's owning ``project_id``, ONCE.

        The project follows the SHARED/TARGET entity, never the ambient "active
        project" in the client's context: the first ``shared_context_entities``
        ref whose target entity carries a ``project_id`` wins, via the shared
        ``Entity.project_id_of`` primitive (the same one Tab project derivation
        uses). This is the single resolver every conversation init point (local
        create, share, hub receive) calls so the assignment is identical and
        computed exactly once at init.

        Falls back to ``fallback`` (an explicit request/scope ``project_id``)
        when no shared entity resolves, and to ``None`` for a pure entity-less
        cross-user chat — which is left project-less by design (the receiver
        maps a project only in that one case).

        Resolves against DB ROWS only — deliberately NOT through
        ``Entity.project_id_of``, whose ``get_by_id`` lets a type recover itself
        from disk (``ClaudeSession`` does). Binding a conversation to a project
        is DURABLE INSTALL CONSENT (docs/collab/messages-and-attachments.md §6):
        a bound conversation auto-installs every later arrival with no review,
        so it must never be decided from a filesystem scan.

        Concretely: a receiver materializes the conversation BEFORE the bundle
        unpacks, so a shared session has no row yet. Going through the recovering
        lookup, the id-keyed disk scan found the SENDER's transcript (two
        instances sharing one home dir), derived the receiver's own project from
        its ``cwd``, and bound the conversation — swallowing both the
        pick-a-project step and the review dialog. Unresolvable now means
        unbound, which is the correct answer: the receiver chooses.
        """
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        for ref in shared_context_entities or []:
            tid = _coerce_context_typeid(ref)
            if tid is None or not tid.id:
                continue
            model = SchemaRegistry.get_entity_cls(tid.type)
            if model is None:
                continue
            try:
                target = await model.get_one({"id": tid.id})
                proj = await target.effective_project_id() if target is not None else None
            except Exception:
                logging.debug("resolve_project_id: failed for %s", tid, exc_info=True)
                continue
            if proj:
                return proj
        return fallback

    def _adopt_hub_created(self, created: dict) -> None:
        self._create_answer = created
        owner = created.get("initiated_by")
        if owner:
            self.initiated_by = owner

    async def share(
        self,
        recipients: Optional[List[str]] = None,
        recipient_user_ids: Optional[List[str]] = None,
        *,
        principals: Optional[List[str]] = None,
        notify_by_email: bool = True,
        deliver_messages: bool = True,
        invitation: Optional[dict] = None,
    ) -> "Conversation":
        """Push to hub + admit people via the standard hub pattern.

        With no one to admit: equivalent to ``Entity.share()`` — POSTs to
        ``/graph/conversation`` so the hub-side row exists; the caller then
        has ``owner`` role.

        Two ways to admit someone, because the address book knows people two
        ways. A contact learned from a conversation roster carries a hub
        ``user_id`` and NO email (the hub never discloses other people's
        addresses — see ``_learn_address_book``), so an email-only admit path
        makes exactly those contacts unreachable even though the picker offers
        them.

        Both are the SAME invitation — one ``MembershipRequest`` per person via
        the canonical ``POST /graph/conversation/<id>/members``, targeting this
        Conversation with role ``member``; the recipient discovers it via
        ``GET /graph/invitation/pending``, accepts via
        ``GET /graph/members/accept``, and then
        ``POST /graph/conversation/<id>/join`` themselves (wired in
        ``flow_message_action.handle_invitation_accept``). Only the ADDRESS
        differs:

        ``recipients`` (email strings) — for anyone, including someone with no
        account yet: the hub provisions a shadow user for them.

        ``recipient_user_ids`` (hub user ids, or ``"user-<id>"`` typeid strings)
        — for someone the hub already knows, addressed the only way we can
        address them. The hub resolves the id to their address server-side. Use
        it for a contact whose email we do not have and cannot get.

        ``principals`` (group typeids, e.g. ``"team-<id>"``) — a group admitted
        as ONE grant, so its current and future members all read it.

        ``notify_by_email=False`` admits without the hub's invitation email —
        for a share whose recipient another invitation already emails (a
        project invite carries its own).

        ``invitation`` carries the rest of a caller's ``MembershipRequest`` onto every
        invitation unchanged (``role``, ``message``, ``expiration_at``, ``callback_override``,
        an ownership transfer's fields, extra ``invitation_targets``): ``role`` becomes the
        conversation target's role, extra targets are added after it, and anything else is sent
        as given — the caller's ``callback_override`` wins over the first-message landing.

        The person lists may be passed together; each person should appear in only
        one (the hub refuses a request naming both). Persisting ``remote=True``
        to the local DB is the caller's responsibility
        (``share_action.share_entity`` does the local row UPDATE immediately
        after ``share()`` returns).
        """
        from flow_sdk.cli.auth.credentials import load_credentials  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        created_here = getattr(self, "remote", False) is not True
        if not recipients and not recipient_user_ids and not principals:
            if created_here:
                await super().share()  # a row already on the hub needs no second create (or file upload)
            # Link each shared-context doc to this conversation locally (the hub
            # doesn't host doc types). This makes the doc effective-remote so a
            # comment on it auto-shares under the conversation (the hub parent).
            await self._link_context_to_conversation()
            return self
        creds = load_credentials()
        if not creds or not creds.api_key:
            raise RuntimeError("Cloud login required")

        # Post-accept landing: point at the conversation's first FlowMessage
        # on the hub. Falls back to None (hub default = entity URL) when the
        # conversation has no messages yet.
        callback_override = self._first_message_landing_path()

        # Push hub-shareable assets to the hub and carry their reader grants
        # on the same invitation as the conversation member grant.
        asset_targets = await self._share_hostable_assets()

        def _membership_body(**identity) -> dict:
            """One ``MembershipRequest`` for this conversation. ``identity``
            is the single key addressing the invitee — ``recipient_email``
            or ``recipient_user_id`` — so both forms carry the identical
            targets (conversation + any shared assets) and cannot drift
            apart."""
            extra = dict(invitation or {})
            extra_targets = [t for t in (extra.pop("invitation_targets", None) or []) if isinstance(t, dict)]
            own = f"conversation-{self.id}"
            roles = next((t["roles"] for t in extra_targets if t.get("typeid") == own and "roles" in t), None)
            roles = roles if roles is not None else extra.pop("roles", ["reader", "runner"])
            body: dict = {
                **identity,
                "invitation_targets": [
                    {"typeid": own, "roles": roles},
                    *asset_targets,
                    *(t for t in extra_targets if t.get("typeid") != own),
                ],
            }
            if callback_override:
                body["callback_override"] = callback_override
            if not notify_by_email:
                body["notify_by_email"] = False
            body.update(extra)  # message, expiration_at, transfer fields, a caller's callback_override
            return body

        # One invitation per person/group.
        bodies: list[dict] = []
        for email in recipients or []:
            if isinstance(email, str) and (email := normalize_email(email)):
                bodies.append(_membership_body(recipient_email=email))
        for value in recipient_user_ids or []:
            user_id = recipient_user_id(value)
            if user_id:
                bodies.append(_membership_body(recipient_user_id=user_id))
        for principal in principals or []:
            if principal:
                bodies.append(_membership_body(principal=principal))

        if created_here and await self._create_with_members(bodies, deliver_messages=deliver_messages):
            return self

        # Join IMMEDIATELY after create. The hub stamps ``initiated_by`` on
        # this call; until then even the creator cannot owner-delete the
        # row. Local context linking, pending-message delivery, and asset
        # sharing can all block or fail, so none may sit in this ownership
        # gap and leave an undeletable conversation behind.
        # A hub whose create stamps the owner (``on_api_created``) says so in its answer;
        # an older hub does not, and still needs the join.
        # A local conversation has no ``initiated_by`` until this create's answer sets it.
        if not (created_here and self.initiated_by):
            await HubProxy.call("POST", self.type, self.id, "join", payload={}, strict=True)

        await self._link_context_to_conversation()

        # Deliver any messages composed while this conversation was still
        # local. Flush them through the same send pipeline a normal reply
        # uses, BEFORE inviting, so the invitation's callback_override and
        # the recipient's first fetch resolve.
        # (``deliver_messages=False`` when ``deliver`` itself is opening this conversation.)
        if deliver_messages:
            await self.deliver(bodies=False)
            self.kick_delivery()

        # They are independent of each other, so they go out together; every one is
        # awaited and the first refusal is raised.
        results = await asyncio.gather(
            *(HubProxy.call("POST", self.type, self.id, "members", payload=b, strict=True) for b in bodies),
            return_exceptions=True,
        )
        failure = next((r for r in results if isinstance(r, BaseException)), None)
        if failure is not None:
            raise failure
        return self

    async def _create_with_members(self, bodies: list[dict], *, deliver_messages: bool) -> bool:
        """Create this conversation on the hub with its invitations and its first owed message in
        ONE request (hub ``conversation_create_with_members``) — instead of create, add_message and
        one ``members`` call per person. False when the hub's answer shows it does not take them
        (an older hub drops the unknown keys and creates the row alone): the row exists either way,
        so the caller sends the rest the old way without creating it again. An invitation the hub refuses
        raises ``HubError``; one refused by its permission check fails the whole create.
        """
        from flow_sdk.app.actions.notification_action import message_header_kwargs  # noqa: PLC0415
        from flow_sdk.builtin.flow_message import BodyStatus  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        owed = await self._owed_messages() if deliver_messages else []
        first = owed[0] if owed else None
        extras: dict = {"members": bodies}
        if first is not None:
            if first.has_body() and first.body_status not in (BodyStatus.UPLOADING, BodyStatus.FAILED):
                first.body_status = BodyStatus.UPLOADING  # the upload ``deliver`` sends next
            extras["first_message"] = self.add_message_body(first.text, **message_header_kwargs(first))
        await super().share(with_create=extras)
        answer = self._create_answer
        if "invitations" not in answer:
            return False
        if first is not None:
            stored = answer.get("first_message") or {}
            if stored.get("body_status") == BodyStatus.NA.value:
                first.body_status = BodyStatus.NA
            await first.mark_sent()
        await self._link_context_to_conversation()
        if deliver_messages:
            await self.deliver(bodies=False)  # anything owed after the first, in order
            self.kick_delivery()
        # A refused invitation does not fail the create: the hub marks it in the answer, and it is
        # raised here, after the conversation's own steps, like a refused ``members`` call.
        refused = next((i for i in answer["invitations"] if i["status"] == CreateInviteStatus.FAILED), None)
        if refused is not None:
            raise HubError(refused.get("status_code", 0), refused["message"])
        return True

    async def _link_context_to_conversation(self, refs=None, someone_typeid: str | None = None) -> None:
        """Set ``parent_type_id`` = this conversation on each local shared-context
        entity (e.g. the shared markdown).

        The hub does NOT host doc types like ``markdown``, so the doc itself is
        never pushed to the hub. Instead we make the conversation its parent
        locally: the conversation IS remote, so the doc's ``effective_remote``
        is True, and a child create under the doc (a comment) auto-shares under
        the conversation (the nearest hub-known ancestor). Best-effort.

        ``refs`` (TypeId/str/dict, or a list thereof) targets a specific subset —
        used by the existing-conversation share path (``handle_add_message``) to
        link only the items just shared. When omitted, links the full
        ``shared_context_entities`` set (the new-conversation path from
        ``share()``)."""
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        conv_typeid_str = str(self.typeid)
        targets = refs if refs is not None else (self.shared_context_entities or [])
        if not isinstance(targets, (list, tuple)):
            targets = [targets]
        for ref in targets:
            try:
                tid = _coerce_context_typeid(ref)
                if tid is None:
                    continue
                if tid.type in MEMBERSHIP_CONTAINER_TYPES:
                    # An org / team / project is a hub-owned root, never a
                    # conversation's child — linking it would re-parent the
                    # shared container under the message it rode in.
                    continue
                cls = SchemaRegistry.get_entity_cls(tid.type)
                if cls is None or not tid.id or "parent_type_id" not in cls.model_fields:
                    continue
                ent = await cls.get_one({"id": tid.id})
                if ent is None or getattr(ent, "parent_type_id", None) == conv_typeid_str:
                    continue
                ent.parent_type_id = conv_typeid_str
                try:
                    # ``created_by`` is a bare user uuid, NOT a someone_typeid —
                    # save() parses its owner as a TypeId, so passing it failed
                    # every link save. Use the caller's someone_typeid (the
                    # add_message path) or fall back to an ownerless save.
                    await ent.save(someone_typeid or None)
                except Exception as e:  # noqa: BLE001
                    logging.warning("[conv.share] link context %s failed (non-fatal): %s", tid, e)
            except Exception as e:  # noqa: BLE001
                logging.warning("[conv.share] link context entity %r failed (non-fatal): %s", ref, e)

    async def _share_hostable_assets(self) -> list[dict]:
        """Ensure each hub-shareable shared-context asset has a hub node and
        return one ``reader`` ``invitation_target`` per asset.

        For every entry in ``shared_context_entities`` whose type the hub hosts
        (``_HUB_SHAREABLE_ASSET_TYPES`` — skill/agent), push it to the hub via
        ``Entity.share()`` when it isn't already remote. The hub mints
        ``sharer ─[ROLE owner]→ asset`` automatically on create, so the asset
        becomes a first-class, owned node. The returned targets are appended to
        each recipient's ``MembershipRequest`` so accept grants a direct
        ``reader`` edge on the asset — durable, independent of the conversation.

        Doc types the hub doesn't host (markdown …) are skipped: they keep
        riding the message bundle as before. Best-effort per asset; a failed
        push is logged and that asset simply isn't granted (no membership
        breakage)."""
        from flow_sdk.core.urls.service_urls import hub_wire_type  # noqa: PLC0415
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        targets: list[dict] = []
        for ref in self.shared_context_entities or []:
            tid = _coerce_context_typeid(ref)
            if tid is None or tid.type not in _HUB_SHAREABLE_ASSET_TYPES or not tid.id:
                continue
            try:
                cls = SchemaRegistry.get_entity_cls(tid.type)
                if cls is None:
                    continue
                ent = await cls.get_one({"id": tid.id})
                if ent is None:
                    continue
                if not getattr(ent, "remote", False):
                    await ent.share()  # hub create → owner edge auto-minted
                    # Persist remote=True locally so a re-share skips the push.
                    try:
                        await ent.save(None)
                    except Exception as e:  # noqa: BLE001
                        logging.warning("[conv.share] persist remote %s failed (non-fatal): %s", tid, e)
                # The hub resolves this typeid against its OWN registry, so it
                # needs the wire spelling (subagent → agent until the hub
                # renames) — same map as build_hub_url.
                wire = TypeId(type=hub_wire_type(tid.type), id=tid.id)
                targets.append({"typeid": str(wire), "roles": ["reader"]})
            except Exception as e:  # noqa: BLE001
                logging.warning("[conv.share] host asset %s failed (non-fatal): %s", tid, e)
        return targets

    async def project_owner(self) -> Optional[Entity]:
        """Its task that has a project, else the conversation it is grouped under."""
        from flow_sdk.builtin.task import Task  # noqa: PLC0415

        tasks = await Task.of_conversation(str(self.id))
        filed = next((task for task in tasks if task.project_id), None)
        return filed or await Entity.load_by_type(self.type, self.parent_conversation_id)

    async def authored_here(self) -> bool:
        """Whether this conversation holds something written here: an ask captured for the hub
        (``origin_project_id``), or a message this machine wrote (``FlowMessage.written_here``).

        Not ``created_by``: rows saved off a request are stamped ``system`` or nothing, so it
        cannot tell a conversation started here from a hub mirror."""
        from flow_sdk.builtin.flow_message import DeliveryStatus, FlowMessage  # noqa: PLC0415

        if self.origin_project_id:
            return True
        from flow_sdk.db.drivers.query import QueryFilter  # noqa: PLC0415

        for mine in ({"outbound": True}, {"delivery_status": DeliveryStatus.PENDING_SEND.value}):
            # Any one is enough -- a conversation I wrote in usually holds several of mine.
            if await FlowMessage.get_all(QueryFilter(match={"conversation_id": str(self.id), **mine}, limit=1)):
                return True
        return False

    async def heal_if_fake_remote(self, why: str) -> bool:
        """The hub holds no row at this id this account can reach. A conversation written here
        then carries a wrong ``remote`` (a share that once took a 409 on someone else's row), which
        made every sync 403 and the list prune delete the person's own conversation: keep it as a
        local conversation instead. True when it did; a hub mirror is left to the caller."""
        if not (self.remote and await self.authored_here()):
            return False
        self.remote = False
        await self.save()
        logging.warning("[conversation] %s: %s — kept as local", (self.id or "?")[:8], why)
        return True

    @property
    def hub_bound(self) -> bool:
        """Whether this conversation's messages are meant for the hub (so the outbox delivers them)."""
        return bool(self.remote or self.awaits_hub)

    async def deliver(self, *, bodies: bool = True, force: bool = False, **upload_options) -> None:
        """Hand the hub every message of mine this conversation still owes it — in order.

        THE delivery path: a fresh send, a resend the person asked for, and every hub-session
        transition (startup, login, reconnect, the hub answering again) all come through here,
        so there is one way a message reaches the hub. What is owed is ``FlowMessage.owes_delivery``
        — never "not remote", which a slow-path send never set and a peer's row does not have.

        Headers go in conversation order (the on-disk pointer index), one at a time, and stop at
        the first that fails: a later message must not land before an earlier one. Each attempt
        records its outcome on the message (SENT, or ``delivery_failure``). Bodies follow, each
        under its own lock (``FlowMessage._upload_body_inflight``), so a large upload never holds
        this conversation's headers back.

        A message the hub REFUSED waits for the person (``force``, the Retry): asking again
        unchanged is the same no.
        """
        from flow_sdk.app.actions.notification_action import (  # noqa: PLC0415
            _send_conversation_message_header,
            _upload_body_and_finalize,
        )
        from flow_sdk.builtin.flow_message import BodyStatus, DeliveryStatus, delivery_rank  # noqa: PLC0415
        from flow_sdk.cli.app_config import graph_principal  # noqa: PLC0415

        def same_sender(sender_id):
            # A desk operator can reply to a graph's ticket. Bind each pending message
            # to its writer, and the initial open to its requester.
            graph = graph_principal()
            if graph or (sender_id or "").startswith("context_graph-"):
                return bool(graph and sender_id == graph["typeid"])
            return True

        owed_bodies = []
        async with keyed_loop_lock(_DELIVERY_LOCKS, self.id):
            if self.awaits_hub and not same_sender(self.initiated_by):
                return
            if not await self._stage_zero(force=force):
                return
            for fm in await self._owed_messages(force=force):
                if not same_sender(fm.sender_id):
                    return
                if delivery_rank(fm.delivery_status) < delivery_rank(DeliveryStatus.SENT):
                    # Announce a body bundle so the hub expects the upload that follows.
                    if fm.has_body() and fm.body_status not in (BodyStatus.UPLOADING, BodyStatus.FAILED):
                        fm.body_status = BodyStatus.UPLOADING
                    failure = await _send_conversation_message_header(self, fm)
                    if failure is not None:
                        await fm.record_delivery_failure(failure)
                        break
                    await fm.mark_sent()
                if fm.has_body() and fm.body_status in (BodyStatus.UPLOADING, BodyStatus.FAILED):
                    owed_bodies.append(fm)
        if bodies:
            for fm in owed_bodies:
                if not same_sender(fm.sender_id):
                    return
                await _upload_body_and_finalize(fm, **upload_options)

    async def open_on_hub_only(self) -> None:
        """Stage 0 alone — create the conversation on the hub without sending any message (a person
        ask shared before its request message is ready). Under the delivery lock, so it never races
        ``deliver()``; a failure lands on the opening message and the next delivery tries again."""
        async with keyed_loop_lock(_DELIVERY_LOCKS, self.id):
            await self._stage_zero(force=False)

    async def _stage_zero(self, *, force: bool) -> bool:
        """Open on the hub when still owed; False when that failed. Call under the delivery lock."""
        if self.awaits_hub and not self.remote:
            # A reconnect flush can load this row before the original POST
            # finishes, then wait for its delivery lock. The opening may now
            # be confirmed even though its attachment still needs uploading.
            current = await Conversation.get_one({"id": self.id})
            if current and current.remote and not current.awaits_hub:
                self.remote = True
                self.awaits_hub = False
                return True
        if self.awaits_hub and self.remote:
            # Already on the hub: stage 0 is done. A copy saved from before it finished (the hub mirror's
            # read-modify-write) can bring the flag back; opening again would re-share with people who
            # already joined ("User has already accepted") and hold every later message back.
            self.awaits_hub = False
            await self.save()
            return True
        return not self.awaits_hub or await self._open_on_hub(force=force)

    async def _open_on_hub(self, *, force: bool) -> bool:
        """Stage 0: a conversation captured here for the hub (an ask for help) is created there
        first. False when it could not be — the reason is on its opening message."""
        from flow_sdk.app.actions.ask_for_help_action import open_on_hub  # noqa: PLC0415

        owed = await self._owed_messages(force=force)
        if not owed:
            return False
        failure = await open_on_hub(self, owed[0])
        if failure is not None:
            await owed[0].record_delivery_failure(failure)
            return False
        return True

    def kick_delivery(self, **upload_options) -> None:
        """``deliver()`` off the caller's path. Losing this task loses nothing: what is owed is on
        the rows, and the next transition delivers it."""
        asyncio.create_task(self.deliver(**upload_options))

    async def _owed_messages(self, *, force: bool = False) -> list:
        """My messages here the hub does not fully have, in conversation order — less the ones it
        refused, unless the person asked again (``force``)."""
        from flow_sdk.builtin.flow_message import (  # noqa: PLC0415
            BodyStatus,
            DeliveryStatus,
            FlowMessage,
            delivery_rank,
        )
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415
        from flow_sdk.fs_store.operations.conversation import (  # noqa: PLC0415
            default_jsonl_path,
            from_jsonl,
            message_pointers,
        )
        from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415

        # One query for the rows that can still be owed, not one read per message: a lookup per
        # pointer made every send cost a read of the whole thread (900 messages: ~2s a send).
        unsent = [s.value for s in DeliveryStatus if delivery_rank(s.value) < delivery_rank(DeliveryStatus.SENT)]
        candidates = await FlowMessage.get_all(
            QueryFilter(
                type=EntityType.FLOW_MESSAGE.value,
                match=ExpressionNode(
                    op=QueryOp.AND,
                    operands=[
                        ExpressionNode(op=QueryOp.EQ, operands=["conversation_id", self.id]),
                        ExpressionNode(
                            op=QueryOp.OR,
                            operands=[
                                ExpressionNode(op=QueryOp.IN, operands=["delivery_status", unsent]),
                                ExpressionNode(op=QueryOp.IS_NULL, operands=["delivery_status"]),
                                ExpressionNode(
                                    op=QueryOp.IN,
                                    operands=["body_status", [BodyStatus.UPLOADING.value, BodyStatus.FAILED.value]],
                                ),
                            ],
                        ),
                    ],
                ),
            )
        )
        by_id = {fm.id: fm for fm in candidates}
        if not by_id:
            return []
        rec = from_jsonl(default_jsonl_path(self.id), parent_id="", record_id=self.id, parent_type=RecordType.PROJECT)
        owed = []
        for ptr in message_pointers(rec):
            fm = by_id.get(ptr.id)
            if fm is None or not fm.owes_delivery:
                continue
            refused = fm.delivery_failure is not None and not fm.delivery_failure.kind.stays_owed
            if refused and not force:
                continue
            owed.append(fm)
        return owed

    async def discard_invite_conversation(self, client) -> None:
        """Delete an invite conversation whose share failed — the hub row (the
        sharer owns it once joined) and the local row — so a refused invite leaves
        no empty conversation behind. Best-effort on each side."""
        try:
            response = await client.request("DELETE", build_hub_url(self))
            if response.status_code >= 400:
                logging.warning("[invite] hub delete of conversation %s answered %s", self.id, response.status_code)
        except Exception as e:  # noqa: BLE001
            logging.warning("[invite] hub delete of conversation %s failed: %s", self.id, e)
        try:
            await self.delete()
        except Exception as e:  # noqa: BLE001
            logging.warning("[invite] local delete of conversation %s failed: %s", self.id, e)

    async def ensure_message_edges(self) -> dict:
        """Backfill parent→message ``is_child`` edges from what we already know.

        Membership used to live only in the on-disk pointer index and the
        ``conversation_id`` field; edges are new, so every conversation that
        predates them has none. Anything deriving membership from edges must
        call this first or it reads an empty set and blanks the projection.

        Candidates are the union of BOTH legacy sources — jsonl pointers and
        rows carrying ``conversation_id`` — so a message whose pointer was lost
        (DB rebuild, interrupted write) is recovered rather than dropped.
        Strictly additive and idempotent: ``attach_child`` dedups, so a
        converged conversation does zero writes. Silent by design — the caller
        announces once afterwards rather than once per backfilled message.

        Returns counts for logging: ``{candidates, added, missing}``.
        """
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
        from flow_sdk.fs_store.operations.conversation import (  # noqa: PLC0415
            default_jsonl_path,
            from_jsonl,
            message_pointers,
        )
        from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415

        candidate_ids: set[str] = set()
        try:
            rec = from_jsonl(
                default_jsonl_path(self.id),
                parent_id="",
                record_id=self.id,
                parent_type=RecordType.PROJECT,
            )
            candidate_ids.update(p.id for p in message_pointers(rec))
        except Exception:  # noqa: BLE001
            pass
        try:
            for fm in await FlowMessage.sent_in(self.id):  # a draft has no edge until it is sent
                if fm.id:
                    candidate_ids.add(fm.id)
        except Exception:  # noqa: BLE001
            pass

        added = 0
        missing = 0
        for fm_id in candidate_ids:
            fm = await FlowMessage.get_one({"id": fm_id})
            if fm is None:
                missing += 1
                continue
            if await self._has_child_edge(fm):
                continue
            if fm.parent_type_id != str(self.typeid):
                fm.parent_type_id = str(self.typeid)
                await fm.save(None, notify=False)
            await self.attach_child(fm, notify=False)
            added += 1

        if added or missing:
            logging.info(
                "[conv-edges] %s: backfilled %d edge(s) from %d candidate(s); %d unresolvable",
                (self.id or "?")[:8],
                added,
                len(candidate_ids),
                missing,
            )
        return {"candidates": len(candidate_ids), "added": added, "missing": missing}

    def message_refs(self) -> "list[MessageRef]":
        """This conversation's messages in order (oldest-first), as lightweight
        references parsed from the ``message_ids`` projection.

        The ONE reader of the projection's JSON shape — the landing path, the
        stream inbox unread count, and any future consumer resolve messages through
        here. Skips non-FlowMessage/corrupt entries; empty list when the
        projection is missing or unparseable.

        (Distinct from ``fs_store.operations.conversation.message_pointers(rec)``,
        which reads the on-disk jsonl source of truth into SDK ``Pointer``s; this
        reads the entity's already-projected ``message_ids`` field.)
        """
        if not self.message_ids:
            return []
        try:
            import json  # noqa: PLC0415

            entries = json.loads(self.message_ids)
        except (json.JSONDecodeError, TypeError):
            return []
        if not isinstance(entries, list):
            return []
        refs: list[MessageRef] = []
        for entry in entries:
            typeid = str(entry.get("typeid") or "") if isinstance(entry, dict) else ""
            ptype, pid = parse_target(typeid)
            pid = (pid or "").lstrip("@")
            if ptype != "flow_message" or not pid:
                continue
            ts_raw = entry.get("ts")
            try:
                landed_at = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00")) if ts_raw else None
            except ValueError:
                landed_at = None
            refs.append(MessageRef(pid, landed_at))
        return refs

    def latest_message_ref(self) -> "Optional[MessageRef]":
        """The NEWEST message, by timestamp — not the last one appended.

        ``message_ids`` is append-ordered, and appends are arrival-ordered.
        That is the same thing only while messages arrive in the order they
        were sent, which stops being true the moment anything backfills: an
        ingested mailbox hands its history back newest-first, so the LAST
        pointer is the OLDEST mail. Reading ``refs[-1]`` there silently
        corrupts the unread count, the stream inbox preview line and the archive
        auto-revive comparison at once.

        Refs whose timestamp is missing/unparseable sort oldest, so they can
        never win — a corrupt entry must not become "latest".
        """
        refs = self.message_refs()
        if not refs:
            return None
        return max(refs, key=_ref_sort_key)

    def message_refs_newest_first(self) -> "list[MessageRef]":
        """``message_refs`` newest-first, by the same timestamp order ``latest_message_ref`` uses."""
        return sorted(self.message_refs(), key=_ref_sort_key, reverse=True)

    @classmethod
    @asynccontextmanager
    async def held(cls, conversation_id: str) -> "AsyncIterator[Optional[Conversation]]":
        """The stored row, with every other save of it waiting until the block ends: change it and ``save`` it here.

        A save writes the whole row, so a change made on a copy read earlier takes back what was written since:
        two messages of one thread placed at once each added their sender, and the later save dropped the other's.
        """
        from flow_sdk.fs_store.fs_record import record_sync_guard  # noqa: PLC0415

        async with record_sync_guard(cls.get_type(), conversation_id):
            yield await cls.get_one({"id": conversation_id})

    async def set_archived(self, at: Optional[datetime], owner: Optional[TypeId | str] = None) -> None:
        """Archive as of ``at``, or bring back (None): the one writer of ``archived_at``."""
        async with type(self).held(str(self.id)) as stored:
            if stored is not None:
                stored._set_projection("archived_at", at, _PROJECTION_SENTINEL)
                await stored.save(owner)
        with self._projection_write():
            self.archived_at = at

    @property
    def app(self) -> Optional[TypeId]:
        """The web app THIS computer shows the conversation through (``set_app``), or None. Read from the private
        side alone: an app somebody shared into the conversation is only a thing in it."""
        data = self.private_context_entity_data or {}
        return next(
            (t for t in self.context_of_type("micro_app", bucket="private") if (data.get(str(t)) or {}).get("role") == APP_ROLE["role"]),
            None,
        )

    def app_page(self, app: str) -> Path:
        """The place of ``app`` in this conversation, as ``FlowMessage.app_page`` is a message's: what it keeps lies beside
        it. No page is ever written there; a conversation's app is run from its own file."""
        from flow_sdk.core.webapp.nano import APP_FILE  # noqa: PLC0415
        from flow_sdk.fs_store.record_paths import data_dir_for  # noqa: PLC0415

        return data_dir_for(self.get_type(), self.id) / "apps" / app / APP_FILE

    async def set_app(self, app: "Entity | TypeId | str | None", owner: Optional[TypeId | str] = None) -> None:
        """Show this conversation through ``app``, a web app whose page is a conversation app
        (``ts_sdk/src/apps/conversation-app.ts``), on this computer only; None shows it plainly. A kind or a channel
        that comes with an app of its own keeps it."""
        chosen = None if app is None else TypeId(str(getattr(app, "typeid", app)))
        if chosen is not None and chosen.type != "micro_app":
            raise ValueError(f"a conversation is shown through a web app, not a {chosen.type}")
        async with type(self).held(str(self.id)) as stored:
            for row in filter(None, (stored, self)):
                if row.app is not None:
                    row.remove_private_context_entities(row.app)
                if chosen is not None:
                    row.add_private_context_entities(chosen, data=APP_ROLE)
            if stored is not None:
                await stored.save(owner)

    def is_archived(self) -> bool:
        """Conversation-level archive with auto-revive (see ``archived_at``):
        True while the stamp is set and no message NEWER than it has landed.
        Same comparison as the FE row facets (`conversation-category.ts`
        ``isArchived``) — a missing/unparseable latest timestamp does NOT
        revive."""
        if self.archived_at is None:
            return False
        latest = self.latest_message_ref()
        latest_ts = latest.landed_at if latest else None
        if latest_ts is None:
            return True
        archived_at = self.archived_at
        if latest_ts.tzinfo is None or archived_at.tzinfo is None:
            latest_ts = latest_ts.replace(tzinfo=None)
            archived_at = archived_at.replace(tzinfo=None)
        return latest_ts <= archived_at

    def is_listed(self) -> bool:
        """Whether the stream inbox lists it among the live rows: not archived, and not only blocked contacts'."""
        return not self.is_archived() and not self.blocked

    def _first_message_landing_path(self) -> Optional[str]:
        """Return ``/flow_message/<id>`` for the earliest FM in this conv, or None."""
        refs = self.message_refs()
        return f"/flow_message/{refs[0].id}" if refs else None

    async def summary(self) -> str:
        """Plain-text summary of this conversation: a header (title,
        participants+roles, message count) followed by one line per message
        (``FlowMessage.summary()``), oldest-first.

        Cheap: the ordered ``message_refs`` projection plus one bulk load.
        No LLM, no hub calls.
        """
        participants = ", ".join(member_label(p) for p in (self.members or [])) or "(none)"
        lines = [
            f"Conversation: {self.title or '(untitled)'}",
            f"Participants: {participants}",
            f"Messages: {self.message_count}",
            "",
        ]
        lines.extend(fm.summary() for fm in await self._messages_oldest_first())
        return "\n".join(lines)

    async def _messages_oldest_first(
        self, *, last: Optional[int] = None, since: Optional[datetime] = None
    ) -> list["FlowMessage"]:
        """This conversation's messages oldest-first, in the order the UI shows
        them: ``message_refs`` sorted by event time (``_ref_sort_key``).
        ``since`` / ``last`` narrow the REFS, so only the messages kept are
        loaded, in one query."""
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        # The row's projection, not this object's: a send since this object was loaded re-projected it.
        current = await Conversation.get_one({"id": str(self.id)}) if self.id else None
        refs = sorted((current or self).message_refs(), key=_ref_sort_key)
        if since is not None:
            refs = [r for r in refs if _ref_sort_key(r) >= (1, since.timestamp())]
        if last is not None:
            refs = refs[-last:] if last > 0 else []
        ids = [r.id for r in refs]
        if not ids:
            return []
        rows = await FlowMessage.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["id", ids])))
        by_id = {fm.id: fm for fm in rows}
        return [by_id[pid] for pid in ids if pid in by_id]

    async def threads(self) -> list["MessageThread"]:
        """This conversation's threads (channel and native), oldest first."""
        from flow_sdk.builtin.message_thread import MessageThread  # noqa: PLC0415

        rows = await MessageThread.get_all({"match": {"conversation_id": self.id}})
        return sorted(rows, key=lambda t: str(t.created_date or ""))

    async def resolve_thread(self, ref) -> Optional["MessageThread"]:
        """The thread ``ref`` names in this conversation: a thread (or its id), or a message in
        it (its root, for a native thread). None when neither."""
        from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
        from flow_sdk.builtin.message_thread import MessageThread  # noqa: PLC0415

        ref = str(getattr(ref, "id", ref) or "").strip()
        if not ref:
            return None
        thread = await MessageThread.get_one({"id": ref, "conversation_id": str(self.id)})
        if thread is not None:
            return thread
        fm = await FlowMessage.get_one({"id": ref})
        if fm is None or fm.conversation_id != self.id or not fm.thread_id:
            return None
        return await MessageThread.get_one({"id": fm.thread_id})

    async def resolve_thread_id(self, ref: str) -> Optional[str]:
        """The id of the thread ``ref`` names in this conversation (``resolve_thread``)."""
        thread = await self.resolve_thread(ref)
        return thread.id if thread else None

    async def transcript(
        self,
        *,
        self_ids: frozenset[str] | set[str] = frozenset(),
        last: Optional[int] = None,
        since: Optional[datetime] = None,
        thread_id: Optional[str] = None,
    ) -> dict:
        """The unabridged read of this conversation for an agent: header, its threads, and
        ``FlowMessage.read_entry`` per message (with its thread's title), oldest-first.
        ``thread_id`` keeps one thread; ``since`` keeps messages at/after that instant;
        ``last`` then keeps the newest N. Local reads only — the same residence ``summary`` reads."""
        if thread_id:
            msgs = await self.messages(thread=thread_id)
            if since is not None:
                msgs = [m for m in msgs if (m.sent_at or m.created_date) and (m.sent_at or m.created_date) >= since]
            if last is not None:
                msgs = msgs[-last:] if last > 0 else []
        else:
            msgs = await self._messages_oldest_first(last=last, since=since)
        threads = await self.threads()
        titles = {t.id: t.title or "" for t in threads}
        entries = []
        for m in msgs:
            entry = m.read_entry(self_ids)
            if m.thread_id:
                entry["thread_title"] = titles.get(m.thread_id, "")
            entries.append(entry)
        return {
            "id": self.id,
            "title": self.title or "",
            "members": [member_label(p) for p in (self.members or [])],
            "message_count": self.message_count,
            "threads": [
                {"id": t.id, "title": t.title or "", "channel": t.channel, "message_count": t.message_count}
                for t in threads
            ],
            "thread_id": thread_id,
            "messages": entries,
        }

    def add_message_body(
        self,
        text: str,
        *,
        sender_name: Optional[str] = None,
        sender_id: Optional[str] = None,
        flow_message_id: Optional[str] = None,
        attachments: Optional[list] = None,
        shared_context_entities: Optional[list] = None,
        cloned_from_id: Optional[str] = None,
        cloned_from_sender_id: Optional[str] = None,
        remote_worker_session_id: Optional[str] = None,
        kind: Optional[str] = None,
        reply_to_id: Optional[str] = None,
        thread_root_id: Optional[str] = None,
        mentions: Optional[list] = None,
    ) -> dict:
        """The hub ``add_message`` body for one message — also what a create carries as its
        ``first_message`` (``share``)."""
        body: dict = {"text": text}
        if flow_message_id:
            body["id"] = flow_message_id
        if sender_id:
            body["sender_id"] = sender_id
        if sender_name:
            body["sender_name"] = sender_name
        if attachments:
            body["attachment"] = [a if isinstance(a, dict) else a.model_dump(mode="python") for a in attachments]
        if shared_context_entities:
            body["shared_context_entities"] = shared_context_entities
        # Forward provenance — mirrored on the hub FlowMessage schema so it
        # survives validation and fans out to receivers.
        if cloned_from_id:
            body["cloned_from_id"] = cloned_from_id
        if cloned_from_sender_id:
            body["cloned_from_sender_id"] = cloned_from_sender_id
        # Live-session key + SESSION_EVENT discriminator. The hub drops these
        # until its FlowMessage schema mirrors them (unknown-field drop) — the
        # authoritative carrier is the remote_worker_session TYPE_ID attachment
        # already in ``attachment``; receivers re-derive via derive_session_fields.
        if remote_worker_session_id:
            body["remote_worker_session_id"] = remote_worker_session_id
        if kind:
            body["kind"] = kind
        # The quote and the native thread — mirrored on the hub FlowMessage schema,
        # so every member's copy carries them (``stream_inbox.native_threads``).
        if reply_to_id:
            body["reply_to_id"] = reply_to_id
        if thread_root_id:
            body["thread_root_id"] = thread_root_id
        # The people tagged: the hub keeps those who may read this conversation, and tells them.
        if mentions:
            body["mentions"] = mentions
        body["conversation_id"] = self.id
        return body

    async def add_message(self, text: str, **fields) -> dict:
        """Append a FlowMessage to this conversation on the hub.

        Hits ``POST <hub>/api/v1/graph/conversation/<id>/add_message`` via the
        standard cloud client — same path the Python tests use directly. Returns
        the response ``data`` (the persisted FlowMessage).

        ``attachments``: optional list of Attachment-shaped dicts (or
        ``Attachment`` instances). When at least one attachment requires a
        body bundle (FILE / PROMPT-with-file / TYPE_ID), the hub stamps
        ``body_status=UPLOADING`` on the FM at creation time; the sender then
        calls ``FlowMessage.upload_body()`` to pack and upload.

        ``shared_context_entities``: optional list of TypeId-shaped dicts to
        bind on the FM's wire-bound bucket. Mirrors the
        ``Entity.shared_context_entities`` field surface.

        ``flow_message_id``: when given, the hub creates the FM under this id
        instead of minting its own. The sender uses this so the local FM, the
        hub FM, and the uploaded ``body.flowmsg`` bundle all share one key —
        ``FlowMessage.upload_body()`` then targets the same id.
        """
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        if not self.id:
            raise RuntimeError("Conversation.id is required")
        body = self.add_message_body(text, **fields)
        # The one hub seam: every way this fails raises a classified ``HubError`` (signed out
        # before anything is sent, offline, refused, broken) that delivery records as is.
        data = await HubProxy.call(
            "POST", BuiltinEntityType.CONVERSATION, self.id, "add_message", payload=body, strict=True
        )
        # Some hub deployments do not echo conversation_id on the FlowMessage
        # payload even though the add_message route is scoped to this
        # conversation. Preserve the known parent locally so callers that pack
        # the returned message into a body bundle can restore file-backed assets
        # into the receiver's mapped project.
        if isinstance(data, dict) and not data.get("conversation_id"):
            data["conversation_id"] = self.id
        return data

    async def remove_message(self, flow_message_id: str) -> dict:
        """Delete a FlowMessage from this conversation on the hub.

        ``POST <hub>/api/v1/graph/conversation/<id>/remove_message`` as the signed-in user — the
        same door every other conversation call takes, so the hub sees the member's own roles. The
        hub enforces the gate (the sender, for 15 minutes; the conversation owner, any time), deletes
        the FlowMessage and fans a DELETE data-op out to every participant. Raises ``HubError``.
        """
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        if not self.id:
            raise RuntimeError("Conversation.id is required")
        if not flow_message_id:
            raise RuntimeError("flow_message_id is required")
        return await HubProxy.call(
            "POST", self.get_type(), self.id, "remove_message", payload={"flow_message_id": flow_message_id}
        )

    @property
    def data_path(self) -> str:
        """Canonical path to this conversation's jsonl pointer index.

        Always derived from ``default_jsonl_path(self.id)``
        so on-disk layout is uniform; no per-instance storage.
        """
        from flow_sdk.fs_store.operations.conversation import default_jsonl_path  # noqa: PLC0415

        return str(default_jsonl_path(self.id))

    # NOTE: per-subclass project-id projection moved to
    # ``Entity.get_implicit_private_context_entities`` in the base. The
    # project chip is now projected automatically for every entity with a
    # ``project_id`` field, so Conversation gets it for free.
